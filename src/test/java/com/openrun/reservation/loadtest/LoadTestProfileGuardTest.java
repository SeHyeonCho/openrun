package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Map;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.MapPropertySource;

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
    @DisplayName("측정 전용 프로필은 접근 키가 32자보다 짧으면 시작되지 않는다")
    void failsWithShortToken() {
        runnerWithProfiles("local", "loadtest")
                .withPropertyValues(LoadTestProfileGuard.TOKEN_PROPERTY + "=" + "a".repeat(LoadTestProfileGuard.MIN_TOKEN_LENGTH - 1))
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining("LOADTEST_TOKEN"));
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키 앞뒤에 공백이 있거나 공백뿐이면 길이가 충분해도 시작되지 않는다")
    void failsWithPaddedToken() {
        String token = "k".repeat(LoadTestProfileGuard.MIN_TOKEN_LENGTH);
        for (String padded : new String[] {" " + token, token + " ", token + "\t", " ".repeat(40)}) {
            // withPropertyValues는 값의 앞뒤 공백을 지우므로 값을 그대로 담은 속성 원천을 맨 앞에 넣는다
            runnerWithProfiles("local", "loadtest")
                    .withInitializer(context -> context.getEnvironment().getPropertySources().addFirst(
                            new MapPropertySource("padded", Map.of(LoadTestProfileGuard.TOKEN_PROPERTY, padded))))
                    .run(context -> assertThat(context).hasFailed()
                            .getFailure().rootCause().hasMessageContaining("공백"));
        }
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키 가운데에 줄바꿈이나 ASCII가 아닌 문자가 있으면 헤더로 보낼 수 없어 시작되지 않는다")
    void failsWithTokenThatCannotBeSentAsHeader() {
        String half = "k".repeat(LoadTestProfileGuard.MIN_TOKEN_LENGTH / 2);
        for (String token : new String[] {half + "\n" + half, half + "\u0007" + half, half + "측정" + half}) {
            runnerWithProfiles("local", "loadtest")
                    .withInitializer(context -> context.getEnvironment().getPropertySources().addFirst(
                            new MapPropertySource("raw", Map.of(LoadTestProfileGuard.TOKEN_PROPERTY, token))))
                    .run(context -> assertThat(context).hasFailed()
                            .getFailure().rootCause().hasMessageContaining("ASCII"));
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
