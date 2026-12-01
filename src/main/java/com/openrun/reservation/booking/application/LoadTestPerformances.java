package com.openrun.reservation.booking.application;

import java.util.List;

public final class LoadTestPerformances {

    public static final String MEASUREMENT_TITLE = "부하 측정 공연";
    public static final String WARMUP_TITLE = "부하 측정 준비 공연";
    public static final String VENUE = "부하 측정 전용";
    public static final List<String> TITLES = List.of(MEASUREMENT_TITLE, WARMUP_TITLE);

    private LoadTestPerformances() {
    }
}
