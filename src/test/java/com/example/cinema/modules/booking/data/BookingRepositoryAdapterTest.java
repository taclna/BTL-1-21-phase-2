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
import org.springframework.jdbc.core.JdbcTemplate;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class BookingRepositoryAdapterTest {

    private final BookingJpaRepository bookingJpaRepository = mock(BookingJpaRepository.class);
    private final BookingSeatJpaRepository bookingSeatJpaRepository = mock(BookingSeatJpaRepository.class);
    private final JdbcTemplate jdbcTemplate = mock(JdbcTemplate.class);
    private final BookingRepositoryAdapter adapter = new BookingRepositoryAdapter(
            bookingJpaRepository, bookingSeatJpaRepository, jdbcTemplate);

    @Test
    void mapsOnlyActiveSeatUniqueViolationToBusinessConflict() {
        when(bookingSeatJpaRepository.findActiveSeatIds(any(), anyList())).thenReturn(List.of());
        DataIntegrityViolationException failure = constraintFailure("uq_active_showtime_seat");
        when(bookingSeatJpaRepository.saveAllAndFlush(anyList())).thenThrow(failure);

        assertThatThrownBy(() -> adapter.save(booking()))
                .isInstanceOf(SeatAlreadyBookedException.class);
    }

    @Test
    void preservesUnrelatedDataIntegrityViolation() {
        when(bookingSeatJpaRepository.findActiveSeatIds(any(), anyList())).thenReturn(List.of());
        DataIntegrityViolationException failure = constraintFailure("fk_booking_user");
        when(bookingSeatJpaRepository.saveAllAndFlush(anyList())).thenThrow(failure);

        assertThatThrownBy(() -> adapter.save(booking()))
                .isSameAs(failure);
    }

    @Test
    void persistsSeatsInAscendingSeatIdOrder() {
        when(bookingSeatJpaRepository.findActiveSeatIds(any(), anyList())).thenReturn(List.of());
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

        verify(bookingSeatJpaRepository).findActiveSeatIds(
                booking.getShowtimeId(), List.of(firstSeatId, secondSeatId));
        verify(bookingSeatJpaRepository).saveAllAndFlush(argThat(entities ->
                StreamSupport.stream(entities.spliterator(), false)
                        .map(BookingSeatEntity::getSeatId).toList()
                        .equals(List.of(firstSeatId, secondSeatId))));
    }

    @Test
    void reportsAnActiveSeatConflictBeforePersistingTheBooking() {
        Booking booking = booking();
        UUID seatId = booking.getSeats().getFirst().getSeatId();
        when(bookingSeatJpaRepository.findActiveSeatIds(booking.getShowtimeId(), List.of(seatId)))
                .thenReturn(List.of(seatId));

        assertThatThrownBy(() -> adapter.save(booking))
                .isInstanceOf(SeatAlreadyBookedException.class);

        verify(bookingJpaRepository, never()).save(any(BookingEntity.class));
        verify(bookingSeatJpaRepository, never()).saveAllAndFlush(anyList());
    }

    @Test
    void loadsSeatsForBookingListsWithOneBatchQuery() {
        UUID userId = UUID.randomUUID();
        UUID firstBookingId = UUID.randomUUID();
        UUID secondBookingId = UUID.randomUUID();
        List<BookingEntity> bookings = List.of(bookingEntity(firstBookingId), bookingEntity(secondBookingId));
        when(bookingJpaRepository.findAllByUserIdOrderByCreatedAtDesc(userId)).thenReturn(bookings);
        when(bookingSeatJpaRepository.findAllByBookingIdIn(List.of(firstBookingId, secondBookingId)))
                .thenReturn(List.of());

        assertThat(adapter.findAllByUserId(userId)).hasSize(2);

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

    private static BookingEntity bookingEntity(UUID bookingId) {
        return new BookingEntity(
                bookingId,
                "ABC2345678",
                UUID.randomUUID(),
                UUID.randomUUID(),
                new BigDecimal("90000.00"),
                Instant.now(),
                PaymentStatus.PENDING,
                BookingStatus.CONFIRMED,
                null);
    }
}
