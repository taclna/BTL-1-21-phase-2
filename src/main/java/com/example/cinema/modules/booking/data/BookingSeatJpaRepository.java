package com.example.cinema.modules.booking.data;

import java.util.List;
import java.util.UUID;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

interface BookingSeatJpaRepository extends JpaRepository<BookingSeatEntity, UUID> {

    @Query("select s.seatId from BookingSeatEntity s where s.showtimeId = :showtimeId and s.releasedAt is null")
    List<UUID> findBookedSeatIds(UUID showtimeId);

    @Query("""
            select s.seatId from BookingSeatEntity s
            where s.showtimeId = :showtimeId and s.seatId in :seatIds and s.releasedAt is null
            """)
    List<UUID> findActiveSeatIds(@Param("showtimeId") UUID showtimeId, @Param("seatIds") List<UUID> seatIds);

    @Query("select s from BookingSeatEntity s where s.bookingId in :bookingIds")
    List<BookingSeatEntity> findAllByBookingIdIn(@Param("bookingIds") List<UUID> bookingIds);

    List<BookingSeatEntity> findAllByBookingId(UUID bookingId);

}
