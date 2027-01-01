package com.openrun.reservation.booking.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

class ReservedSeatLockSelectionTest {

    @Test
    @DisplayName("좌석 잠금 설정이 없으면 지금 방식(좌석 ID 순 FOR UPDATE)으로 잠근다")
    void defaultsToForUpdate() {
        runner().run(context -> assertThat(context.getBean(ReservedSeatLock.class))
                .isSameAs(context.getBean(ForUpdateSeatLock.class)));
    }

    @Test
    @DisplayName("모르는 좌석 잠금 방식을 고르면 쓸 수 있는 이름을 알려 주며 앱이 시작되지 않는다")
    void unknownLockFailsStartup() {
        runner().withPropertyValues(ReservedSeatLockSelection.PROPERTY + "=no-such-lock")
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("no-such-lock").hasMessageContaining("for-update"));
    }

    @ParameterizedTest
    @ValueSource(strings = {NoSeatLock.NAME, ConditionalUpdateSeatLock.NAME, OptimisticSeatLock.NAME})
    @DisplayName("좌석을 읽을 때 잠그지 않는 방식은 측정 전용 프로필이 아니면 앱이 시작되지 않는다")
    void measurementOnlyLockNeedsLoadTestProfile(String name) {
        runner().withPropertyValues(ReservedSeatLockSelection.PROPERTY + "=" + name)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local"))
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("loadtest"));
    }

    @ParameterizedTest
    @ValueSource(strings = {NoSeatLock.NAME, ConditionalUpdateSeatLock.NAME, OptimisticSeatLock.NAME})
    @DisplayName("측정 전용 프로필에서는 좌석을 읽을 때 잠그지 않는 방식을 고를 수 있다")
    void measurementOnlyLockStartsWithLoadTestProfile(String name) {
        runner().withPropertyValues(ReservedSeatLockSelection.PROPERTY + "=" + name)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local", "loadtest"))
                .run(context -> assertThat(((ReservedSeatLockStrategy) context.getBean(ReservedSeatLock.class)).name())
                        .isEqualTo(name));
    }

    private ApplicationContextRunner runner() {
        return new ApplicationContextRunner()
                .withBean(SeatRepository.class, () -> mock(SeatRepository.class))
                .withUserConfiguration(ForUpdateSeatLock.class, NoSeatLock.class, ConditionalUpdateSeatLock.class,
                        OptimisticSeatLock.class, ReservedSeatLockSelection.class);
    }
}
