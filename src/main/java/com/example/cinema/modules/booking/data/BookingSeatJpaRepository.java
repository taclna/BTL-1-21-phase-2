package com.example.cinema.modules.booking.data;

import java.util.Collection;
import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;

interface BookingSeatJpaRepository extends JpaRepository<BookingSeatEntity, UUID> {

    @Query("select s.seatId from BookingSeatEntity s where s.showtimeId = :showtimeId and s.releasedAt is null")
    List<UUID> findBookedSeatIds(UUID showtimeId);

    List<BookingSeatEntity> findAllByBookingId(UUID bookingId);

    List<BookingSeatEntity> findAllByBookingIdIn(Collection<UUID> bookingIds);

    boolean existsByShowtimeIdAndSeatIdAndReleasedAtIsNull(UUID showtimeId, UUID seatId);
}
