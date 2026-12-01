package com.openrun.reservation.booking.domain;

import java.time.Instant;
import java.util.Collection;
import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface ShowtimeRepository extends JpaRepository<Showtime, Long> {

    List<Showtime> findAllByPerformanceIdOrderByStartsAtAscIdAsc(Long performanceId);

    boolean existsBySalesOpenAtLessThanEqualAndSalesCloseAtAfter(Instant openedBy, Instant closedAfter);

    @Query("""
            select s.id from Showtime s
            where s.salesOpenAt <= :now and s.salesCloseAt > :now
              and s.performance.title not in :excludedTitles
            """)
    List<Long> findOnSaleIdsExcludingPerformanceTitles(@Param("now") Instant now,
            @Param("excludedTitles") Collection<String> excludedTitles);
}
