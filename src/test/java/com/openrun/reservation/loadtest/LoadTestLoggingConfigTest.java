package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.TestcontainersConfiguration;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.core.env.Environment;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest
@Import(TestcontainersConfiguration.class)
@ActiveProfiles("loadtest")
class LoadTestLoggingConfigTest {

    @Autowired
    private Environment environment;

    @Test
    @DisplayName("측정 전용 프로필은 SQL과 바인딩 값을 로그로 남기지 않는다")
    void doesNotLogSql() {
        assertThat(environment.getProperty("logging.level.org.hibernate.SQL")).isEqualTo("info");
        assertThat(environment.getProperty("logging.level.org.hibernate.orm.jdbc.bind")).isEqualTo("info");
        assertThat(environment.getProperty("spring.jpa.properties.hibernate.format_sql")).isEqualTo("false");
    }
}
