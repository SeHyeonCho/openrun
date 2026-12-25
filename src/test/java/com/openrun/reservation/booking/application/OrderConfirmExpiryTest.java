package com.openrun.reservation.booking.application;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.MutableClock;
import com.openrun.reservation.MutableClockConfiguration;
import com.openrun.reservation.TestcontainersConfiguration;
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
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import java.util.stream.LongStream;
import java.util.stream.Stream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

// 먼저 온 확정은 나머지 확정이 모두 입장번호 차례를 기다릴 때까지(최대 10초) 잠금을 기다린다.
// 그사이 잠금 대기 상한(2초)에 걸려 실패하지 않게 이 테스트에서만 상한을 늘린다
@SpringBootTest(properties = "spring.datasource.hikari.connection-init-sql=SET SESSION innodb_lock_wait_timeout = 30")
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class, MutableClockConfiguration.class})
class OrderConfirmExpiryTest {

    private static final Instant OPENED_AT = Instant.parse("2026-11-04T10:00:00Z");
    private static final Instant HELD_UNTIL = OPENED_AT.plus(Duration.ofMinutes(10));
    private static final Instant JUST_BEFORE_HELD_UNTIL = HELD_UNTIL.minus(1, ChronoUnit.MICROS);
    private static final List<String> BOOKING_TABLES = List.of("orders", "order_seat", "seat", "hold_request",
            "showtime_buyer", "showtime_entry_sequence", "order_entry_number");
    private static final int ORDERS_PER_DEADLINE = 3;
    private static final int QUANTITY = 2;

    @Autowired
    private OrderService orderService;

    @Autowired
    private HoldService holdService;

    @Autowired
    private MutableClock clock;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private TransactionTemplate transactionTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("선점 기한 직전에는 확정할 수 있고 확정한 좌석은 판매 완료로 저장된다")
    void confirmsJustBeforeHeldUntil() {
        Showtime showtime = createShowtime();
        Long seatId = saveSeat(showtime, "A1");
        String token = holdAtOpening(showtime, seatId);

        clock.setInstant(JUST_BEFORE_HELD_UNTIL);
        OrderResponse confirmed = orderService.confirm(1L, token);

        assertThat(confirmed.status().name()).isEqualTo("CONFIRMED");
        assertThat(orderStatus(token)).isEqualTo("CONFIRMED");
        assertThat(jdbcTemplate.queryForMap("SELECT status, current_order_id, held_until FROM seat WHERE id = ?", seatId))
                .containsEntry("status", "SOLD")
                .containsEntry("current_order_id", orderIdOf(token))
                .containsEntry("held_until", null);
    }

    @Test
    @DisplayName("선점 기한 시각부터는 확정을 ORDER_EXPIRED로 거부하고 주문과 좌석은 선점 상태로 남는다")
    void rejectsConfirmFromHeldUntil() {
        Showtime showtime = createShowtime();
        Long seatId = saveSeat(showtime, "A1");
        String token = holdAtOpening(showtime, seatId);

        clock.setInstant(HELD_UNTIL);

        assertThatThrownBy(() -> orderService.confirm(1L, token))
                .isInstanceOfSatisfying(OrderRejectedException.class,
                        e -> assertThat(e.getRejection()).isEqualTo(OrderRejection.ORDER_EXPIRED));
        assertThat(orderStatus(token)).isEqualTo("HELD");
        assertThat(seatStatus(seatId)).isEqualTo("HELD");
    }

