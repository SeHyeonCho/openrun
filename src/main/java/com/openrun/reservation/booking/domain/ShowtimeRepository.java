package com.openrun.reservation.booking.domain;

import java.time.Instant;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ShowtimeRepository extends JpaRepository<Showtime, Long> {

    List<Showtime> findAllByPerformanceIdOrderByStartsAtAscIdAsc(Long performanceId);

    boolean existsBySalesOpenAtLessThanEqualAndSalesCloseAtAfter(Instant openedBy, Instant closedAfter);

    @Query(value = """
            SELECT s.id FROM showtime s
            WHERE s.sales_open_at <= :now AND s.sales_close_at > :now
              AND NOT EXISTS (SELECT 1 FROM load_test_performance l WHERE l.performance_id = s.performance_id)
            """, nativeQuery = true)
    List<Long> findOnSaleIdsExcludingLoadTest(@Param("now") Instant now);
}
