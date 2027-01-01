package com.openrun.reservation.booking.domain;

import java.util.Collection;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class NoSeatLock implements ReservedSeatLockStrategy {

    public static final String NAME = "none";

    private final SeatRepository seatRepository;

    @Override
    public String name() {
        return NAME;
    }

    @Override
    public boolean measurementOnly() {
        return true;
    }

    @Override
    public List<Seat> lock(Collection<Long> seatIds) {
        return seatRepository.findAllById(seatIds);
    }
}
