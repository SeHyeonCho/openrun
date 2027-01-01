package com.openrun.reservation.booking.domain;

import java.time.Instant;

// 좌석을 잠그지 않고 읽고, 바꿀 때 그사이 다른 요청이 먼저 바꿨는지 확인한다
public interface CheckOnWriteSeatLock extends ReservedSeatLockStrategy {

    // 다른 요청이 먼저 바꿨으면 좌석을 그대로 두고 false를 돌려준다
    boolean hold(Seat seat, Order order, Instant now);
}
