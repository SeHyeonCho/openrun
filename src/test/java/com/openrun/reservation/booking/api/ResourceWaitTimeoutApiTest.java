package com.openrun.reservation.booking.api;

import static com.openrun.reservation.TestLogin.loginAs;
import static com.openrun.reservation.TestLogin.publicIdOf;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;

import com.jayway.jsonpath.JsonPath;
import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.ProductionWaitLimits;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.application.CreateOrderRequest;
import com.openrun.reservation.booking.application.HoldService;
import com.openrun.reservation.booking.application.OrderService;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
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
import org.springframework.transaction.support.TransactionTemplate;

@SpringBootTest
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@ContextConfiguration(initializers = ProductionWaitLimits.class)
@AutoConfigureMockMvc
class ResourceWaitTimeoutApiTest {

    private static final Duration CLIENT_TIMEOUT = Duration.ofSeconds(10);
    private static final Duration LOCK_WAIT = Duration.ofSeconds(2);
    private static final List<String> BOOKING_TABLES = List.of("hold_request", "showtime_buyer", "seat", "orders",
            "order_seat", "showtime_entry_sequence", "order_entry_number");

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

    @Autowired
    private HoldService holdService;

    @Autowired
    private OrderService orderService;

    @Autowired
    private TransactionTemplate transactionTemplate;

    @AfterEach
    void cleanUp() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("다른 트랜잭션이 좌석을 잠근 동안 선점하면 잠금 대기 상한 안에 503으로 끝나고 주문·좌석·선점 요청 기록을 남기지 않는다")
    void holdWaitingForSeatLockFailsFast() throws Exception {
        Showtime showtime = createShowtime(SeatType.RESERVED);
        Seat seat = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1"));
        Long buyerId = 1L;

        Timed timed;
        try (Connection other = lockRows("SELECT id FROM seat WHERE id = ? FOR UPDATE", seat.getId())) {
            timed = timed(holdRequest(buyerId, UUID.randomUUID(), showtime, seat));
            other.rollback();
        }

        expectServiceUnavailableWithinLockWait(timed);
        assertThat(count("SELECT COUNT(*) FROM orders")).isZero();
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isZero();
        assertThat(count("SELECT COUNT(*) FROM hold_request")).isZero();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'AVAILABLE' AND id = " + seat.getId())).isOne();
    }

    @Test
    @DisplayName("첫 선점이 끝나기 전에 같은 식별자로 다시 보낸 요청은 503으로 끝나고 아무것도 남기지 않으며, 첫 선점이 끝난 뒤 다시 보내면 처음 주문을 돌려준다")
    void resendDuringFirstHoldFailsFastAndLaterReplaysFirstOrder() throws Exception {
        Showtime showtime = createShowtime(SeatType.RESERVED);
        Seat seat = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1"));
        Long buyerId = 1L;
        UUID key = UUID.randomUUID();
        RequestBuilder resend = holdRequest(buyerId, key, showtime, seat);
        Map<String, List<Map<String, Object>>> beforeFirstHold = bookingRows();

        CountDownLatch held = new CountDownLatch(1);
        CountDownLatch finish = new CountDownLatch(1);
        ExecutorService executor = Executors.newSingleThreadExecutor();
        String token;
        try {
            Future<String> firstHold = executor.submit(() -> transactionTemplate.execute(status -> {
                String heldToken = holdService.hold(buyerId, key,
                        new CreateOrderRequest(showtime.getId(), List.of(seat.getId()), null, "밤산책")).token();
                held.countDown();
                awaitQuietly(finish);
                return heldToken;
            }));
            assertThat(held.await(10, TimeUnit.SECONDS)).isTrue();

            expectServiceUnavailableWithinLockWait(timed(resend));
            assertThat(bookingRows()).isEqualTo(beforeFirstHold);

            finish.countDown();
            token = firstHold.get(10, TimeUnit.SECONDS);
        } finally {
            finish.countDown();
            executor.shutdownNow();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }

        Map<String, List<Map<String, Object>>> afterFirstHold = bookingRows();
        MockHttpServletResponse replayed = mockMvc.perform(resend).andReturn().getResponse();
        assertThat(replayed.getStatus()).isEqualTo(201);
        assertThat(JsonPath.<String>read(replayed.getContentAsString(), "$.token")).isEqualTo(token);
        assertThat(count("SELECT COUNT(*) FROM orders")).isOne();
        assertThat(bookingRows()).isEqualTo(afterFirstHold);
    }

