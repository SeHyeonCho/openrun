package com.openrun.reservation.booking.application;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.MutableClock;
import com.openrun.reservation.MutableClockConfiguration;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.OrderRepository;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;
import java.util.function.Function;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import org.assertj.core.api.AbstractThrowableAssert;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

@SpringBootTest
@ConditionalUpdateGeneralHold
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class, MutableClockConfiguration.class})
class ConditionalUpdateGeneralHoldTest {

    private static final Instant NOW = Instant.parse("2026-11-04T10:00:00Z");
    private static final Instant HELD_UNTIL = NOW.plus(Duration.ofMinutes(10));
    private static final Instant SALES_CLOSE_AT = NOW.plus(Duration.ofDays(1));
    private static final Instant JUST_BEFORE_CLOSE = SALES_CLOSE_AT.minus(1, ChronoUnit.MICROS);
    private static final Long OTHER_BUYER = 1L;
    private static final Long LATE_BUYER = 2L;
    private static final Long THIRD_BUYER = 3L;
    private static final String CHANGING_SEATS = "UPDATE seat %";
    private static final String LOCKING_SEATS = "%from seat %for update%";
    private static final String LOCKING_ORDERS = "%from orders %for update%";

    @Autowired
    private HoldService holdService;

    @Autowired
    private OrderService orderService;

    @Autowired
    private MutableClock clock;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private OrderRepository orderRepository;

    @Autowired
    private PlatformTransactionManager transactionManager;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    private Showtime showtime;
    private CompletableFuture<String> lateHold;

    @BeforeEach
    void setUp() {
        clock.setInstant(NOW);
        Performance performance = performanceRepository.save(Performance.create("자유석 조건부 UPDATE 테스트 공연", "테스트 공연장"));
        Instant startsAt = SALES_CLOSE_AT.plus(Duration.ofHours(1));
        showtime = showtimeRepository.save(Showtime.create(performance, SeatType.GENERAL, startsAt,
                startsAt.plus(Duration.ofHours(2)), NOW.minus(Duration.ofHours(1)), SALES_CLOSE_AT, 10, 4));
    }

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("다른 구매자가 마지막 좌석을 잡는 중이면 기다렸다가, 그 선점이 끝나면 거절되고 주문을 남기지 않는다")
    void waitingHoldIsRejectedWhenAnotherHoldCommits() throws Exception {
        Long seatId = saveSeat("1");

        inOpenTransaction(transaction -> {
            holdInCurrentTransaction(OTHER_BUYER, 1);
            sendLateHoldWaitingIn(CHANGING_SEATS, 1);
        });

        assertLateHoldRejected(SeatHoldRejection.SEAT_NOT_AVAILABLE);
        assertThat(seatStatusOwnedBy(OTHER_BUYER, seatId)).isEqualTo("HELD");
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(1);
    }

