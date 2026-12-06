package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

class LoadTestProfileGuardTest {

    @Test
    @DisplayName("측정 전용 프로필을 운영 프로필과 함께 켜면 앱이 시작되지 않는다")
    void failsWithProdProfile() {
        runnerWithProfiles("loadtest", "prod")
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("prod"));
    }

    @Test
    @DisplayName("측정 전용 프로필을 로컬 프로필과 함께 켜면 앱이 시작된다")
    void startsWithLocalProfile() {
        runnerWithProfiles("local", "loadtest")
                .run(context -> assertThat(context).hasNotFailed().hasSingleBean(LoadTestProfileGuard.class));
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키가 없으면 시작되지 않는다")
    void failsWithoutToken() {
        new ApplicationContextRunner()
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("local", "loadtest"))
                .withUserConfiguration(LoadTestProfileGuard.class)
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("LOADTEST_TOKEN"));
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키가 32자보다 짧거나 공백뿐이면 시작되지 않는다")
    void failsWithShortToken() {
        for (String token : new String[] {"a".repeat(LoadTestProfileGuard.MIN_TOKEN_LENGTH - 1), " ".repeat(40)}) {
            runnerWithProfiles("local", "loadtest")
                    .withPropertyValues(LoadTestProfileGuard.TOKEN_PROPERTY + "=" + token)
                    .run(context -> assertThat(context).hasFailed()
                            .getFailure().rootCause().hasMessageContaining("LOADTEST_TOKEN"));
        }
    }

    @Test
    @DisplayName("측정 전용 프로필이 꺼져 있으면 가드가 만들어지지 않는다")
    void absentWithoutLoadTestProfile() {
        runnerWithProfiles("prod")
                .run(context -> assertThat(context).hasNotFailed().doesNotHaveBean(LoadTestProfileGuard.class));
    }

    private ApplicationContextRunner runnerWithProfiles(String... profiles) {
        return new ApplicationContextRunner()
                .withInitializer(context -> context.getEnvironment().setActiveProfiles(profiles))
                .withPropertyValues(LoadTestProfileGuard.TOKEN_PROPERTY + "=" + "k".repeat(LoadTestProfileGuard.MIN_TOKEN_LENGTH))
                .withUserConfiguration(LoadTestProfileGuard.class);
    }
}
