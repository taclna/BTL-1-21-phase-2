package com.example.cinema.modules.booking.data;

import com.example.cinema.modules.booking.business.Booking;
import com.example.cinema.modules.booking.business.BookingRepository;
import com.example.cinema.modules.booking.business.BookingStatus;
import com.example.cinema.modules.booking.business.SeatAlreadyBookedException;
import com.example.cinema.modules.booking.business.bookingSeat;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.springframework.data.domain.Page;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Sort;
import org.hibernate.exception.ConstraintViolationException;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.PreparedStatementCallback;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

@Repository
@ConditionalOnProperty(name = "cinema.booking.enabled", havingValue = "true", matchIfMissing = true)
class BookingRepositoryAdapter implements BookingRepository {

    private final BookingJpaRepository bookingJpaRepository;
    private final BookingSeatJpaRepository bookingSeatJpaRepository;
    private final JdbcTemplate jdbcTemplate;

    BookingRepositoryAdapter(
            BookingJpaRepository bookingJpaRepository,
            BookingSeatJpaRepository bookingSeatJpaRepository,
            JdbcTemplate jdbcTemplate
    ) {
        this.bookingJpaRepository = bookingJpaRepository;
        this.bookingSeatJpaRepository = bookingSeatJpaRepository;
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    @Transactional
    public Booking save(Booking booking) {
        try {
            List<BookingSeatEntity> seatEntities = booking.getSeats().stream()
                    .map(seat -> new BookingSeatEntity(
                            UUID.randomUUID(), booking.getBookingId(), booking.getShowtimeId(),
                            seat.getSeatId(), seat.getPrice(), null))
                    .sorted(Comparator.comparing(BookingSeatEntity::getSeatId))
                    .toList();

            if (!seatEntities.isEmpty()) {
                for (BookingSeatEntity seat : seatEntities) {
                    lockSeatForBooking(booking.getShowtimeId(), seat.getSeatId());
                }
                List<UUID> bookedSeatIds = bookingSeatJpaRepository.findActiveSeatIds(
                        booking.getShowtimeId(),
                        seatEntities.stream().map(BookingSeatEntity::getSeatId).toList());
                if (!bookedSeatIds.isEmpty()) {
                    throw new SeatAlreadyBookedException();
                }
            }

            bookingJpaRepository.save(new BookingEntity(
                    booking.getBookingId(), booking.getBookingCode(), booking.getUserId(), booking.getShowtimeId(),
                    booking.getTotalAmount(), booking.getCreatedAt(), booking.getPaymentStatus(),
                    booking.getStatus(), booking.getCancelledAt()));
            bookingSeatJpaRepository.saveAllAndFlush(seatEntities);
            return booking;
        } catch (DataIntegrityViolationException exception) {
            if (isConstraint(exception, "uq_active_showtime_seat")) {
                throw new SeatAlreadyBookedException();
            }
            throw exception;
        }
    }

    @Override
    public Optional<Booking> findById(UUID bookingId) {
        return bookingJpaRepository.findById(bookingId).map(this::toBooking);
    }

    @Override
    public Optional<Booking> findByIdForUpdate(UUID bookingId) {
        return bookingJpaRepository.findForUpdateById(bookingId).map(this::toBooking);
    }

    @Override
    public Optional<Booking> findByIdAndUserId(UUID bookingId, UUID userId) {
        return bookingJpaRepository.findByIdAndUserId(bookingId, userId).map(this::toBooking);
    }

    @Override
    public Optional<Booking> findByIdAndUserIdForUpdate(UUID bookingId, UUID userId) {
        return bookingJpaRepository.findForUpdateByIdAndUserId(bookingId, userId).map(this::toBooking);
    }

    @Override
    public List<Booking> findAllByUserId(UUID userId) {
        return toBookings(bookingJpaRepository.findAllByUserIdOrderByCreatedAtDesc(userId));
    }

    @Override
    public com.example.cinema.modules.booking.business.BookingPage findAllByUserId(
            UUID userId, int page, int pageSize
    ) {
        PageRequest request = PageRequest.of(page - 1, pageSize,
                Sort.by(Sort.Order.desc("createdAt"), Sort.Order.desc("id")));
        Page<BookingEntity> result =
                bookingJpaRepository.findAllByUserId(userId, request);
        return new com.example.cinema.modules.booking.business.BookingPage(
                toBookings(result.getContent()),
                result.getTotalElements());
    }

    @Override
    public com.example.cinema.modules.booking.business.BookingPage findAll(int page, int pageSize) {
        PageRequest request = PageRequest.of(page - 1, pageSize,
                Sort.by(Sort.Order.desc("createdAt"), Sort.Order.desc("id")));
        Page<BookingEntity> result = bookingJpaRepository.findAll(request);
        return new com.example.cinema.modules.booking.business.BookingPage(
                toBookings(result.getContent()),
                result.getTotalElements());
    }

    @Override
    public boolean existsByBookingCode(String bookingCode) {
        return bookingJpaRepository.existsByBookingCode(bookingCode);
    }

    @Override
    @Transactional
    public void cancelById(UUID bookingId, Instant cancelledAt) {
        BookingEntity booking = bookingJpaRepository.findById(bookingId)
                .orElseThrow(() -> new IllegalStateException("Locked booking disappeared: " + bookingId));
        booking.cancel(cancelledAt);
        bookingSeatJpaRepository.findAllByBookingId(bookingId)
                .forEach(seat -> seat.release(cancelledAt));
    }

    @Override
    public boolean existsConfirmedByShowtimeId(UUID showtimeId) {
        return bookingJpaRepository.existsByShowtimeIdAndStatus(showtimeId, BookingStatus.CONFIRMED);
    }

    @Override
    public List<UUID> findBookedSeatIds(UUID showtimeId) {
        return bookingSeatJpaRepository.findBookedSeatIds(showtimeId);
    }

    private Booking toBooking(BookingEntity entity) {
        List<bookingSeat> seats = bookingSeatJpaRepository.findAllByBookingId(entity.getId()).stream()
                .map(seat -> new bookingSeat(seat.getSeatId(), seat.getPrice()))
                .toList();
        return toBooking(entity, seats);
    }

    private List<Booking> toBookings(List<BookingEntity> entities) {
        if (entities.isEmpty()) {
            return List.of();
        }

        List<UUID> bookingIds = entities.stream().map(BookingEntity::getId).toList();
        Map<UUID, List<bookingSeat>> seatsByBookingId = new HashMap<>();
        bookingSeatJpaRepository.findAllByBookingIdIn(bookingIds).forEach(seat ->
                seatsByBookingId.computeIfAbsent(seat.getBookingId(), ignored -> new ArrayList<>())
                        .add(new bookingSeat(seat.getSeatId(), seat.getPrice())));
        return entities.stream()
                .map(entity -> toBooking(entity, seatsByBookingId.getOrDefault(entity.getId(), List.of())))
                .toList();
    }

    private Booking toBooking(BookingEntity entity, List<bookingSeat> seats) {
        return new Booking(entity.getId(), entity.getBookingCode(), entity.getUserId(), entity.getShowtimeId(), seats,
                entity.getTotalAmount(), entity.getCreatedAt(), entity.getPaymentStatus(),
                entity.getStatus(), entity.getCancelledAt());
    }

    private void lockSeatForBooking(UUID showtimeId, UUID seatId) {
        jdbcTemplate.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(CAST(? AS text) || CAST(? AS text), 0))",
                (PreparedStatementCallback<Void>) statement -> {
                    statement.setString(1, showtimeId.toString());
                    statement.setString(2, seatId.toString());
                    statement.execute();
                    return null;
                });
    }

    private static boolean isConstraint(Throwable failure, String constraintName) {
        for (Throwable cause = failure; cause != null; cause = cause.getCause()) {
            if (cause instanceof ConstraintViolationException violation
                    && constraintName.equals(violation.getConstraintName())) {
                return true;
            }
        }
        return false;
    }
}