    @Test
    @DisplayName("다른 구매자가 마지막 좌석을 잡는 중이면 기다렸다가, 그 선점이 되돌려지면 그 좌석을 선점한다")
    void waitingHoldSucceedsWhenAnotherHoldRollsBack() throws Exception {
        Long seatId = saveSeat("1");

        inOpenTransaction(transaction -> {
            holdInCurrentTransaction(OTHER_BUYER, 1);
            sendLateHoldWaitingIn(CHANGING_SEATS, 1);
            transaction.setRollbackOnly();
        });

        lateHold.get(30, TimeUnit.SECONDS);
        assertThat(seatStatusOwnedBy(LATE_BUYER, seatId)).isEqualTo("HELD");
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @Test
    @DisplayName("기다린 뒤에 두 석 가운데 한 석만 남으면 거절되고 남은 좌석은 그대로다")
    void waitingHoldTakesNothingWhenOnlyOneOfTwoSeatsRemains() throws Exception {
        saveSeat("1");
        Long remaining = saveSeat("2");
        Map<String, Object> before = seatRow(remaining);

        inOpenTransaction(transaction -> {
            holdInCurrentTransaction(OTHER_BUYER, 1);
            sendLateHoldWaitingIn(CHANGING_SEATS, 2);
        });

        assertLateHoldRejected(SeatHoldRejection.SEAT_NOT_AVAILABLE);
        assertThat(seatRow(remaining)).isEqualTo(before);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @Test
    @DisplayName("기다리던 좌석을 놓쳐도 그사이 취소된 좌석이 있으면 다시 처리해 그 좌석을 선점한다")
    void restartedHoldTakesSeatCancelledMeanwhile() throws Exception {
        Long cancelled = saveSeat("1");
        saveSeat("2");
        String cancelledOrder = hold(THIRD_BUYER, 1);

        inOpenTransaction(transaction -> {
            holdInCurrentTransaction(OTHER_BUYER, 1);
            sendLateHoldWaitingIn(CHANGING_SEATS, 1);
            CompletableFuture.runAsync(() -> orderService.cancel(THIRD_BUYER, cancelledOrder)).join();
        });

        lateHold.get(30, TimeUnit.SECONDS);
        assertThat(seatStatusOwnedBy(LATE_BUYER, cancelled)).isEqualTo("HELD");
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD'")).isEqualTo(2);
    }

    @Test
    @DisplayName("다른 구매자가 취소하는 중인 좌석은 기다리지 않고 지나가 다음 좌석을 선점한다")
    void holdPassesSeatBeingCancelled() {
        Long first = saveSeat("1");
        Long cancelling = saveSeat("2");
        Long last = saveSeat("3");
        String firstOrder = hold(THIRD_BUYER, 1);
        String cancellingOrder = hold(OTHER_BUYER, 1);
        orderService.cancel(THIRD_BUYER, firstOrder);

        inOpenTransaction(transaction -> {
            orderService.cancel(OTHER_BUYER, cancellingOrder);
            CompletableFuture.runAsync(() -> hold(LATE_BUYER, 2)).orTimeout(10, TimeUnit.SECONDS).join();
        });

        assertThat(seatStatusOwnedBy(LATE_BUYER, first)).isEqualTo("HELD");
        assertThat(seatStatusOwnedBy(LATE_BUYER, last)).isEqualTo("HELD");
        assertThat(seatRow(cancelling)).containsEntry("status", "AVAILABLE");
    }

    @Test
    @DisplayName("기한이 지난 좌석을 선점하려고 기다리는 사이 기한 직전에 보낸 원래 구매자의 확정이 끝나면 교착 없이 거절되고 좌석은 한 번만 팔린다")
    void seatIsSoldOnceWhenPreviousBuyerConfirmsJustBeforeHeldUntil() throws Exception {
        Long seatId = saveSeat("1");
        String previous = hold(OTHER_BUYER, 1);

        inOpenTransaction(transaction -> {
            at(HELD_UNTIL.minus(1, ChronoUnit.MICROS), () -> orderService.confirm(OTHER_BUYER, previous));
            at(HELD_UNTIL, () -> sendLateHoldWaitingIn(CHANGING_SEATS, 1));
        });

        assertLateHoldRejected(SeatHoldRejection.SEAT_NOT_AVAILABLE);
        assertThat(seatStatusOwnedBy(OTHER_BUYER, seatId)).isEqualTo("SOLD");
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @Test
    @DisplayName("기한이 지난 두 석을 선점하는 사이 원래 구매자가 확정을 보내도 교착 없이 선점은 성공하고 확정은 기한이 지나 거절된다")
    void expiredSeatsAreHeldWithoutDeadlockWhilePreviousBuyerConfirms() throws Exception {
        // 확정은 좌석을 ID 순으로 잠근다. 이름의 글자 순(10, 2)은 ID 순과 반대라, 이름 순으로 잡으면 서로 기다린다
        List<Long> seatIds = List.of(saveSeat("2"), saveSeat("10"));
        String previous = hold(OTHER_BUYER, 2);
        clock.setInstant(HELD_UNTIL);

        CompletableFuture<OrderResponse> confirm = new CompletableFuture<>();
        inOpenTransaction(transaction -> {
            seatRepository.findAllByIdForUpdate(List.of(seatIds.get(1)));
            sendLateHoldWaitingIn(CHANGING_SEATS, 2);
            confirm.completeAsync(() -> orderService.confirm(OTHER_BUYER, previous));
            awaitWaitingIn(LOCKING_SEATS);
        });

        lateHold.get(30, TimeUnit.SECONDS);
        assertThatCause(confirm).isInstanceOfSatisfying(OrderRejectedException.class,
                e -> assertThat(e.getRejection()).isEqualTo(OrderRejection.ORDER_EXPIRED));
        assertThat(seatIds).allSatisfy(seatId -> assertThat(seatStatusOwnedBy(LATE_BUYER, seatId)).isEqualTo("HELD"));
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'EXPIRED' AND buyer_id = " + OTHER_BUYER))
                .isEqualTo(1);
    }

    @Test
    @DisplayName("좌석을 바꾸려고 기다리는 사이 판매가 끝나면 SALES_CLOSED로 거절하고 좌석과 주문은 그대로다")
    void holdThatWaitedForSeatPastSalesCloseIsRejected() throws Exception {
        Long seatId = saveSeat("1");
        clock.setInstant(JUST_BEFORE_CLOSE);

        assertSalesClosesWhileWaiting(() -> seatRepository.findAllByIdForUpdate(List.of(seatId)), CHANGING_SEATS);
    }

    @Test
    @DisplayName("기한이 지난 이전 주문의 잠금을 기다리는 사이 판매가 끝나면 SALES_CLOSED로 거절하고 이전 주문과 좌석은 그대로다")
    void holdThatWaitedForPreviousOrderPastSalesCloseIsRejected() throws Exception {
        saveSeat("1");
        clock.setInstant(JUST_BEFORE_CLOSE.minus(Duration.ofMinutes(10)));
        hold(OTHER_BUYER, 1);
        Long previousOrderId = jdbcTemplate.queryForObject("SELECT id FROM orders", Long.class);
        clock.setInstant(JUST_BEFORE_CLOSE);

        assertSalesClosesWhileWaiting(() -> orderRepository.findByIdForUpdate(previousOrderId), LOCKING_ORDERS);
    }

    private void assertSalesClosesWhileWaiting(Runnable lockRow, String waitingQuery) throws Exception {
        Map<String, List<Map<String, Object>>> before = bookingRows();
        inOpenTransaction(transaction -> {
            lockRow.run();
            sendLateHoldWaitingIn(waitingQuery, 1);
            clock.setInstant(SALES_CLOSE_AT);
        });
        assertLateHoldRejected(SeatHoldRejection.SALES_CLOSED);
        assertThat(bookingRows()).isEqualTo(before);
    }

    // 먼저 온 요청을 끝나지 않은 트랜잭션으로 두고, 늦은 선점이 기다리기 시작한 뒤에 끝낸다
    private void inOpenTransaction(Consumer<TransactionStatus> work) {
        TransactionTemplate template = new TransactionTemplate(transactionManager);
        template.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        template.executeWithoutResult(work);
    }

    private void holdInCurrentTransaction(Long buyerId, int quantity) {
        orderService.hold(buyerId, UUID.randomUUID(), request(quantity)).orElseThrow().orThrow();
    }

    private void sendLateHoldWaitingIn(String waitingQuery, int quantity) {
        Instant arrival = clock.instant();
        lateHold = CompletableFuture.supplyAsync(() -> at(arrival, () -> hold(LATE_BUYER, quantity)));
        awaitWaitingIn(waitingQuery);
    }

    private void awaitWaitingIn(String waitingQuery) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM information_schema.processlist"
                + " WHERE id <> CONNECTION_ID() AND info LIKE ?", Integer.class, waitingQuery) < 1) {
            assertThat(System.nanoTime()).isLessThan(deadline);
            try {
                Thread.sleep(20);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(e);
            }
        }
    }

