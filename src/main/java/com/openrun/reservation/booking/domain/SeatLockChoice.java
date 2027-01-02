package com.openrun.reservation.booking.domain;

import java.util.List;
import lombok.AccessLevel;
import lombok.NoArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;

@Slf4j
@NoArgsConstructor(access = AccessLevel.PRIVATE)
final class SeatLockChoice {

    private static final String LOAD_TEST_PROFILE = "loadtest";

    static <T extends SeatLockStrategy> T choose(String seatKind, String property, String defaultName,
            List<T> strategies, Environment environment) {
        String name = environment.getProperty(property, defaultName);
        T selected = strategies.stream()
                .filter(strategy -> strategy.name().equals(name))
                .findFirst()
                .orElseThrow(() -> new IllegalStateException("모르는 " + seatKind + " 좌석 잠금 방식이다: " + name + " (쓸 수 있는 방식: "
                        + strategies.stream().map(SeatLockStrategy::name).sorted().toList() + ")"));
        if (selected.measurementOnly() && !environment.acceptsProfiles(Profiles.of(LOAD_TEST_PROFILE))) {
            throw new IllegalStateException(seatKind + " 좌석 잠금 방식 " + name + "은 측정 전용이라 측정 전용 프로필(" + LOAD_TEST_PROFILE
                    + ")에서만 고를 수 있다");
        }
        log.info("{} 좌석 잠금 방식: {}", seatKind, name);
        return selected;
    }
}
