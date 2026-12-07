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
        if (!token.equals(token.strip())) {
            throw new IllegalStateException("측정 접근 키(LOADTEST_TOKEN)의 앞뒤에 공백이 있다. "
                    + "요청 헤더는 앞뒤 공백이 지워져 키와 맞지 않으므로 공백 없이 정한다");
        }
        if (token.length() < MIN_TOKEN_LENGTH) {
            throw new IllegalStateException(
                    "측정 전용 프로필(loadtest)은 " + MIN_TOKEN_LENGTH + "자 이상의 접근 키(LOADTEST_TOKEN)가 있어야 시작한다");
        }
    }
}