    private void at(Instant arrival, Runnable request) {
        at(arrival, () -> {
            request.run();
            return null;
        });
    }

    private <T> T at(Instant arrival, Supplier<T> request) {
        clock.setArrivalForCurrentThread(arrival);
        try {
            return request.get();
        } finally {
            clock.clearArrivalForCurrentThread();
        }
    }

    private String hold(Long buyerId, int quantity) {
        return holdService.hold(buyerId, UUID.randomUUID(), request(quantity)).token();
    }

    private CreateOrderRequest request(int quantity) {
        return new CreateOrderRequest(showtime.getId(), null, quantity, "밤산책");
    }

    private void assertLateHoldRejected(SeatHoldRejection rejection) {
        assertThatCause(lateHold).isInstanceOfSatisfying(SeatHoldRejectedException.class,
                e -> assertThat(e.getRejection()).isEqualTo(rejection));
        assertThat(jdbcTemplate.queryForObject("SELECT rejection_code FROM hold_request WHERE buyer_id = ?",
                String.class, LATE_BUYER)).isEqualTo(rejection.name());
    }

    private AbstractThrowableAssert<?, ?> assertThatCause(CompletableFuture<?> request) {
        return assertThatThrownBy(() -> request.get(30, TimeUnit.SECONDS)).cause();
    }

    private Long saveSeat(String label) {
        return seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, label)).getId();
    }

    private String seatStatusOwnedBy(Long buyerId, Long seatId) {
        return jdbcTemplate.queryForObject("""
                SELECT s.status FROM seat s
                JOIN orders o ON o.id = s.current_order_id
                JOIN order_seat os ON os.order_id = o.id AND os.seat_id = s.id
                WHERE o.buyer_id = ? AND s.id = ?
                """, String.class, buyerId, seatId);
    }

    private Map<String, Object> seatRow(Long seatId) {
        return jdbcTemplate.queryForMap("SELECT * FROM seat WHERE id = ?", seatId);
    }

    private Map<String, List<Map<String, Object>>> bookingRows() {
        return Stream.of("seat", "orders", "order_seat").collect(Collectors.toMap(Function.identity(),
                table -> jdbcTemplate.queryForList("SELECT * FROM " + table + " ORDER BY id")));
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }
}
