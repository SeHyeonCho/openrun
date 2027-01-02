package com.openrun.reservation.booking.domain;

import java.util.List;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

@Configuration
public class GeneralSeatLockSelection {

    public static final String PROPERTY = "openrun.seat-lock.general";

    @Bean
    GeneralSeatLock generalSeatLock(Environment environment) {
        return SeatLockChoice.choose("자유석", PROPERTY, GeneralSeatLock.SKIP_LOCKED.name(),
                List.of(GeneralSeatLock.SKIP_LOCKED, GeneralSeatLock.CONDITIONAL_UPDATE), environment);
    }
}
