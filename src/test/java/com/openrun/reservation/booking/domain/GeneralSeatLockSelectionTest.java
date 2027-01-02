package com.openrun.reservation.booking.domain;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

class GeneralSeatLockSelectionTest {

    private static final String CONDITIONAL_UPDATE = GeneralSeatLockSelection.PROPERTY + "=conditional-update";

    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withUserConfiguration(GeneralSeatLockSelection.class);

    @Test
    @DisplayName("자유석 좌석 잠금 설정이 없으면 지금 방식(다른 요청이 바꾸는 중인 좌석 건너뛰기)으로 잡는다")
    void defaultsToSkipLocked() {
        runner.run(context -> assertThat(context.getBean(GeneralSeatLock.class))
                .isEqualTo(GeneralSeatLock.SKIP_LOCKED));
    }

    @Test
    @DisplayName("모르는 자유석 좌석 잠금 방식을 고르면 쓸 수 있는 이름을 알려 주며 앱이 시작되지 않는다")
    void unknownLockFailsStartup() {
        runner.withPropertyValues(GeneralSeatLockSelection.PROPERTY + "=no-such-lock")
                .run(context -> assertThat(context).hasFailed().getFailure().rootCause()
                        .hasMessageContaining("no-such-lock").hasMessageContaining("skip-locked"));
    }

    @Test
    @DisplayName("자유석의 조건부 UPDATE는 측정 전용 프로필이 아니면 앱이 시작되지 않는다")
    void conditionalUpdateNeedsLoadTestProfile() {
        runner.withPropertyValues(CONDITIONAL_UPDATE)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local"))
                .run(context -> assertThat(context).hasFailed().getFailure().rootCause()
                        .hasMessageContaining("loadtest"));
    }

    @Test
    @DisplayName("측정 전용 프로필에서는 자유석의 조건부 UPDATE를 고를 수 있다")
    void conditionalUpdateStartsWithLoadTestProfile() {
        runner.withPropertyValues(CONDITIONAL_UPDATE)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local", "loadtest"))
                .run(context -> assertThat(context.getBean(GeneralSeatLock.class))
                        .isEqualTo(GeneralSeatLock.CONDITIONAL_UPDATE));
    }
}
