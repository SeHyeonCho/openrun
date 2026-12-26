package com.openrun.reservation;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.springframework.boot.env.YamlPropertySourceLoader;
import org.springframework.context.ApplicationContextInitializer;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.PropertySource;
import org.springframework.core.io.ClassPathResource;
import org.springframework.util.Assert;

// 테스트 설정(config/application.yml)이 늘려 둔 대기 상한을 운영 설정(application.yml)의 값으로 되돌린다.
// 운영 상한을 확인하는 테스트에만 쓴다
public class ProductionWaitLimits implements ApplicationContextInitializer<ConfigurableApplicationContext> {

    private static final List<String> KEYS = List.of(
            "spring.datasource.hikari.connection-timeout",
            "spring.datasource.hikari.connection-init-sql");

    @Override
    public void initialize(ConfigurableApplicationContext context) {
        PropertySource<?> production = loadProductionSettings();
        Map<String, Object> limits = new HashMap<>();
        for (String key : KEYS) {
            Object value = production.getProperty(key);
            Assert.state(value != null, () -> "운영 설정에 " + key + " 값이 없다");
            limits.put(key, value);
        }
        context.getEnvironment().getPropertySources().addFirst(new MapPropertySource("productionWaitLimits", limits));
    }

    private PropertySource<?> loadProductionSettings() {
        try {
            return new YamlPropertySourceLoader().load("production", new ClassPathResource("application.yml")).getFirst();
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
