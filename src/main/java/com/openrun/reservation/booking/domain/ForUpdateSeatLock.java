package com.openrun.reservation.booking.domain;

import java.util.Collection;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class ForUpdateSeatLock implements ReservedSeatLockStrategy {

    public static final String NAME = "for-update";

    private final SeatRepository seatRepository;

    @Override
    public String name() {
        return NAME;
    }

    @Override
    public boolean measurementOnly() {
        return false;
    }

    @Override
    public List<Seat> lock(Collection<Long> seatIds) {
        return seatRepository.findAllByIdForUpdate(seatIds);
    }
}
