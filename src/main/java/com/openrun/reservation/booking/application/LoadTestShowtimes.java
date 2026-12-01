package com.openrun.reservation.booking.application;

public record LoadTestShowtimes(Long performanceId, Long showtimeId, Long warmupPerformanceId,
        Long warmupShowtimeId) {
}
