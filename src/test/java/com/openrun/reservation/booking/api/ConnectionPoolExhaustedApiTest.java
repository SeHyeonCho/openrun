package com.openrun.reservation.booking.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;

import com.openrun.reservation.TestcontainersConfiguration;
import java.sql.Connection;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import javax.sql.DataSource;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.MockMvc;

@SpringBootTest(properties = "spring.datasource.hikari.maximum-pool-size=" + ConnectionPoolExhaustedApiTest.POOL_SIZE)
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
class ConnectionPoolExhaustedApiTest {

    static final int POOL_SIZE = 2;
    private static final Duration CONNECTION_WAIT = Duration.ofSeconds(2);
    private static final Duration CLIENT_TIMEOUT = Duration.ofSeconds(10);

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private DataSource dataSource;

    @Test
    @DisplayName("커넥션 풀이 모두 쓰이는 동안 온 요청은 커넥션 대기 상한 안에 503 Problem Details로 끝난다")
    void requestWaitingForConnectionFailsFast() throws Exception {
        List<Connection> held = new ArrayList<>();
        MockHttpServletResponse response;
        Duration elapsed;
        try {
            for (int i = 0; i < POOL_SIZE; i++) {
                held.add(dataSource.getConnection());
            }
            long started = System.nanoTime();
            response = mockMvc.perform(get("/api/performances/{performanceId}", 1L)).andReturn().getResponse();
            elapsed = Duration.ofNanos(System.nanoTime() - started);
        } finally {
            for (Connection connection : held) {
                connection.close();
            }
        }

        assertThat(response.getStatus()).isEqualTo(503);
        assertThat(response.getContentType()).startsWith(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        assertThat(response.getHeader("Retry-After")).isEqualTo("1");
        assertThat(response.getContentAsString()).contains("\"serverTime\"");
        assertThat(elapsed).isGreaterThanOrEqualTo(CONNECTION_WAIT.minusMillis(100)).isLessThan(CLIENT_TIMEOUT);
    }
}
