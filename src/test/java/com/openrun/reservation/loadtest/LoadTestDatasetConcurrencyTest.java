package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import tools.jackson.databind.json.JsonMapper;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@ActiveProfiles("loadtest")
class LoadTestDatasetConcurrencyTest {

    @Value("${openrun.loadtest.token}")
    private String loadTestToken;

    private static final int BUYERS = 20;
    private static final int SEATS = 4;

    private final HttpClient client = HttpClient.newHttpClient();

    @LocalServerPort
    private int port;

    @Autowired
    private JsonMapper jsonMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("준비한 측정 데이터에 측정용 구매자들이 동시에 선점해도 좌석마다 한 주문만 잡고 초과 판매가 없다")
    void concurrentHoldsOnPreparedDatasetDoNotOversell() throws Exception {
        Instant salesOpenAt = Instant.now().truncatedTo(ChronoUnit.SECONDS).minus(Duration.ofMinutes(1));
        LoadTestDatasetResponse dataset = prepare(salesOpenAt, salesOpenAt.plus(Duration.ofHours(1)));
        List<Long> seatIds = jdbcTemplate.queryForList(
                "SELECT id FROM seat WHERE showtime_id = ? ORDER BY id", Long.class, dataset.showtimeId());
        List<Session> sessions = new ArrayList<>();
        for (String buyerId : dataset.buyerIds()) {
            sessions.add(login(buyerId));
        }

        List<Integer> statuses = runConcurrently(i -> hold(sessions.get(i), dataset.buyerIds().get(i),
                dataset.showtimeId(), seatIds.get(i % SEATS)));

        long succeeded = statuses.stream().filter(status -> status == 201).count();
        assertThat(statuses).allMatch(status -> status == 201 || status == 409);
        assertThat(succeeded).isPositive().isLessThanOrEqualTo(SEATS);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE showtime_id = ?", dataset.showtimeId()))
                .isEqualTo(succeeded);
        assertThat(count("SELECT COUNT(*) FROM seat WHERE showtime_id = ? AND status = 'HELD'", dataset.showtimeId()))
                .isEqualTo(succeeded);
        assertThat(count("""
                SELECT COUNT(*) FROM (
                    SELECT os.seat_id FROM order_seat os JOIN orders o ON o.id = os.order_id
                    WHERE o.showtime_id = ? GROUP BY os.seat_id HAVING COUNT(*) > 1
                ) duplicated
                """, dataset.showtimeId())).isZero();
        assertThat(count("""
                SELECT COUNT(*) FROM order_seat os JOIN orders o ON o.id = os.order_id
                WHERE o.showtime_id = ?
                """, dataset.showtimeId())).isEqualTo(succeeded);
        assertThat(count("""
                SELECT COUNT(*) FROM seat s
                JOIN order_seat os ON os.seat_id = s.id AND os.order_id = s.current_order_id
                WHERE s.showtime_id = ? AND s.status = 'HELD'
                """, dataset.showtimeId())).isEqualTo(succeeded);
    }

    private List<Integer> runConcurrently(HoldCall call) throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(BUYERS);
        try {
            CountDownLatch ready = new CountDownLatch(BUYERS);
            CountDownLatch start = new CountDownLatch(1);
            List<Future<Integer>> futures = new ArrayList<>();
            for (int i = 0; i < BUYERS; i++) {
                int index = i;
                futures.add(executor.submit(() -> {
                    ready.countDown();
                    start.await();
                    return call.hold(index);
                }));
            }
            ready.await();
            start.countDown();
            List<Integer> statuses = new ArrayList<>();
            for (Future<Integer> future : futures) {
                statuses.add(future.get(30, TimeUnit.SECONDS));
            }
            return statuses;
        } finally {
            executor.shutdownNow();
            executor.awaitTermination(10, TimeUnit.SECONDS);
        }
    }

    private LoadTestDatasetResponse prepare(Instant salesOpenAt, Instant salesCloseAt) throws Exception {
        String token = csrfToken();
        HttpResponse<String> response = send(HttpRequest.newBuilder(uri("/api/loadtest/dataset"))
                .header("X-Loadtest-Token", loadTestToken)
                .header("Cookie", "XSRF-TOKEN=" + token)
                .header("X-XSRF-TOKEN", token)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("""
                        {"seatType": "RESERVED", "rows": 1, "columns": %d, "buyers": %d,
                         "salesOpenAt": "%s", "salesCloseAt": "%s"}
                        """.formatted(SEATS, BUYERS, salesOpenAt, salesCloseAt)))
                .build());
        assertThat(response.statusCode()).isEqualTo(200);
        return jsonMapper.readValue(response.body(), LoadTestDatasetResponse.class);
    }

    private Session login(String buyerId) throws Exception {
        String token = csrfToken();
        HttpResponse<String> response = send(HttpRequest.newBuilder(uri("/api/loadtest/login"))
                .header("X-Loadtest-Token", loadTestToken)
                .header("Cookie", "XSRF-TOKEN=" + token)
                .header("X-XSRF-TOKEN", token)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{\"buyerId\": \"%s\"}".formatted(buyerId)))
                .build());
        assertThat(response.statusCode()).isEqualTo(200);
        return new Session(cookie(response, "JSESSIONID"), cookie(response, "XSRF-TOKEN"));
    }

    private int hold(Session session, String buyerId, Long showtimeId, Long seatId)
            throws IOException, InterruptedException {
        return send(HttpRequest.newBuilder(uri("/api/orders"))
                .header("Cookie", "JSESSIONID=" + session.id() + "; XSRF-TOKEN=" + session.csrfToken())
                .header("X-XSRF-TOKEN", session.csrfToken())
                .header("Idempotency-Key", UUID.randomUUID().toString())
                .header("Expected-Buyer-Id", buyerId)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("""
                        {"showtimeId": %d, "seatIds": [%d], "buyerName": "측정구매자"}
                        """.formatted(showtimeId, seatId)))
                .build()).statusCode();
    }

    private String csrfToken() throws Exception {
        return cookie(send(HttpRequest.newBuilder(uri("/api/me")).GET().build()), "XSRF-TOKEN");
    }

    private String cookie(HttpResponse<String> response, String name) {
        return response.headers().allValues("Set-Cookie").stream()
                .filter(header -> header.startsWith(name + "="))
                .map(header -> header.substring(name.length() + 1, header.indexOf(';')))
                .filter(value -> !value.isEmpty())
                .reduce((first, last) -> last)
                .orElseThrow(() -> new AssertionError(name + " 쿠키가 없다: " + response.headers().allValues("Set-Cookie")));
    }

    private HttpResponse<String> send(HttpRequest request) throws IOException, InterruptedException {
        return client.send(request, HttpResponse.BodyHandlers.ofString());
    }

    private URI uri(String path) {
        return URI.create("http://localhost:" + port + path);
    }

    private int count(String sql, Object... args) {
        return jdbcTemplate.queryForObject(sql, Integer.class, args);
    }

    private record Session(String id, String csrfToken) {
    }

    @FunctionalInterface
    private interface HoldCall {
        int hold(int index) throws Exception;
    }
}
