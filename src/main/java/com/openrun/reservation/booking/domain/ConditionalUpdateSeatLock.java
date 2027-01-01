package com.openrun.reservation.booking.domain;

import java.time.Instant;
import java.util.Collection;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class ConditionalUpdateSeatLock implements CheckOnWriteSeatLock {

    public static final String NAME = "conditional-update";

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
        return seatRepository.findByIdInOrderByIdAsc(seatIds);
    }

    @Override
    public boolean hold(Seat seat, Order order, Instant now) {
        return seatRepository.holdIfAvailable(seat.getId(), order, order.getHeldUntil(), now) == 1;
    }
}
