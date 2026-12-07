package com.openrun.reservation.loadtest;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.regex.Pattern;
import org.springframework.context.annotation.Profile;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.PropertySource;
import org.springframework.stereotype.Component;

@Component
@Profile("loadtest")
public class LoadTestAccessKey {

    static final String NAME = "LOADTEST_TOKEN";
    static final int MIN_LENGTH = 32;
    static final int MAX_LENGTH = 256;
    private static final Pattern ALLOWED = Pattern.compile("[A-Za-z0-9_-]{" + MIN_LENGTH + "," + MAX_LENGTH + "}");

    private final byte[] key;

    public LoadTestAccessKey(ConfigurableEnvironment environment) {
        String raw = rawValue(environment);
        if (!ALLOWED.matcher(raw).matches()) {
            throw new IllegalStateException("측정 전용 프로필(loadtest)은 접근 키(" + NAME + ")가 영문·숫자·-·_로 "
                    + MIN_LENGTH + "자 이상 " + MAX_LENGTH + "자 이하여야 시작한다. 요청 헤더로 그대로 보낼 수 있는 값이어야 한다");
        }
        this.key = raw.getBytes(StandardCharsets.US_ASCII);
    }

    public boolean matches(String provided) {
        return provided != null && MessageDigest.isEqual(key, provided.getBytes(StandardCharsets.UTF_8));
    }

    // 설정 자리표시자(${...})나 식(#{...})으로 바뀌지 않도록, 우선순위 순서대로 속성 원천에서 값을 그대로 읽는다
    private static String rawValue(ConfigurableEnvironment environment) {
        for (PropertySource<?> source : environment.getPropertySources()) {
            Object value = source.getProperty(NAME);
            if (value != null) {
                return value.toString();
            }
        }
        return "";
    }
}
