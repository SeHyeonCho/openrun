package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import com.openrun.reservation.buyer.domain.Buyer;
import com.openrun.reservation.buyer.domain.BuyerRepository;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.Instant;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.ActiveProfiles;

@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@ActiveProfiles("loadtest")
class LoadTestLoginHttpTest {

    @Value("${openrun.loadtest.token}")
    private String loadTestToken;

    private final HttpClient client = HttpClient.newHttpClient();

    @LocalServerPort
    private int port;

    @Autowired
    private BuyerRepository buyerRepository;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("측정용 로그인은 로그인 전 CSRF 토큰을 버리고 새 토큰을 내려 줘서, 로그인 전 토큰으로는 선점할 수 없다")
    void rotatesCsrfTokenOnLogin() throws Exception {
        Buyer buyer = buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자1"));
        Showtime showtime = openShowtime();
        Long seatId = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1")).getId();

        HttpResponse<String> page = send(HttpRequest.newBuilder(uri("/api/performances/" + showtime.getPerformance().getId()))
                .GET().build());
        String before = cookie(page, "XSRF-TOKEN");

        HttpResponse<String> login = send(HttpRequest.newBuilder(uri("/api/loadtest/login"))
                .header("X-Loadtest-Token", loadTestToken)
                .header("Cookie", "XSRF-TOKEN=" + before)
                .header("X-XSRF-TOKEN", before)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("{\"buyerId\": \"%s\"}".formatted(buyer.getPublicId())))
                .build());
        String session = cookie(login, "JSESSIONID");
        String after = cookie(login, "XSRF-TOKEN");

        assertThat(login.statusCode()).isEqualTo(200);
        assertThat(after).isNotBlank().isNotEqualTo(before);
        assertThat(hold(session, after, before, buyer.getPublicId(), showtime.getId(), seatId).statusCode())
                .isEqualTo(403);
        assertThat(hold(session, after, after, buyer.getPublicId(), showtime.getId(), seatId).statusCode())
                .isEqualTo(201);
    }

    private HttpResponse<String> hold(String session, String cookieToken, String headerToken, String buyerId,
            Long showtimeId, Long seatId) throws IOException, InterruptedException {
        return send(HttpRequest.newBuilder(uri("/api/orders"))
                .header("Cookie", "JSESSIONID=" + session + "; XSRF-TOKEN=" + cookieToken)
                .header("X-XSRF-TOKEN", headerToken)
                .header("Idempotency-Key", UUID.randomUUID().toString())
                .header("Expected-Buyer-Id", buyerId)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString("""
                        {"showtimeId": %d, "seatIds": [%d], "buyerName": "측정구매자1"}
                        """.formatted(showtimeId, seatId)))
                .build());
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

    private Showtime openShowtime() {
        Performance performance = performanceRepository.save(Performance.create("측정 로그인 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED,
                startsAt, startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 2, 4));
    }
}
