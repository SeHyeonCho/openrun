package com.openrun.reservation.booking.domain;

public interface ReservedSeatLockStrategy extends ReservedSeatLock {

    String name();

    boolean measurementOnly();
}