    @Test
    @DisplayName("확정한 좌석은 선점 기한이 지나도 다른 구매자가 선점할 수 없다")
    void confirmedSeatCannotBeHeldAfterHeldUntil() {
        Showtime showtime = createShowtime();
        Long seatId = saveSeat(showtime, "A1");
        String token = holdAtOpening(showtime, seatId);
        clock.setInstant(JUST_BEFORE_HELD_UNTIL);
        orderService.confirm(1L, token);

        clock.setInstant(HELD_UNTIL.plus(Duration.ofDays(1)));

        assertThatThrownBy(() -> holdService.hold(2L, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), List.of(seatId), null, "밤산책")))
                .isInstanceOfSatisfying(SeatHoldRejectedException.class,
                        e -> assertThat(e.getRejection()).isEqualTo(SeatHoldRejection.SEAT_NOT_AVAILABLE));
        assertThat(orderStatus(token)).isEqualTo("CONFIRMED");
        assertThat(seatStatus(seatId)).isEqualTo("SOLD");
    }

    @Test
    @DisplayName("확정한 주문은 선점 기한이 지난 뒤 다시 확정해도 같은 결과를 반환한다")
    void confirmingAgainAfterHeldUntilReturnsSameResult() {
        Showtime showtime = createShowtime();
        Long seatId = saveSeat(showtime, "A1");
        String token = holdAtOpening(showtime, seatId);
        clock.setInstant(JUST_BEFORE_HELD_UNTIL);
        OrderResponse first = orderService.confirm(1L, token);

        clock.setInstant(HELD_UNTIL.plus(Duration.ofDays(1)));
        OrderResponse second = orderService.confirm(1L, token);

        assertThat(second).usingRecursiveComparison().ignoringFields("serverTime").isEqualTo(first);
        assertThat(seatStatus(seatId)).isEqualTo("SOLD");
    }

    @Test
    @DisplayName("지정석 확정은 잠금을 모두 잡은 뒤 읽은 시각으로 한 번만 판단해, 그 직후 선점 기한이 되어도 확정한다")
    void confirmsReservedOrderByTimeReadOnceAfterLocks() {
        Showtime showtime = createShowtime();
        Long seatId = saveSeat(showtime, "A1");
        String token = holdAtOpening(showtime, seatId);

        clock.setInstant(JUST_BEFORE_HELD_UNTIL);
        clock.setInstantAfterNextRead(HELD_UNTIL);
        OrderResponse confirmed = orderService.confirm(1L, token);

        assertThat(confirmed.status().name()).isEqualTo("CONFIRMED");
        assertThat(orderStatus(token)).isEqualTo("CONFIRMED");
        assertThat(seatStatus(seatId)).isEqualTo("SOLD");
    }

    @Test
    @DisplayName("자유석 확정이 입장번호 차례를 기다리는 사이 선점 기한이 되면 ORDER_EXPIRED로 거부하고 주문, 좌석, 회차 순번을 바꾸지 않는다")
    void rejectsGeneralConfirmThatWaitedForEntryNumberUntilHeldUntil() throws Exception {
        Showtime showtime = createShowtime(SeatType.GENERAL);
        String token = holdGeneralBehindConfirmedOrder(showtime);
        Map<String, List<Map<String, Object>>> before = bookingRows();

        Future<OrderResponse> confirm = confirmWhileEntrySequenceLocked(token, HELD_UNTIL);

        assertThatThrownBy(() -> confirm.get(10, TimeUnit.SECONDS))
                .cause()
                .isInstanceOfSatisfying(OrderRejectedException.class,
                        e -> assertThat(e.getRejection()).isEqualTo(OrderRejection.ORDER_EXPIRED));
        assertThat(orderStatus(token)).isEqualTo("HELD");
        assertThat(lastEntryNumber(showtime)).isEqualTo(1);
        assertThat(bookingRows()).isEqualTo(before);
    }

    @Test
    @DisplayName("자유석 확정이 선점 기한 직전에 입장번호 차례를 얻으면 확정하고 다음 번호를 받는다")
    void confirmsGeneralOrderThatGotEntryNumberJustBeforeHeldUntil() throws Exception {
        Showtime showtime = createShowtime(SeatType.GENERAL);
        String token = holdGeneralBehindConfirmedOrder(showtime);

        OrderResponse confirmed = confirmWhileEntrySequenceLocked(token, JUST_BEFORE_HELD_UNTIL)
                .get(10, TimeUnit.SECONDS);

        assertThat(confirmed.status().name()).isEqualTo("CONFIRMED");
        assertThat(confirmed.entryNumbers()).containsExactly(2);
        assertThat(orderStatus(token)).isEqualTo("CONFIRMED");
        assertThat(jdbcTemplate.queryForList("SELECT status FROM seat WHERE current_order_id = ?", String.class,
                orderIdOf(token))).containsExactly("SOLD");
        assertThat(entryNumbersOf(token)).containsExactly(2);
        assertThat(lastEntryNumber(showtime)).isEqualTo(2);
    }

    @Test
    @DisplayName("이미 선점 기한이 된 자유석 확정은 입장번호 차례를 기다리지 않고 ORDER_EXPIRED로 거부한다")
    void rejectsExpiredGeneralConfirmWithoutWaitingForEntryNumber() throws Exception {
        Showtime showtime = createShowtime(SeatType.GENERAL);
        String token = holdGeneralBehindConfirmedOrder(showtime);
        clock.setInstant(HELD_UNTIL);

        ExecutorService executor = Executors.newSingleThreadExecutor();
        try {
            transactionTemplate.executeWithoutResult(status -> {
                lockEntrySequence();
                Future<OrderResponse> confirm = executor.submit(() -> orderService.confirm(1L, token));
                assertThatThrownBy(() -> confirm.get(10, TimeUnit.SECONDS))
                        .cause()
                        .isInstanceOfSatisfying(OrderRejectedException.class,
                                e -> assertThat(e.getRejection()).isEqualTo(OrderRejection.ORDER_EXPIRED));
            });
        } finally {
            executor.shutdown();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }
    }

    @Test
    @DisplayName("자유석 확정 여러 건이 입장번호 차례를 함께 기다리는 사이 일부의 선점 기한이 되면, 기한이 남은 주문만 확정되고 입장번호가 겹치거나 비지 않는다")
    void confirmsOnlyUnexpiredOrdersAmongConfirmsWaitingTogether() throws Exception {
        int heldSeats = ORDERS_PER_DEADLINE * QUANTITY;
        int soldSeats = 1 + ORDERS_PER_DEADLINE * QUANTITY;
        Showtime showtime = createShowtime(SeatType.GENERAL);
        for (int i = 1; i <= soldSeats + heldSeats; i++) {
            seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, String.valueOf(i)));
        }
        clock.setInstant(OPENED_AT);
        HeldOrder confirmedFirst = holdGeneral(showtime, 100L, 1);
        orderService.confirm(confirmedFirst.buyerId(), confirmedFirst.token());
        List<HeldOrder> expiring = LongStream.rangeClosed(1, ORDERS_PER_DEADLINE)
                .mapToObj(buyer -> holdGeneral(showtime, buyer, QUANTITY)).toList();
        clock.setInstant(OPENED_AT.plus(Duration.ofMinutes(1)));
        List<HeldOrder> remaining = LongStream.rangeClosed(11, 10 + ORDERS_PER_DEADLINE)
                .mapToObj(buyer -> holdGeneral(showtime, buyer, QUANTITY)).toList();

        List<Future<OrderResponse>> confirms = confirmWhileEntrySequenceLocked(
                Stream.concat(expiring.stream(), remaining.stream()).toList(), HELD_UNTIL);

        assertThat(confirms).filteredOn(confirm -> confirm.state() == Future.State.SUCCESS)
                .hasSize(ORDERS_PER_DEADLINE);
        assertThat(confirms.subList(0, ORDERS_PER_DEADLINE)).allSatisfy(confirm -> assertThat(confirm.exceptionNow())
                .isInstanceOfSatisfying(OrderRejectedException.class,
                        e -> assertThat(e.getRejection()).isEqualTo(OrderRejection.ORDER_EXPIRED)));
        assertThat(expiring).allSatisfy(order -> assertThat(orderStatus(order.token())).isEqualTo("HELD"));
        assertThat(remaining).allSatisfy(order -> {
            assertThat(orderStatus(order.token())).isEqualTo("CONFIRMED");
            List<Integer> numbers = entryNumbersOf(order.token());
            assertThat(numbers).hasSize(QUANTITY);
            assertThat(numbers.getLast() - numbers.getFirst()).isEqualTo(QUANTITY - 1);
        });
        assertThat(jdbcTemplate.queryForList("SELECT entry_number FROM order_entry_number ORDER BY entry_number",
                Integer.class)).isEqualTo(IntStream.rangeClosed(1, soldSeats).boxed().toList());
        assertThat(lastEntryNumber(showtime)).isEqualTo(soldSeats);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(1 + 2 * ORDERS_PER_DEADLINE);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(soldSeats + heldSeats);
        assertThat(seatsOwnedByTheirOrder("SOLD", "CONFIRMED")).isEqualTo(soldSeats);
        assertThat(seatsOwnedByTheirOrder("HELD", "HELD")).isEqualTo(heldSeats);
    }

    private HeldOrder holdGeneral(Showtime showtime, long buyerId, int quantity) {
        return new HeldOrder(buyerId, holdService.hold(buyerId, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), null, quantity, "밤산책")).token());
    }

    private String holdGeneralBehindConfirmedOrder(Showtime showtime) {
        seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, "1"));
        seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, "2"));
        clock.setInstant(OPENED_AT);
        CreateOrderRequest request = new CreateOrderRequest(showtime.getId(), null, 1, "밤산책");
        orderService.confirm(2L, holdService.hold(2L, UUID.randomUUID(), request).token());
        return holdService.hold(1L, UUID.randomUUID(), request).token();
    }

    private Future<OrderResponse> confirmWhileEntrySequenceLocked(String token, Instant releasedAt) throws Exception {
        return confirmWhileEntrySequenceLocked(List.of(new HeldOrder(1L, token)), releasedAt).getFirst();
    }

    private List<Future<OrderResponse>> confirmWhileEntrySequenceLocked(List<HeldOrder> orders, Instant releasedAt)
            throws Exception {
        clock.setInstant(JUST_BEFORE_HELD_UNTIL.minusSeconds(1));
        CountDownLatch locked = new CountDownLatch(1);
        CountDownLatch ready = new CountDownLatch(orders.size());
        CountDownLatch start = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        ExecutorService executor = Executors.newFixedThreadPool(orders.size() + 1);
        try {
            Future<?> blocker = executor.submit(() -> transactionTemplate.executeWithoutResult(status -> {
                lockEntrySequence();
                locked.countDown();
                awaitQuietly(release);
            }));
            assertThat(locked.await(10, TimeUnit.SECONDS)).isTrue();
            List<Future<OrderResponse>> confirms = orders.stream()
                    .map(order -> executor.submit(() -> {
                        ready.countDown();
                        awaitQuietly(start);
                        return orderService.confirm(order.buyerId(), order.token());
                    }))
                    .toList();
            assertThat(ready.await(10, TimeUnit.SECONDS)).isTrue();
            start.countDown();
            waitUntilWaitingForEntrySequence(orders.size());

            clock.setInstant(releasedAt);
            release.countDown();
            blocker.get(10, TimeUnit.SECONDS);
            return confirms;
        } finally {
            start.countDown();
            release.countDown();
            executor.shutdown();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }
    }

    private void lockEntrySequence() {
        jdbcTemplate.queryForList("SELECT last_number FROM showtime_entry_sequence FOR UPDATE");
    }

    private void waitUntilWaitingForEntrySequence(int confirms) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (jdbcTemplate.queryForObject("""
                SELECT COUNT(*) FROM information_schema.processlist
                WHERE id <> CONNECTION_ID() AND info LIKE 'INSERT INTO showtime_entry_sequence%'
                """, Integer.class) < confirms) {
            assertThat(System.nanoTime()).isLessThan(deadline);
            Thread.sleep(20);
        }
    }

    private void awaitQuietly(CountDownLatch latch) {
        try {
            assertThat(latch.await(30, TimeUnit.SECONDS)).isTrue();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(e);
        }
    }

    private Showtime createShowtime() {
        return createShowtime(SeatType.RESERVED);
    }

    private Showtime createShowtime(SeatType seatType) {
        Performance performance = performanceRepository.save(Performance.create("확정 만료 테스트 공연", "테스트 공연장"));
        Instant startsAt = OPENED_AT.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, seatType,
                startsAt, startsAt.plus(Duration.ofHours(2)),
                OPENED_AT.minus(Duration.ofHours(1)), 10, 4));
    }

    private Long saveSeat(Showtime showtime, String label) {
        return seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, label)).getId();
    }

    private String holdAtOpening(Showtime showtime, Long seatId) {
        clock.setInstant(OPENED_AT);
        return holdService.hold(1L, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), List.of(seatId), null, "밤산책")).token();
    }

    private String orderStatus(String token) {
        return jdbcTemplate.queryForObject("SELECT status FROM orders WHERE token = ?", String.class, token);
    }

    private Long orderIdOf(String token) {
        return jdbcTemplate.queryForObject("SELECT id FROM orders WHERE token = ?", Long.class, token);
    }

    private List<Integer> entryNumbersOf(String token) {
        return jdbcTemplate.queryForList("""
                SELECT e.entry_number FROM order_entry_number e
                JOIN orders o ON o.id = e.order_id
                WHERE o.token = ? ORDER BY e.entry_number
                """, Integer.class, token);
    }

    private int lastEntryNumber(Showtime showtime) {
        return jdbcTemplate.queryForObject("SELECT last_number FROM showtime_entry_sequence WHERE showtime_id = ?",
                Integer.class, showtime.getId());
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }

    private int seatsOwnedByTheirOrder(String seatStatus, String orderStatus) {
        return jdbcTemplate.queryForObject("""
                SELECT COUNT(*) FROM seat s
                JOIN order_seat os ON os.seat_id = s.id
                JOIN orders o ON o.id = os.order_id
                WHERE s.status = ? AND s.current_order_id = o.id AND o.status = ?
                """, Integer.class, seatStatus, orderStatus);
    }

    private Map<String, List<Map<String, Object>>> bookingRows() {
        return BOOKING_TABLES.stream().collect(Collectors.toMap(table -> table,
                table -> jdbcTemplate.queryForList("SELECT * FROM " + table + " ORDER BY 1, 2")));
    }

    private String seatStatus(Long seatId) {
        return jdbcTemplate.queryForObject("SELECT status FROM seat WHERE id = ?", String.class, seatId);
    }

    private record HeldOrder(Long buyerId, String token) {
    }
}
