package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.MutablePropertySources;
import org.springframework.core.env.StandardEnvironment;

class LoadTestAccessKeyTest {

    private static final String VALID = "Abc_-0123456789".repeat(3);

    static String[] rejectedKeys() {
        String half = "k".repeat(LoadTestAccessKey.MIN_LENGTH / 2);
        return new String[] {
                "k".repeat(LoadTestAccessKey.MIN_LENGTH - 1),
                "k".repeat(LoadTestAccessKey.MAX_LENGTH + 1),
                " " + VALID, VALID + " ", VALID + "\t", " ".repeat(40),
                half + "\n" + half, half + "\u0007" + half, half + "측정" + half,
                VALID + "#{1+1}", VALID + "${user.home}", VALID + "!"};
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키 설정이 아예 없으면 시작되지 않는다")
    void failsWhenKeyIsAbsent() {
        // 셸의 환경변수와 JVM 시스템 속성이 섞이지 않게 두 속성 원천을 빼고, 키를 넣지 않는다
        AtomicBoolean keyPresent = new AtomicBoolean(true);
        new ApplicationContextRunner()
                .withInitializer(context -> {
                    context.getEnvironment().setActiveProfiles("local", "loadtest");
                    MutablePropertySources sources = context.getEnvironment().getPropertySources();
                    sources.remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
                    sources.remove(StandardEnvironment.SYSTEM_PROPERTIES_PROPERTY_SOURCE_NAME);
                    keyPresent.set(context.getEnvironment().containsProperty(LoadTestAccessKey.NAME));
                })
                .withUserConfiguration(LoadTestAccessKey.class)
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().rootCause().hasMessageContaining(LoadTestAccessKey.NAME));
        assertThat(keyPresent).isFalse();
    }

    @Test
    @DisplayName("측정 전용 프로필은 접근 키가 빈 값이면 시작되지 않는다")
    void failsWithEmptyKey() {
        runnerWithKey("").run(context -> assertThat(context).hasFailed()
                .getFailure().rootCause().hasMessageContaining(LoadTestAccessKey.NAME));
    }

    @ParameterizedTest(name = "[{index}]")
    @MethodSource("rejectedKeys")
    @DisplayName("접근 키는 영문·숫자·-·_로 32자 이상 256자 이하가 아니면 앱이 시작되지 않는다(짧음, 김, 앞뒤 공백, 줄바꿈·제어 문자·한글, 설정 식, 다른 기호)")
    void failsWithKeyThatCannotBeSentAsHeader(String key) {
        runnerWithKey(key).run(context -> assertThat(context).hasFailed()
                .getFailure().rootCause().hasMessageContaining(LoadTestAccessKey.NAME));
    }

    @Test
    @DisplayName("32자와 256자 키는 받아들이고, 설정 식으로 바꾸지 않은 원래 값과만 맞는다")
    void acceptsBoundaryLengthsAsLiteral() {
        for (String key : new String[] {"a".repeat(LoadTestAccessKey.MIN_LENGTH), "z".repeat(LoadTestAccessKey.MAX_LENGTH), VALID}) {
            runnerWithKey(key).run(context -> {
                assertThat(context).hasNotFailed();
                LoadTestAccessKey accessKey = context.getBean(LoadTestAccessKey.class);
                assertThat(accessKey.matches(key)).isTrue();
                assertThat(accessKey.matches(key + "x")).isFalse();
                assertThat(accessKey.matches(null)).isFalse();
            });
        }
    }

    @Test
    @DisplayName("측정 전용 프로필이 꺼져 있으면 접근 키가 없어도 앱이 시작되고 키 객체도 없다")
    void absentWithoutLoadTestProfile() {
        new ApplicationContextRunner()
                .withInitializer(context -> context.getEnvironment().setActiveProfiles("prod"))
                .withUserConfiguration(LoadTestAccessKey.class)
                .run(context -> assertThat(context).hasNotFailed().doesNotHaveBean(LoadTestAccessKey.class));
    }

    // withPropertyValues는 값의 앞뒤 공백을 지우므로 값을 그대로 담은 속성 원천을 맨 앞에 넣는다
    private ApplicationContextRunner runnerWithKey(String key) {
        // 맨 앞 속성 원천에 키를 넣어, 셸에서 export한 같은 이름의 환경변수가 읽히지 않게 가린다
        Map<String, Object> properties = Map.of(LoadTestAccessKey.NAME, key);
        return new ApplicationContextRunner()
                .withInitializer(context -> {
                    context.getEnvironment().setActiveProfiles("local", "loadtest");
                    context.getEnvironment().getPropertySources().addFirst(new MapPropertySource("raw", properties));
                })
                .withUserConfiguration(LoadTestAccessKey.class);
    }
}
