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

    private final Environment environment;

    @Override
    public void afterPropertiesSet() {
        if (environment.acceptsProfiles(Profiles.of("prod"))) {
            throw new IllegalStateException("측정 전용 프로필(loadtest)은 운영 프로필(prod)과 함께 켤 수 없다");
        }
    }
}
