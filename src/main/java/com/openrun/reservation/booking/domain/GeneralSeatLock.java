package com.openrun.reservation.booking.domain;

// 자유석은 방식마다 주문을 저장하는 순서까지 달라, 여기서는 고른 방식만 나타내고 처리는 OrderService가 한다
public record GeneralSeatLock(String name, boolean measurementOnly) implements SeatLockStrategy {

    // 다른 요청이 바꾸는 중인 좌석을 건너뛴다
    public static final GeneralSeatLock SKIP_LOCKED = new GeneralSeatLock("skip-locked", false);

    // 다른 선점이 잡는 중인 좌석은 끝나기를 기다렸다가 남았는지 본다
    public static final GeneralSeatLock CONDITIONAL_UPDATE = new GeneralSeatLock("conditional-update", true);
}
