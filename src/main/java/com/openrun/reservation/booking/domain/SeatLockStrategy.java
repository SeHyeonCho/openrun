package com.openrun.reservation.booking.domain;

public interface SeatLockStrategy {

    String name();

    boolean measurementOnly();
}
