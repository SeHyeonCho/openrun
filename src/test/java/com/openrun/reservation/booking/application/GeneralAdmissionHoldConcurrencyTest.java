package com.openrun.reservation.booking.application;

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
import java.sql.Connection;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.function.IntUnaryOperator;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;

// 먼저 온 선점은 다음 선점이 이전 주문 앞에 올 때까지(최대 10초) 잠금을 기다린다.
// 그사이 잠금 대기 상한(2초)에 걸려 실패하지 않게 이 테스트에서만 상한을 늘린다
@SpringBootTest(properties = "spring.datasource.hikari.connection-init-sql=SET SESSION innodb_lock_wait_timeout = 30")
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
class GeneralAdmissionHoldConcurrencyTest {

    private static final int SEATS_FOR_SALE = 10;
    private static final int SEATS_NOT_FOR_SALE = 2;
    private static final int BUYERS = 30;

    @Autowired
    private OrderService orderService;

    @Autowired
    private HoldService holdService;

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

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("남은 수보다 많은 수량을 여러 구매자가 동시에 선점해도 판매하는 좌석 수를 넘지 않고, 일부만 잡힌 주문이 없다")
    void concurrentQuantityHoldsNeverOversell() throws Exception {
        Showtime showtime = createGeneralShowtime();
        for (int i = 1; i <= SEATS_FOR_SALE; i++) {
            seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, String.valueOf(i)));
        }
        for (int i = 1; i <= SEATS_NOT_FOR_SALE; i++) {
            seatRepository.save(Seat.notForSale(showtime, SeatType.GENERAL, "onsite-" + i));
        }

        List<Attempt> attempts = runConcurrently(showtime, BUYERS, i -> 1 + i % 3);

        List<Attempt> succeeded = attempts.stream().filter(Attempt::succeeded).toList();
        int heldBySuccesses = succeeded.stream().mapToInt(Attempt::quantity).sum();
        assertThat(heldBySuccesses).isPositive().isLessThanOrEqualTo(SEATS_FOR_SALE);
        assertThat(attempts).filteredOn(attempt -> !attempt.succeeded())
                .allMatch(attempt -> attempt.rejection() == SeatHoldRejection.SEAT_NOT_AVAILABLE);
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'NOT_FOR_SALE'")).isEqualTo(SEATS_NOT_FOR_SALE);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(succeeded.size());
        assertEachSuccessOwnsItsSeats(succeeded);
    }

    @Test
    @DisplayName("기한이 지난 두 주문의 자유석을 두 구매자가 엇갈리게 동시에 다시 선점해도 교착 없이 모두 성공한다")
    void crossedExpiredOrdersAreHeldAgainWithoutDeadlock() throws Exception {
        Showtime showtime = createGeneralShowtime();
        List<Long> seatIds = new ArrayList<>();
        for (int i = 1; i <= 4; i++) {
            seatIds.add(seatRepository.save(Seat.forSale(showtime, SeatType.GENERAL, String.valueOf(i))).getId());
        }
        jdbcTemplate.update("UPDATE seat SET status = 'NOT_FOR_SALE' WHERE id IN (?, ?)",
                seatIds.get(1), seatIds.get(2));
        holdTwoSeats(showtime, 1L);
        jdbcTemplate.update("UPDATE seat SET status = 'AVAILABLE' WHERE status = 'NOT_FOR_SALE'");
        holdTwoSeats(showtime, 2L);
        jdbcTemplate.update("UPDATE orders SET held_until = NOW(6) - INTERVAL 1 MINUTE");
        jdbcTemplate.update("UPDATE seat SET held_until = NOW(6) - INTERVAL 1 MINUTE");

        holdTwoSeatsEachMeetingAtOrderLock(showtime);

        assertThat(seatIdsInOrderOf(1L)).containsExactly(seatIds.get(0), seatIds.get(3));
        assertThat(seatIdsInOrderOf(2L)).containsExactly(seatIds.get(1), seatIds.get(2));
        assertThat(seatIdsInOrderOf(3L)).containsExactly(seatIds.get(0), seatIds.get(1));
        assertThat(seatIdsInOrderOf(4L)).containsExactly(seatIds.get(2), seatIds.get(3));
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'EXPIRED' AND buyer_id IN (1, 2)")).isEqualTo(2);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD' AND buyer_id IN (3, 4)")).isEqualTo(2);
        assertThat(count("""
                SELECT COUNT(*) FROM seat s
                JOIN orders o ON o.id = s.current_order_id
                JOIN order_seat os ON os.order_id = o.id AND os.seat_id = s.id
                WHERE s.status = 'HELD' AND o.status = 'HELD'
                  AND s.held_until = o.held_until AND s.held_until > NOW(6)
                """)).isEqualTo(4);
    }

    @Test
    @DisplayName("대부분 팔린 회차에서 남은 좌석 수만큼의 구매자가 동시에 한 석씩 선점하면 모두 성공한다")
    void everyBuyerGetsASeatWhenFewSeatsRemain() throws Exception {
        Showtime showtime = createGeneralShowtime();
        insertSeats(showtime, 490, SEATS_FOR_SALE);

        List<Attempt> attempts = runConcurrently(showtime, SEATS_FOR_SALE, i -> 1);

        assertThat(attempts).filteredOn(attempt -> !attempt.succeeded()).isEmpty();
        assertEachSuccessOwnsItsSeats(attempts);
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'AVAILABLE'")).isZero();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'SOLD'")).isEqualTo(490);
    }

    private void assertEachSuccessOwnsItsSeats(List<Attempt> succeeded) {
        int held = succeeded.stream().mapToInt(Attempt::quantity).sum();
        assertThat(count("SELECT COUNT(*) FROM seat WHERE status = 'HELD'")).isEqualTo(held);
        assertThat(count("SELECT COUNT(*) FROM orders WHERE status = 'HELD'")).isEqualTo(succeeded.size());
        assertThat(seatCountsByBuyer()).isEqualTo(succeeded.stream()
                .collect(Collectors.toMap(Attempt::buyerId, attempt -> (long) attempt.quantity())));
        assertThat(count("""
                SELECT COUNT(*) FROM seat s JOIN orders o ON o.id = s.current_order_id
                WHERE s.status = 'HELD' AND s.held_until = o.held_until
                """)).isEqualTo(held);
        assertThat(count("""
                SELECT COUNT(*) FROM order_seat os JOIN seat s ON s.id = os.seat_id
                WHERE s.current_order_id IS NULL OR s.current_order_id <> os.order_id
                """)).isZero();
        assertThat(count("""
                SELECT COUNT(*) FROM seat s
                WHERE s.status = 'HELD'
                  AND NOT EXISTS (
                      SELECT 1 FROM order_seat os WHERE os.seat_id = s.id AND os.order_id = s.current_order_id)
                """)).isZero();
    }

    private void insertSeats(Showtime showtime, int sold, int available) {
        jdbcTemplate.update("""
                INSERT INTO orders (token, showtime_id, buyer_id, buyer_name, status, held_until,
                                    created_at, updated_at)
                VALUES (UUID(), ?, 1000, '구매자', 'CONFIRMED', NOW(6), NOW(6), NOW(6))
                """, showtime.getId());
        jdbcTemplate.update("""
                INSERT INTO seat (showtime_id, type, label, status, current_order_id, created_at, updated_at)
                WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?)
                SELECT o.showtime_id, 'GENERAL', n.i, IF(n.i <= ?, 'SOLD', 'AVAILABLE'), IF(n.i <= ?, o.id, NULL),
                       NOW(6), NOW(6)
                FROM n JOIN orders o ON o.showtime_id = ?
                """, sold + available, sold, sold, showtime.getId());
        jdbcTemplate.execute("ANALYZE TABLE seat");
    }

    private List<Attempt> runConcurrently(Showtime showtime, int buyers, IntUnaryOperator quantityOf) throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(buyers);
        List<Attempt> attempts = new ArrayList<>();
        try {
            CountDownLatch ready = new CountDownLatch(buyers);
            CountDownLatch start = new CountDownLatch(1);
            List<Future<Attempt>> futures = new ArrayList<>();
            for (int i = 0; i < buyers; i++) {
                long buyerId = i + 1;
                int quantity = quantityOf.applyAsInt(i);
                futures.add(executor.submit(() -> {
                    ready.countDown();
                    start.await();
                    try {
                        holdService.hold(buyerId, UUID.randomUUID(),
                                new CreateOrderRequest(showtime.getId(), null, quantity, "구매자" + buyerId));
                        return new Attempt(buyerId, quantity, true, null);
                    } catch (SeatHoldRejectedException e) {
                        return new Attempt(buyerId, quantity, false, e.getRejection());
                    }
                }));
            }
            ready.await();
            start.countDown();
            for (Future<Attempt> future : futures) {
                attempts.add(future.get(30, TimeUnit.SECONDS));
            }
        } finally {
            executor.shutdownNow();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }
        return attempts;
    }

    // 두 선점이 이전 주문을 늘 같은 순간에 잠그도록, 주문을 먼저 잠가 두고 모두 기다릴 때 놓는다
    private void holdTwoSeatsEachMeetingAtOrderLock(Showtime showtime) throws Exception {
        ExecutorService executor = Executors.newFixedThreadPool(2);
        try (Connection blocker = dataSource.getConnection(); Statement statement = blocker.createStatement()) {
            blocker.setAutoCommit(false);
            blocker.setTransactionIsolation(Connection.TRANSACTION_READ_COMMITTED);
            statement.executeQuery("SELECT id FROM orders FOR UPDATE");
            List<Future<?>> holds = new ArrayList<>();
            for (int i = 0; i < 2; i++) {
                long buyerId = i + 3L;
                holds.add(executor.submit(() -> holdTwoSeats(showtime, buyerId)));
                awaitWaitingForOrders(i + 1);
            }
            blocker.rollback();
            for (Future<?> hold : holds) {
                hold.get(30, TimeUnit.SECONDS);
            }
        } finally {
            executor.shutdownNow();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }
    }

    private void awaitWaitingForOrders(int holds) throws InterruptedException {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (count("""
                SELECT COUNT(*) FROM information_schema.processlist
                WHERE id <> CONNECTION_ID() AND (info LIKE 'update orders %' OR info LIKE '%from orders %for update%')
                """) < holds) {
            assertThat(System.nanoTime()).isLessThan(deadline);
            Thread.sleep(20);
        }
    }

    private void holdTwoSeats(Showtime showtime, long buyerId) {
        holdService.hold(buyerId, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), null, 2, "구매자" + buyerId));
    }

    private List<Long> seatIdsInOrderOf(long buyerId) {
        return jdbcTemplate.queryForList("""
                SELECT os.seat_id FROM order_seat os JOIN orders o ON o.id = os.order_id
                WHERE o.buyer_id = ? ORDER BY os.seat_id
                """, Long.class, buyerId);
    }

    private Map<Long, Long> seatCountsByBuyer() {
        return jdbcTemplate.query("""
                        SELECT o.buyer_id, COUNT(os.id) AS seats
                        FROM orders o JOIN order_seat os ON os.order_id = o.id
                        GROUP BY o.buyer_id
                        """,
                (rs, row) -> Map.entry(rs.getLong("buyer_id"), rs.getLong("seats")))
                .stream().collect(Collectors.toMap(Map.Entry::getKey, Map.Entry::getValue));
    }

    private Showtime createGeneralShowtime() {
        Performance performance = performanceRepository.save(Performance.create("자유석 동시성 테스트 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.GENERAL,
                startsAt, startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 10, 4));
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }

    private record Attempt(long buyerId, int quantity, boolean succeeded, SeatHoldRejection rejection) {
    }
}