    @ParameterizedTest
    @ValueSource(strings = {"confirm", "cancel"})
    @DisplayName("다른 트랜잭션이 구매자 잠금을 쥔 동안 확정하거나 취소하면 잠금 대기 상한 안에 503으로 끝나고 주문·주문좌석·좌석·선점 요청 기록을 바꾸지 않는다")
    void confirmOrCancelWaitingForBuyerLockFailsFast(String action) throws Exception {
        Showtime showtime = createShowtime(SeatType.RESERVED);
        Seat seat = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1"));
        Long buyerId = 1L;
        String token = holdService.hold(buyerId, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), List.of(seat.getId()), null, "밤산책")).token();
        Map<String, List<Map<String, Object>>> before = bookingRows();

        Timed timed;
        try (Connection other = lockRows("SELECT showtime_id FROM showtime_buyer WHERE showtime_id = ? FOR UPDATE",
                showtime.getId())) {
            timed = timed(post("/api/orders/{token}/{action}", token, action).with(loginAs(buyerId)).with(csrf()));
            other.rollback();
        }

        expectServiceUnavailableWithinLockWait(timed);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD'")).isOne();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'HELD' AND id = " + seat.getId())).isOne();
        assertThat(bookingRows()).isEqualTo(before);
    }

    @Test
    @DisplayName("다른 트랜잭션이 회차 순번을 잠근 동안 자유석 주문을 확정하면 잠금 대기 상한 안에 503으로 끝나고 주문은 선점 상태로 남으며 입장번호를 배정하지 않는다")
    void generalConfirmWaitingForEntrySequenceFailsFast() throws Exception {
        Showtime showtime = createShowtime(SeatType.GENERAL);
        seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, "1"));
        seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, "2"));
        orderService.confirm(2L, holdOneGeneralSeat(2L, showtime));
        Long buyerId = 1L;
        String token = holdOneGeneralSeat(buyerId, showtime);
        Map<String, List<Map<String, Object>>> before = bookingRows();

        Timed timed;
        try (Connection other = lockRows(
                "SELECT showtime_id FROM showtime_entry_sequence WHERE showtime_id = ? FOR UPDATE", showtime.getId())) {
            timed = timed(post("/api/orders/{token}/confirm", token).with(loginAs(buyerId)).with(csrf()));
            other.rollback();
        }

        expectServiceUnavailableWithinLockWait(timed);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD' AND buyer_id = " + buyerId)).isOne();
        assertThat(bookingRows()).isEqualTo(before);
    }

    private RequestBuilder holdRequest(Long buyerId, UUID key, Showtime showtime, Seat seat) {
        return post("/api/orders").with(loginAs(buyerId)).with(csrf())
                .contentType(MediaType.APPLICATION_JSON)
                .header("Idempotency-Key", key.toString())
                .header("Expected-Buyer-Id", publicIdOf(buyerId))
                .content("""
                        {"showtimeId": %d, "seatIds": [%d], "buyerName": "밤산책"}
                        """.formatted(showtime.getId(), seat.getId()));
    }

    private String holdOneGeneralSeat(Long buyerId, Showtime showtime) {
        return holdService.hold(buyerId, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), null, 1, "밤산책")).token();
    }

    private void expectServiceUnavailableWithinLockWait(Timed timed) throws Exception {
        assertThat(timed.response().getStatus()).isEqualTo(503);
        assertThat(timed.response().getContentType()).startsWith(MediaType.APPLICATION_PROBLEM_JSON_VALUE);
        assertThat(timed.response().getContentAsString()).contains("\"serverTime\"");
        assertThat(timed.elapsed()).isGreaterThanOrEqualTo(LOCK_WAIT.minusMillis(100)).isLessThan(CLIENT_TIMEOUT);
    }

    private Connection lockRows(String sql, Long id) throws Exception {
        Connection connection = dataSource.getConnection();
        connection.setAutoCommit(false);
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setLong(1, id);
            statement.executeQuery().close();
        }
        return connection;
    }

    private void awaitQuietly(CountDownLatch latch) {
        try {
            assertThat(latch.await(30, TimeUnit.SECONDS)).isTrue();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }

    private Timed timed(RequestBuilder request) throws Exception {
        long started = System.nanoTime();
        MockHttpServletResponse response = mockMvc.perform(request).andReturn().getResponse();
        return new Timed(response, Duration.ofNanos(System.nanoTime() - started));
    }

    private Showtime createShowtime(SeatType seatType) {
        Performance performance = performanceRepository.save(Performance.create("대기 상한 테스트 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, seatType,
                startsAt, startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 10, 4));
    }

    private Map<String, List<Map<String, Object>>> bookingRows() {
        return BOOKING_TABLES.stream().collect(Collectors.toMap(table -> table,
                table -> jdbcTemplate.queryForList("SELECT * FROM " + table + " ORDER BY 1, 2")));
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }

    private record Timed(MockHttpServletResponse response, Duration elapsed) {
    }
}
