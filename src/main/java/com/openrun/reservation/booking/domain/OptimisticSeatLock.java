package com.openrun.reservation.booking.domain;

import java.time.Instant;
import java.util.Collection;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
public class OptimisticSeatLock implements CheckOnWriteSeatLock {

    public static final String NAME = "optimistic";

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
        return seatRepository.holdIfUnchanged(seat.getId(), seat.getVersion(), order, order.getHeldUntil(), now) == 1;
    }
}
