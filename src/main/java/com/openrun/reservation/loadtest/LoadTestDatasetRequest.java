package com.openrun.reservation.loadtest;

import com.openrun.reservation.booking.domain.SeatType;
import java.time.Instant;

public record LoadTestDatasetRequest(SeatType seatType, Integer rows, Integer columns, Integer seats,
        Integer buyers, Instant salesOpenAt, Instant salesCloseAt) {
}
