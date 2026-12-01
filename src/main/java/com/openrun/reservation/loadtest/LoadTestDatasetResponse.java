package com.openrun.reservation.loadtest;

import java.util.List;

public record LoadTestDatasetResponse(Long performanceId, Long showtimeId, Long warmupPerformanceId,
        Long warmupShowtimeId, List<String> buyerIds) {
}
