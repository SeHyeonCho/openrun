package com.openrun.reservation.booking.domain;

import java.util.List;
import lombok.extern.slf4j.Slf4j;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Primary;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;

@Slf4j
@Configuration
public class ReservedSeatLockSelection {

    public static final String PROPERTY = "openrun.seat-lock.reserved";
    private static final String LOAD_TEST_PROFILE = "loadtest";

    @Bean
    @Primary
    ReservedSeatLock reservedSeatLock(List<ReservedSeatLockStrategy> strategies, Environment environment) {
        String name = environment.getProperty(PROPERTY, ForUpdateSeatLock.NAME);
        ReservedSeatLockStrategy selected = strategies.stream()
                .filter(strategy -> strategy.name().equals(name))
                .findFirst()
                .orElseThrow(() -> new IllegalStateException("모르는 지정석 좌석 잠금 방식이다: " + name + " (쓸 수 있는 방식: "
                        + strategies.stream().map(ReservedSeatLockStrategy::name).sorted().toList() + ")"));
        if (selected.measurementOnly() && !environment.acceptsProfiles(Profiles.of(LOAD_TEST_PROFILE))) {
            throw new IllegalStateException("지정석 좌석 잠금 방식 " + name + "은 측정 전용이라 측정 전용 프로필(" + LOAD_TEST_PROFILE
                    + ")에서만 고를 수 있다");
        }
        log.info("지정석 좌석 잠금 방식: {}", name);
        return selected;
    }
}
