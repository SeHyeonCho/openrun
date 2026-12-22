package com.openrun.reservation.booking.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;

import java.util.Collection;
import java.util.List;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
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

    @Test
    @DisplayName("측정 전용 좌석 잠금 방식은 측정 전용 프로필이 아니면 앱이 시작되지 않는다")
    void measurementOnlyLockNeedsLoadTestProfile() {
        runner().withPropertyValues(ReservedSeatLockSelection.PROPERTY + "=" + MeasurementOnlyLock.NAME)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local"))
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("loadtest"));
    }

    @Test
    @DisplayName("측정 전용 프로필에서는 측정 전용 좌석 잠금 방식을 고를 수 있다")
    void measurementOnlyLockStartsWithLoadTestProfile() {
        runner().withPropertyValues(ReservedSeatLockSelection.PROPERTY + "=" + MeasurementOnlyLock.NAME)
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local", "loadtest"))
                .run(context -> assertThat(context.getBean(ReservedSeatLock.class))
                        .isSameAs(context.getBean(MeasurementOnlyLock.class)));
    }

    private ApplicationContextRunner runner() {
        return new ApplicationContextRunner()
                .withBean(SeatRepository.class, () -> mock(SeatRepository.class))
                .withUserConfiguration(ForUpdateSeatLock.class, MeasurementOnlyLock.class,
                        ReservedSeatLockSelection.class);
    }

    static class MeasurementOnlyLock implements ReservedSeatLockStrategy {

        static final String NAME = "measurement-only";

        @Override
        public String name() {
            return NAME;
        }

        @Override
        public boolean measurementOnly() {
            return true;
        }

        @Override
        public List<Seat> lock(Collection<Long> seatIds) {
            return List.of();
        }
    }
}
