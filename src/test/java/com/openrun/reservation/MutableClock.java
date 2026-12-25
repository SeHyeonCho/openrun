package com.openrun.reservation;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;

public class MutableClock extends Clock {

    private volatile Instant now;
    private volatile Instant afterNextRead;
    private final ThreadLocal<Instant> arrivedAt = new ThreadLocal<>();

    public MutableClock(Instant now) {
        this.now = now;
    }

    public void setInstant(Instant now) {
        this.now = now;
        this.afterNextRead = null;
    }

    public void setInstantAfterNextRead(Instant next) {
        this.afterNextRead = next;
    }

    public void setArrivalForCurrentThread(Instant arrival) {
        arrivedAt.set(arrival);
    }

    public void clearArrivalForCurrentThread() {
        arrivedAt.remove();
    }

    @Override
    public Instant instant() {
        Instant arrival = arrivedAt.get();
        Instant read = arrival != null && arrival.isAfter(now) ? arrival : now;
        Instant next = afterNextRead;
        if (next != null) {
            setInstant(next);
        }
        return read;
    }

    @Override
    public ZoneId getZone() {
        return ZoneOffset.UTC;
    }

    @Override
    public Clock withZone(ZoneId zone) {
        return this;
    }
}
