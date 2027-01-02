package com.openrun.reservation.booking.domain;

import java.util.List;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.core.env.Environment;

@Configuration
public class ReservedSeatLockSelection {

    public static final String PROPERTY = "openrun.seat-lock.reserved";

    @Bean
    @Primary
    ReservedSeatLock reservedSeatLock(List<ReservedSeatLockStrategy> strategies, Environment environment) {
        return SeatLockChoice.choose("지정석", PROPERTY, ForUpdateSeatLock.NAME, strategies, environment);
    }
}
