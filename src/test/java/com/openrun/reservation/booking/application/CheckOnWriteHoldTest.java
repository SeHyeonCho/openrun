package com.openrun.reservation.booking.application;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.MutableClock;
import com.openrun.reservation.MutableClockConfiguration;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.CheckOnWriteSeatLock;
import com.openrun.reservation.booking.domain.ConditionalUpdateSeatLock;
import com.openrun.reservation.booking.domain.OptimisticSeatLock;
import com.openrun.reservation.booking.domain.Order;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.ReservedSeatLockSelection;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.lang.annotation.Retention;
import java.lang.annotation.RetentionPolicy;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Queue;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Function;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.dao.PessimisticLockingFailureException;
import org.springframework.jdbc.core.JdbcTemplate;

@SpringBootTest(properties = ReservedSeatLockSelection.PROPERTY + "=" + CheckOnWriteHoldTest.InterleavedSeatLock.NAME)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class, MutableClockConfiguration.class,
        CheckOnWriteHoldTest.InterleavedSeatLock.class})
class CheckOnWriteHoldTest {

    private static final Instant NOW = Instant.parse("2026-11-04T10:00:00Z");
    private static final Instant HELD_UNTIL = NOW.plus(Duration.ofMinutes(10));
    private static final Instant SALES_CLOSE_AT = NOW.plus(Duration.ofDays(1));
    private static final Instant JUST_BEFORE_CLOSE = SALES_CLOSE_AT.minus(1, ChronoUnit.MICROS);
    private static final Long OTHER_BUYER = 1L;
    private static final Long LATE_BUYER = 2L;
    private static final Long THIRD_BUYER = 3L;

    @Autowired
    private InterleavedSeatLock seatLock;

    @Autowired
    private List<CheckOnWriteSeatLock> seatLocks;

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
    private DataSource dataSource;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    private Showtime showtime;

