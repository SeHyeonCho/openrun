package com.openrun.reservation.booking.domain;

import jakarta.persistence.LockModeType;
import java.time.Instant;
import java.util.Collection;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface SeatRepository extends JpaRepository<Seat, Long> {

    List<Seat> findByShowtimeIdOrderByIdAsc(Long showtimeId);

    List<Seat> findByIdInOrderByIdAsc(Collection<Long> ids);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select s from Seat s where s.id in :ids order by s.id")
    List<Seat> findAllByIdForUpdate(@Param("ids") Collection<Long> ids);

    // 일괄 UPDATE에는 Auditing이 적용되지 않아 수정 시각도 여기서 넣는다
    @Modifying
    @Query("""
            update Seat s
            set s.status = com.openrun.reservation.booking.domain.SeatStatus.HELD, s.currentOrder = :order,
                s.heldUntil = :heldUntil, s.version = s.version + 1, s.updatedAt = :now
            where s.id = :id
              and (s.status = com.openrun.reservation.booking.domain.SeatStatus.AVAILABLE
                or (s.status = com.openrun.reservation.booking.domain.SeatStatus.HELD and s.heldUntil <= :now))
            """)
    int holdIfAvailable(@Param("id") Long id, @Param("order") Order order, @Param("heldUntil") Instant heldUntil,
            @Param("now") Instant now);

    @Modifying
    @Query("""
            update Seat s
            set s.status = com.openrun.reservation.booking.domain.SeatStatus.HELD, s.currentOrder = :order,
                s.heldUntil = :heldUntil, s.version = s.version + 1, s.updatedAt = :now
            where s.id = :id and s.version = :version
            """)
    int holdIfUnchanged(@Param("id") Long id, @Param("version") long version, @Param("order") Order order,
            @Param("heldUntil") Instant heldUntil, @Param("now") Instant now);

    // 쓰는 인덱스에 따라 잠그는 좌석이 달라져 인덱스를 고정한다(ADR 0002).
    // 순서를 정하면 남은 좌석을 모두 잠근 뒤 정렬할 수 있어 정하지 않는다
    @Query(value = """
            SELECT * FROM seat FORCE INDEX (idx_seat_showtime_status)
            WHERE showtime_id = :showtimeId
              AND type = 'GENERAL'
              AND (status = 'AVAILABLE' OR (status = 'HELD' AND held_until <= :now))
            LIMIT :count
            FOR UPDATE SKIP LOCKED
            """, nativeQuery = true)
    List<Seat> findHoldableGeneralSeatsForUpdate(@Param("showtimeId") Long showtimeId, @Param("now") Instant now,
            @Param("count") int count);

    @Query("""
            select new com.openrun.reservation.booking.domain.ShowtimeRemaining(s.showtime.id, count(s))
            from Seat s
            where s.showtime.id in :showtimeIds
              and (s.status = com.openrun.reservation.booking.domain.SeatStatus.AVAILABLE
                or (s.status = com.openrun.reservation.booking.domain.SeatStatus.HELD and s.heldUntil <= :now))
            group by s.showtime.id
            """)
    List<ShowtimeRemaining> countRemainingByShowtimeIds(@Param("showtimeIds") List<Long> showtimeIds,
            @Param("now") Instant now);
}
