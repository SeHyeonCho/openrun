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
class LoadTestShutdownConfigTest {

    @Autowired
    private Environment environment;

    @Test
    @DisplayName("측정 전용 프로필은 앱을 정상 종료하며 진행 중인 요청을 최대 60초 기다린다")
    void waitsSixtySecondsForGracefulShutdown() {
        assertThat(environment.getProperty("server.shutdown")).isEqualTo("graceful");
        assertThat(environment.getProperty("spring.lifecycle.timeout-per-shutdown-phase")).isEqualTo("60s");
    }
}