    @BeforeEach
    void setUp() {
        clock.setInstant(NOW);
        Performance performance = performanceRepository.save(Performance.create("쓸 때 확인 테스트 공연", "테스트 공연장"));
        Instant startsAt = SALES_CLOSE_AT.plus(Duration.ofHours(1));
        showtime = showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED, startsAt,
                startsAt.plus(Duration.ofHours(2)), NOW.minus(Duration.ofHours(1)), SALES_CLOSE_AT, 10, 4));
    }

    @AfterEach
    void tearDown() {
        clock.clearArrivalForCurrentThread();
        databaseCleaner.clean();
    }

    @EachSeatLock
    @DisplayName("좌석을 읽은 뒤 바꾸기 전에 다른 구매자가 선점하면 늦은 선점은 거절되고 주문을 남기지 않는다")
    void lateHoldIsRejectedWhenAnotherBuyerHoldsFirst(String seatLockName) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        AtomicReference<String> winner = new AtomicReference<>();
        betweenReadAndWrite(() -> winner.set(hold(OTHER_BUYER, seatId)));

        assertRejected(() -> hold(LATE_BUYER, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);

        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(1);
        assertThat(seatStatusOwnedBy(winner.get(), seatId)).isEqualTo("HELD");
        assertThat(recordedRejectionOf(LATE_BUYER)).isEqualTo("SEAT_NOT_AVAILABLE");
        assertThat(orderService.confirm(OTHER_BUYER, winner.get()).status().name()).isEqualTo("CONFIRMED");
    }

    @EachSeatLock
    @DisplayName("좌석을 읽은 뒤 바꾸기 전에 다른 구매자가 선점하고 확정까지 마치면 늦은 선점은 거절되고 좌석은 한 번만 팔린다")
    void seatIsSoldOnceWhenAnotherBuyerConfirmsFirst(String seatLockName) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        AtomicReference<String> winner = new AtomicReference<>();
        betweenReadAndWrite(() -> {
            winner.set(hold(OTHER_BUYER, seatId));
            orderService.confirm(OTHER_BUYER, winner.get());
        });

        assertRejected(() -> hold(LATE_BUYER, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);

        assertSoldOnlyTo(winner.get(), seatId);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @EachSeatLock
    @DisplayName("기한이 지난 좌석을 읽은 뒤 바꾸기 전에 기한 직전에 보낸 원래 구매자의 확정이 끝나면 늦은 선점은 거절되고 좌석은 한 번만 팔린다")
    void seatIsSoldOnceWhenPreviousBuyerConfirmsJustBeforeHeldUntil(String seatLockName) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        String previous = hold(OTHER_BUYER, seatId);
        betweenReadAndWrite(() -> {
            clock.setArrivalForCurrentThread(HELD_UNTIL.minus(1, ChronoUnit.MICROS));
            try {
                orderService.confirm(OTHER_BUYER, previous);
            } finally {
                clock.clearArrivalForCurrentThread();
            }
        });

        clock.setArrivalForCurrentThread(HELD_UNTIL);
        assertRejected(() -> hold(LATE_BUYER, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);

        assertSoldOnlyTo(previous, seatId);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @EachSeatLock
    @DisplayName("기한이 지난 좌석을 읽은 뒤 바꾸기 전에 다른 구매자가 다시 선점하면 늦은 선점은 거절된다")
    void lateHoldIsRejectedWhenAnotherBuyerHoldsExpiredSeatFirst(String seatLockName) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        String expired = hold(THIRD_BUYER, seatId);
        clock.setInstant(HELD_UNTIL);
        AtomicReference<String> winner = new AtomicReference<>();
        betweenReadAndWrite(() -> winner.set(hold(OTHER_BUYER, seatId)));

        assertRejected(() -> hold(LATE_BUYER, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);

        assertThat(seatStatusOwnedBy(winner.get(), seatId)).isEqualTo("HELD");
        assertThat(orderStatus(expired)).isEqualTo("EXPIRED");
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(2);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(2);
    }

    @ParameterizedTest
    @CsvSource({ConditionalUpdateSeatLock.NAME + ", false", OptimisticSeatLock.NAME + ", true"})
    @DisplayName("좌석을 읽은 뒤 바꾸기 전에 다른 구매자가 선점했다가 취소하면 선점에 성공한다. 낙관적 락만 좌석을 다시 읽는다")
    void holdsSeatThatAnotherBuyerHeldAndCancelled(String seatLockName, boolean readsAgain) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        betweenReadAndWrite(() -> orderService.cancel(OTHER_BUYER, hold(OTHER_BUYER, seatId)));
        AtomicBoolean readAgain = new AtomicBoolean();
        seatLock.aroundNextRead(read -> {
            readAgain.set(true);
            return read.get();
        });

        String token = hold(LATE_BUYER, seatId);

        assertThat(readAgain.get()).isEqualTo(readsAgain);
        assertThat(seatStatusOwnedBy(token, seatId)).isEqualTo("HELD");
        assertThat(seatRow(seatId)).containsEntry("version", 3L)
                .containsEntry("updated_at", LocalDateTime.ofInstant(NOW, ZoneOffset.UTC));
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD'")).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(2);
    }

    @EachSeatLock
    @DisplayName("두 좌석 가운데 뒤의 좌석만 다른 구매자가 먼저 선점하면 그 좌석만 알리며 거절하고 앞 좌석은 그대로 둔다")
    void firstSeatIsRolledBackWhenSecondSeatIsTaken(String seatLockName) {
        use(seatLockName);
        Long first = saveSeat("A1");
        Long second = saveSeat("A2");
        Map<String, Object> firstBefore = seatRow(first);
        betweenReadAndWrite(() -> hold(OTHER_BUYER, second));

        assertRejected(() -> hold(LATE_BUYER, second, first), SeatHoldRejection.SEAT_NOT_AVAILABLE, second);

        assertThat(seatRow(first)).isEqualTo(firstBefore);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(1);
    }

    @EachSeatLock
    @DisplayName("다시 처리한 선점도 다른 구매자와 겹치면 잠금 대기 초과와 같은 예외로 끝나고 선점 요청 기록도 남기지 않는다")
    void holdThatOverlapsTwiceFailsWithoutTrace(String seatLockName) {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        AtomicReference<String> firstWinner = new AtomicReference<>();
        AtomicReference<String> secondWinner = new AtomicReference<>();
        betweenReadAndWrite(() -> firstWinner.set(hold(OTHER_BUYER, seatId)));
        seatLock.aroundNextRead(read -> {
            inAnotherThread(() -> orderService.cancel(OTHER_BUYER, firstWinner.get()));
            List<Seat> seats = read.get();
            inAnotherThread(() -> secondWinner.set(hold(THIRD_BUYER, seatId)));
            return seats;
        });

        assertThatThrownBy(() -> hold(LATE_BUYER, seatId)).isInstanceOf(PessimisticLockingFailureException.class);

        assertThat(count("SELECT COUNT(*) FROM orders WHERE buyer_id = " + LATE_BUYER)).isZero();
        assertThat(count("SELECT COUNT(*) FROM hold_request WHERE buyer_id = " + LATE_BUYER)).isZero();
        assertThat(seatStatusOwnedBy(secondWinner.get(), seatId)).isEqualTo("HELD");
    }

    @EachSeatLock
    @DisplayName("다시 처리하는 사이 같은 식별자로 다시 보낸 요청이 먼저 끝나면 두 요청은 같은 거절을 받고 선점 요청 기록은 하나만 남는다")
    void restartedHoldReplaysResultOfSameKeyRequest(String seatLockName) throws Exception {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        UUID key = UUID.randomUUID();
        AtomicReference<CompletableFuture<Void>> resent = new AtomicReference<>();
        seatLock.aroundNextRead(read -> {
            List<Seat> seats = read.get();
            inAnotherThread(() -> hold(OTHER_BUYER, seatId));
            resent.set(CompletableFuture.runAsync(() -> {
                seatLock.aroundNextRead(resentRead -> {
                    awaitWaiting("insert into hold_request %", 1);
                    return resentRead.get();
                });
                assertRejected(() -> hold(LATE_BUYER, key, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);
            }));
            awaitWaiting("insert into hold_request %", 1);
            return seats;
        });

        assertRejected(() -> hold(LATE_BUYER, key, seatId), SeatHoldRejection.SEAT_NOT_AVAILABLE, seatId);

        resent.get().get(30, TimeUnit.SECONDS);
        assertThat(count("SELECT COUNT(*) FROM hold_request WHERE buyer_id = " + LATE_BUYER)).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1);
    }

    @EachSeatLock
    @DisplayName("회차에 처음 온 구매자의 요청 셋이 겹치고 먼저 온 요청이 되돌려지면, 기다리던 요청은 선점하거나 교착으로 끝나고 끝난 요청은 아무것도 남기지 않는다")
    void requestsWaitingForRestartedHoldSucceedOrLeaveNoTrace(String seatLockName) {
        use(seatLockName);
        Long contended = saveSeat("A1");
        List<Long> others = List.of(saveSeat("A2"), saveSeat("A3"));
        List<CompletableFuture<Boolean>> waiting = new ArrayList<>();
        seatLock.aroundNextRead(read -> {
            List<Seat> seats = read.get();
            inAnotherThread(() -> hold(OTHER_BUYER, contended));
            others.forEach(seatId -> waiting.add(CompletableFuture.supplyAsync(() -> holdsUnlessDeadlock(seatId))));
            awaitWaiting("INSERT INTO showtime_buyer %", others.size());
            return seats;
        });

        assertRejected(() -> hold(LATE_BUYER, contended), SeatHoldRejection.SEAT_NOT_AVAILABLE, contended);

        int held = (int) waiting.stream().filter(CompletableFuture::join).count();
        assertThat(held).isPositive();
        assertThat(count("SELECT COUNT(*) FROM orders WHERE buyer_id = " + LATE_BUYER)).isEqualTo(held);
        assertThat(count("""
                SELECT COUNT(*) FROM seat s
                JOIN orders o ON o.id = s.current_order_id
                JOIN order_seat os ON os.order_id = o.id AND os.seat_id = s.id
                WHERE s.status = 'HELD' AND o.buyer_id = %d
                """.formatted(LATE_BUYER))).isEqualTo(held);
        assertThat(count("SELECT COUNT(*) FROM hold_request WHERE buyer_id = " + LATE_BUYER)).isEqualTo(held + 1);
    }

    private boolean holdsUnlessDeadlock(Long seatId) {
        try {
            hold(LATE_BUYER, seatId);
            return true;
        } catch (PessimisticLockingFailureException e) {
            assertThat(e).rootCause().hasMessageContaining("Deadlock found");
            return false;
        }
    }

    @EachSeatLock
    @DisplayName("좌석을 바꾸려고 기다리는 사이 판매가 끝나면 SALES_CLOSED로 거절하고 좌석과 주문은 그대로다")
    void holdThatWaitedForSeatPastSalesCloseIsRejected(String seatLockName) throws Exception {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        clock.setInstant(JUST_BEFORE_CLOSE);
        Map<String, List<Map<String, Object>>> before = bookingRows();

        assertSalesClosesWhileWaiting("SELECT id FROM seat WHERE id = ? FOR UPDATE", seatId, "update seat %", seatId);

        assertThat(bookingRows()).isEqualTo(before);
    }

    @EachSeatLock
    @DisplayName("기한이 지난 이전 주문의 잠금을 기다리는 사이 판매가 끝나면 SALES_CLOSED로 거절하고 이전 주문과 좌석은 그대로다")
    void holdThatWaitedForPreviousOrderPastSalesCloseIsRejected(String seatLockName) throws Exception {
        use(seatLockName);
        Long seatId = saveSeat("A1");
        clock.setInstant(JUST_BEFORE_CLOSE.minus(Duration.ofMinutes(10)));
        hold(OTHER_BUYER, seatId);
        Long previousOrderId = jdbcTemplate.queryForObject("SELECT id FROM orders", Long.class);
        clock.setInstant(JUST_BEFORE_CLOSE);
        Map<String, List<Map<String, Object>>> before = bookingRows();

        assertSalesClosesWhileWaiting("SELECT id FROM orders WHERE id = ? FOR UPDATE", previousOrderId,
                "%from orders %for update%", seatId);

        assertThat(bookingRows()).isEqualTo(before);
    }

    private void assertSalesClosesWhileWaiting(String lockRow, Long rowId, String waitingQuery, Long seatId)
            throws Exception {
        try (Connection blocker = dataSource.getConnection();
                PreparedStatement statement = blocker.prepareStatement(lockRow)) {
            blocker.setAutoCommit(false);
            statement.setLong(1, rowId);
            statement.executeQuery();
            CompletableFuture<Void> lateHold = CompletableFuture.runAsync(() ->
                    assertRejected(() -> hold(LATE_BUYER, seatId), SeatHoldRejection.SALES_CLOSED));
            try {
                awaitWaiting(waitingQuery, 1);
                clock.setInstant(SALES_CLOSE_AT);
            } finally {
                blocker.rollback();
            }
            lateHold.get(30, TimeUnit.SECONDS);
        }
        assertThat(recordedRejectionOf(LATE_BUYER)).isEqualTo("SALES_CLOSED");
    }

    private void use(String seatLockName) {
        seatLock.use(seatLocks.stream().filter(candidate -> candidate.name().equals(seatLockName)).findFirst()
                .orElseThrow());
    }

    private void betweenReadAndWrite(Runnable otherRequest) {
        seatLock.aroundNextRead(read -> {
            List<Seat> seats = read.get();
            inAnotherThread(otherRequest);
            return seats;
        });
    }

    private void inAnotherThread(Runnable request) {
        CompletableFuture.runAsync(request).orTimeout(30, TimeUnit.SECONDS).join();
    }

    private void awaitWaiting(String waitingQuery, int requests) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (jdbcTemplate.queryForObject("SELECT COUNT(*) FROM information_schema.processlist"
                + " WHERE id <> CONNECTION_ID() AND info LIKE ?", Integer.class, waitingQuery) < requests) {
            assertThat(System.nanoTime()).isLessThan(deadline);
            try {
                Thread.sleep(20);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(e);
            }
        }
    }

    private String hold(Long buyerId, Long... seatIds) {
        return hold(buyerId, UUID.randomUUID(), seatIds);
    }

    private String hold(Long buyerId, UUID key, Long... seatIds) {
        return holdService.hold(buyerId, key,
                new CreateOrderRequest(showtime.getId(), List.of(seatIds), null, "밤산책")).token();
    }

    private void assertRejected(Runnable hold, SeatHoldRejection rejection, Long... seatIds) {
        assertThatThrownBy(hold::run).isInstanceOfSatisfying(SeatHoldRejectedException.class, e -> {
            assertThat(e.getRejection()).isEqualTo(rejection);
            assertThat(e.getSeatIds()).containsExactly(seatIds);
        });
    }

    private void assertSoldOnlyTo(String token, Long seatId) {
        assertThat(seatStatusOwnedBy(token, seatId)).isEqualTo("SOLD");
        assertThat(orderStatus(token)).isEqualTo("CONFIRMED");
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'CONFIRMED'")).isEqualTo(1);
    }

    private Long saveSeat(String label) {
        return seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, label)).getId();
    }

    private String seatStatusOwnedBy(String token, Long seatId) {
        return jdbcTemplate.queryForObject("""
                SELECT s.status FROM seat s
                JOIN orders o ON o.id = s.current_order_id
                JOIN order_seat os ON os.order_id = o.id AND os.seat_id = s.id
                WHERE o.token = ? AND s.id = ?
                """, String.class, token, seatId);
    }

    private String orderStatus(String token) {
        return jdbcTemplate.queryForObject("SELECT status FROM orders WHERE token = ?", String.class, token);
    }

    private String recordedRejectionOf(Long buyerId) {
        return jdbcTemplate.queryForObject("SELECT rejection_code FROM hold_request WHERE buyer_id = ?", String.class,
                buyerId);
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

    @Retention(RetentionPolicy.RUNTIME)
    @ParameterizedTest
    @ValueSource(strings = {ConditionalUpdateSeatLock.NAME, OptimisticSeatLock.NAME})
    @interface EachSeatLock {
    }

    // 좌석을 읽는 앞뒤에 다른 요청을 끼워 넣어 겹치는 순서를 고정한다
    static class InterleavedSeatLock implements CheckOnWriteSeatLock {

        static final String NAME = "interleaved-by-test";

        private volatile CheckOnWriteSeatLock seatLock;
        private volatile ThreadLocal<Queue<Function<Supplier<List<Seat>>, List<Seat>>>> nextReads;

        void use(CheckOnWriteSeatLock chosen) {
            seatLock = chosen;
            nextReads = ThreadLocal.withInitial(ArrayDeque::new);
        }

        void aroundNextRead(Function<Supplier<List<Seat>>, List<Seat>> around) {
            nextReads.get().add(around);
        }

        @Override
        public String name() {
            return NAME;
        }

        @Override
        public boolean measurementOnly() {
            return false;
        }

        @Override
        public List<Seat> lock(Collection<Long> seatIds) {
            Supplier<List<Seat>> read = () -> seatLock.lock(seatIds);
            Function<Supplier<List<Seat>>, List<Seat>> around = nextReads.get().poll();
            return around == null ? read.get() : around.apply(read);
        }

        @Override
        public boolean hold(Seat seat, Order order, Instant now) {
            return seatLock.hold(seat, order, now);
        }
    }
}
