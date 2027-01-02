package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.GeneralSeatLockSelection;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

@Retention(RetentionPolicy.RUNTIME)
@ActiveProfiles("loadtest")
@TestPropertySource(properties = GeneralSeatLockSelection.PROPERTY + "=conditional-update")
@interface ConditionalUpdateGeneralHold {
}
