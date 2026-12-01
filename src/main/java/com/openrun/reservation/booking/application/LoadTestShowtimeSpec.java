package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.SeatType;
import java.time.Instant;

public record LoadTestShowtimeSpec(SeatType seatType, int rows, int columns, int seats, Instant salesOpenAt,
        Instant salesCloseAt) {

    public static final int HOLD_MINUTES = 2;
    public static final int MAX_SEATS_PER_USER = 4;
}
