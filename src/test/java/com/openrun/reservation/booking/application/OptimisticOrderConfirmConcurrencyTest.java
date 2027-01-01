package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.OptimisticSeatLock;
import com.openrun.reservation.booking.domain.ReservedSeatLockSelection;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

@ActiveProfiles("loadtest")
@TestPropertySource(properties = ReservedSeatLockSelection.PROPERTY + "=" + OptimisticSeatLock.NAME)
class OptimisticOrderConfirmConcurrencyTest extends OrderConfirmConcurrencyTest {

    @Override
    protected String seatLockName() {
        return OptimisticSeatLock.NAME;
    }
}
