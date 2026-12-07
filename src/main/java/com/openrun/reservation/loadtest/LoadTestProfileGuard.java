package com.openrun.reservation.loadtest;

import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.Environment;
import org.springframework.core.env.Profiles;
import org.springframework.stereotype.Component;

@Component
@Profile("loadtest")
@RequiredArgsConstructor
class LoadTestProfileGuard implements InitializingBean {

    static final String TOKEN_PROPERTY = "openrun.loadtest.token";
    static final int MIN_TOKEN_LENGTH = 32;

    private final Environment environment;

    @Override
    public void afterPropertiesSet() {
        if (environment.acceptsProfiles(Profiles.of("prod"))) {
            throw new IllegalStateException("측정 전용 프로필(loadtest)은 운영 프로필(prod)과 함께 켤 수 없다");
        }
        String token = environment.getProperty(TOKEN_PROPERTY, "");
        if (token.length() < MIN_TOKEN_LENGTH || !token.chars().allMatch(LoadTestProfileGuard::isVisibleAscii)) {
            throw new IllegalStateException("측정 전용 프로필(loadtest)은 접근 키(LOADTEST_TOKEN)가 공백·줄바꿈 없는 보이는 ASCII 문자로 "
                    + MIN_TOKEN_LENGTH + "자 이상이어야 시작한다. 요청 헤더로 그대로 보낼 수 있는 값이어야 한다");
        }
    }

    private static boolean isVisibleAscii(int c) {
        return c >= '!' && c <= '~';
    }
}
