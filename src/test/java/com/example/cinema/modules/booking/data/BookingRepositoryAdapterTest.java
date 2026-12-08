package com.example.cinema.modules.booking.data;

import com.example.cinema.modules.booking.business.Booking;
import com.example.cinema.modules.booking.business.BookingStatus;
import com.example.cinema.modules.booking.business.PaymentStatus;
import com.example.cinema.modules.booking.business.SeatAlreadyBookedException;
import com.example.cinema.modules.booking.business.bookingSeat;
import java.math.BigDecimal;
import java.sql.SQLException;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.stream.StreamSupport;
import org.hibernate.exception.ConstraintViolationException;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.domain.PageImpl;
import org.springframework.data.domain.Pageable;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyCollection;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class BookingRepositoryAdapterTest {

    private final BookingJpaRepository bookingJpaRepository = mock(BookingJpaRepository.class);
    private final BookingSeatJpaRepository bookingSeatJpaRepository = mock(BookingSeatJpaRepository.class);
    private final BookingRepositoryAdapter adapter = new BookingRepositoryAdapter(
            bookingJpaRepository, bookingSeatJpaRepository);

    @Test
    void mapsOnlyActiveSeatUniqueViolationToBusinessConflict() {
        DataIntegrityViolationException failure = constraintFailure("uq_active_showtime_seat");
        when(bookingSeatJpaRepository.saveAllAndFlush(anyList())).thenThrow(failure);

        assertThatThrownBy(() -> adapter.save(booking()))
                .isInstanceOf(SeatAlreadyBookedException.class);
    }

    @Test
    void preservesUnrelatedDataIntegrityViolation() {
        DataIntegrityViolationException failure = constraintFailure("fk_booking_user");
        when(bookingSeatJpaRepository.saveAllAndFlush(anyList())).thenThrow(failure);

        assertThatThrownBy(() -> adapter.save(booking()))
                .isSameAs(failure);
    }

    @Test
    void persistsSeatsInAscendingSeatIdOrder() {
        UUID firstSeatId = UUID.fromString("00000000-0000-0000-0000-000000000001");
        UUID secondSeatId = UUID.fromString("00000000-0000-0000-0000-000000000002");
        Booking booking = new Booking(
                UUID.randomUUID(),
                UUID.randomUUID(),
                List.of(
                        new bookingSeat(secondSeatId, new BigDecimal("90000.00")),
                        new bookingSeat(firstSeatId, new BigDecimal("90000.00"))),
                new BigDecimal("180000.00"));

        adapter.save(booking);

        verify(bookingSeatJpaRepository).saveAllAndFlush(argThat(entities ->
                StreamSupport.stream(entities.spliterator(), false)
                        .map(BookingSeatEntity::getSeatId).toList()
                        .equals(List.of(firstSeatId, secondSeatId))));
    }

    @Test
    void loadsSeatsForPaginatedBookingsInOneBatch() {
        UUID userId = UUID.randomUUID();
        UUID firstBookingId = UUID.randomUUID();
        UUID secondBookingId = UUID.randomUUID();
        UUID firstSeatId = UUID.randomUUID();
        UUID secondSeatId = UUID.randomUUID();
        UUID showtimeId = UUID.randomUUID();
        List<BookingEntity> bookings = List.of(
                bookingEntity(firstBookingId, userId, showtimeId),
                bookingEntity(secondBookingId, userId, showtimeId));
        when(bookingJpaRepository.findAllByUserId(eq(userId), any(Pageable.class)))
                .thenReturn(new PageImpl<>(bookings));
        when(bookingSeatJpaRepository.findAllByBookingIdIn(anyCollection())).thenReturn(List.of(
                bookingSeatEntity(firstBookingId, showtimeId, firstSeatId),
                bookingSeatEntity(secondBookingId, showtimeId, secondSeatId)));

        var page = adapter.findAllByUserId(userId, 1, 2);

        assertThat(page.items()).hasSize(2);
        assertThat(page.items().get(0).getSeats()).singleElement()
                .extracting(bookingSeat::getSeatId).isEqualTo(firstSeatId);
        assertThat(page.items().get(1).getSeats()).singleElement()
                .extracting(bookingSeat::getSeatId).isEqualTo(secondSeatId);
        verify(bookingSeatJpaRepository).findAllByBookingIdIn(List.of(firstBookingId, secondBookingId));
        verify(bookingSeatJpaRepository, never()).findAllByBookingId(any(UUID.class));
    }

    private static DataIntegrityViolationException constraintFailure(String constraintName) {
        ConstraintViolationException violation = mock(ConstraintViolationException.class);
        when(violation.getConstraintName()).thenReturn(constraintName);
        return new DataIntegrityViolationException(
                "constraint violation", new SQLException("duplicate", "23505", violation));
    }

    private static Booking booking() {
        return new Booking(
                UUID.randomUUID(),
                UUID.randomUUID(),
                List.of(new bookingSeat(UUID.randomUUID(), new BigDecimal("90000.00"))),
                new BigDecimal("90000.00"));
    }

    private static BookingEntity bookingEntity(UUID bookingId, UUID userId, UUID showtimeId) {
        return new BookingEntity(
                bookingId, "BOOKING" + bookingId.toString().substring(0, 4), userId, showtimeId,
                new BigDecimal("90000.00"), Instant.now(), PaymentStatus.PENDING, BookingStatus.CONFIRMED, null);
    }

    private static BookingSeatEntity bookingSeatEntity(UUID bookingId, UUID showtimeId, UUID seatId) {
        return new BookingSeatEntity(
                UUID.randomUUID(), bookingId, showtimeId, seatId, new BigDecimal("90000.00"), null);
    }
}
