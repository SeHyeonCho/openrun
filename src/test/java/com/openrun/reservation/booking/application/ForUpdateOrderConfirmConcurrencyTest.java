package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.ForUpdateSeatLock;
import com.openrun.reservation.booking.domain.ReservedSeatLockSelection;
import org.springframework.test.context.TestPropertySource;

@TestPropertySource(properties = ReservedSeatLockSelection.PROPERTY + "=" + ForUpdateSeatLock.NAME)
class ForUpdateOrderConfirmConcurrencyTest extends OrderConfirmConcurrencyTest {

    @Override
    protected String seatLockName() {
        return ForUpdateSeatLock.NAME;
    }
}
