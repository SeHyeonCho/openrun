package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.ConditionalUpdateSeatLock;
import com.openrun.reservation.booking.domain.ReservedSeatLockSelection;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

@ActiveProfiles("loadtest")
@TestPropertySource(properties = ReservedSeatLockSelection.PROPERTY + "=" + ConditionalUpdateSeatLock.NAME)
class ConditionalUpdateOrderConfirmConcurrencyTest extends OrderConfirmConcurrencyTest {

    @Override
    protected String seatLockName() {
        return ConditionalUpdateSeatLock.NAME;
    }
}
