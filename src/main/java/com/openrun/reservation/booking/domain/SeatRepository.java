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
            select new com.openrun.reservation.booking.domain.HoldableSeatRange(count(s), min(s.id), max(s.id))
            from Seat s
            where s.showtime.id = :showtimeId
              and s.type = com.openrun.reservation.booking.domain.SeatType.GENERAL
              and (s.status = com.openrun.reservation.booking.domain.SeatStatus.AVAILABLE
                or (s.status = com.openrun.reservation.booking.domain.SeatStatus.HELD and s.heldUntil <= :now))
            """)
    HoldableSeatRange findHoldableGeneralSeatRange(@Param("showtimeId") Long showtimeId, @Param("now") Instant now);

    // 확정과 취소는 좌석을 ID 순으로 잠그므로 기본 키로 찾아 같은 순서로 잠근다. 다른 인덱스로 찾으면 순서가 엇갈려,
    // 기한이 지난 좌석을 다시 잡을 때 그 주문의 확정과 서로 기다린다
    @Modifying
    @Query(value = """
            UPDATE seat FORCE INDEX (PRIMARY)
            SET status = 'HELD', current_order_id = :orderId, held_until = :heldUntil,
                version = version + 1, updated_at = :now
            WHERE id BETWEEN :firstId AND :lastId
              AND showtime_id = :showtimeId
              AND type = 'GENERAL'
              AND (status = 'AVAILABLE' OR (status = 'HELD' AND held_until <= :now))
            LIMIT :count
            """, nativeQuery = true)
    int holdGeneralSeats(@Param("showtimeId") Long showtimeId, @Param("firstId") Long firstId,
            @Param("lastId") Long lastId, @Param("orderId") Long orderId, @Param("heldUntil") Instant heldUntil,
            @Param("now") Instant now, @Param("count") int count);

    List<Seat> findByCurrentOrderIdOrderByIdAsc(Long orderId);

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
