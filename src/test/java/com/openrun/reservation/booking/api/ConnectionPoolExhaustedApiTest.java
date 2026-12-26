package com.openrun.reservation.booking.api;

import static com.openrun.reservation.TestLogin.loginAs;
import static com.openrun.reservation.TestLogin.publicIdOf;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.ProductionWaitLimits;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.sql.Connection;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.RequestBuilder;

@SpringBootTest(properties = "spring.datasource.hikari.maximum-pool-size=" + ConnectionPoolExhaustedApiTest.POOL_SIZE)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@ContextConfiguration(initializers = ProductionWaitLimits.class)
@AutoConfigureMockMvc
class ConnectionPoolExhaustedApiTest {

    static final int POOL_SIZE = 2;
    private static final Duration CONNECTION_WAIT = Duration.ofSeconds(2);
    private static final Duration CLIENT_TIMEOUT = Duration.ofSeconds(10);

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private DataSource dataSource;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @AfterEach
    void cleanUp() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("커넥션 풀이 모두 쓰이는 동안 온 요청은 커넥션 대기 상한 안에 503 Problem Details로 끝난다")
    void requestWaitingForConnectionFailsFast() throws Exception {
        expectServiceUnavailableWhileAllConnectionsAreHeld(get("/api/performances/{performanceId}", 1L));
    }

    @Test
    @DisplayName("커넥션을 얻지 못한 선점은 503으로 끝나고 주문·좌석·선점 요청 기록을 남기지 않으며, 같은 식별자로 다시 보내면 선점된다")
    void holdWithoutConnectionChangesNothingAndCanBeResent() throws Exception {
        Showtime showtime = reservedShowtime();
        Seat seat = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1"));
        Long buyerId = 1L;
        RequestBuilder hold = post("/api/orders").with(loginAs(buyerId)).with(csrf())
                .contentType(MediaType.APPLICATION_JSON)
                .header("Idempotency-Key", UUID.randomUUID().toString())
                .header("Expected-Buyer-Id", publicIdOf(buyerId))
                .content("""
                        {"showtimeId": %d, "seatIds": [%d], "buyerName": "밤산책"}
                        """.formatted(showtime.getId(), seat.getId()));

        expectServiceUnavailableWhileAllConnectionsAreHeld(hold);

        assertThat(count("SELECT COUNT(*) FROM orders")).isZero();
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isZero();
        assertThat(count("SELECT COUNT(*) FROM hold_request")).isZero();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'AVAILABLE' AND id = " + seat.getId())).isOne();

        assertThat(mockMvc.perform(hold).andReturn().getResponse().getStatus()).isEqualTo(201);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD'")).isOne();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'HELD' AND id = " + seat.getId())).isOne();
    }

    private void expectServiceUnavailableWhileAllConnectionsAreHeld(RequestBuilder request) throws Exception {
        List<Connection> held = new ArrayList<>();
        MockHttpServletResponse response;
        Duration elapsed;
        try {
            for (int i = 0; i < POOL_SIZE; i++) {
                held.add(dataSource.getConnection());
            }
            long started = System.nanoTime();
            response = mockMvc.perform(request).andReturn().getResponse();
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

    private Showtime reservedShowtime() {
        Performance performance = performanceRepository.save(Performance.create("커넥션 고갈 테스트 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED,
                startsAt, startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 10, 4));
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }
}
