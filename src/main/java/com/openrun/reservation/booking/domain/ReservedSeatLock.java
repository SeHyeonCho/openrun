package com.openrun.reservation.booking.domain;

import java.util.Collection;
import java.util.List;

public interface ReservedSeatLock {

    List<Seat> lock(Collection<Long> seatIds);
}
