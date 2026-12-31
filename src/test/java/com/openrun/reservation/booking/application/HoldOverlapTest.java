package com.openrun.reservation.booking.application;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.ForUpdateSeatLock;
import com.openrun.reservation.booking.domain.NoSeatLock;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.ReservedSeatLock;
import com.openrun.reservation.booking.domain.ReservedSeatLockSelection;
import com.openrun.reservation.booking.domain.ReservedSeatLockStrategy;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.dao.PessimisticLockingFailureException;
import org.springframework.jdbc.core.JdbcTemplate;

@SpringBootTest(properties = ReservedSeatLockSelection.PROPERTY + "=" + HoldOverlapTest.ChosenSeatLock.NAME)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class, HoldOverlapTest.ChosenSeatLock.class})
class HoldOverlapTest {

    private static final int SEATS = 100;
    private static final int BUYERS = 1000;
    private static final int THREADS = 50;
    private static final int ROUNDS = Integer.getInteger("holdOverlapRounds", 1);

    @Autowired
    private ChosenSeatLock seatLock;

    @Autowired
    private NoSeatLock noSeatLock;

    @Autowired
    private ForUpdateSeatLock forUpdateSeatLock;

    @Autowired
    private HoldService holdService;

    @Autowired
    private OrderService orderService;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("좌석을 잠그지 않으면 두 구매자가 같은 좌석을 선점하고, 그 뒤에 확정하면 먼저 선점한 구매자는 확정하지 못한다")
    void twoBuyersHoldSameSeatWithoutLock() {
        Showtime showtime = createShowtime();
        Long seatId = createSeats(showtime, 1).getFirst();
        AtomicReference<String> firstToken = new AtomicReference<>();
        runBetweenReadAndWriteOfNextHold(() -> firstToken.set(hold(1L, showtime, seatId)));

        String secondToken = hold(2L, showtime, seatId);

        assertThat(countSeatsHeldByTwo()).isEqualTo(1);
        assertThatThrownBy(() -> orderService.confirm(1L, firstToken.get())).isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("이 주문이 선점한 좌석이 아니다");
        orderService.confirm(2L, secondToken);
        assertThat(countSoldSeats()).isEqualTo(1);
        assertThat(countSeatsSoldTwice()).isZero();
    }

    @Test
    @DisplayName("좌석을 잠그지 않고 읽은 뒤 쓰기 전에 다른 구매자가 선점하고 확정하면, 한 좌석이 두 번 확정된다")
    void sameSeatIsSoldTwiceWithoutLock() {
        Showtime showtime = createShowtime();
        Long seatId = createSeats(showtime, 1).getFirst();
        runBetweenReadAndWriteOfNextHold(() -> orderService.confirm(1L, hold(1L, showtime, seatId)));

        orderService.confirm(2L, hold(2L, showtime, seatId));

        assertThat(countSoldSeats()).isEqualTo(1);
        assertThat(countConfirmedOrders()).isEqualTo(2);
        assertThat(countSeatsSoldTwice()).isEqualTo(1);
    }

    @Test
    @DisplayName("같은 요청을 지금 방식으로 처리하면 한 좌석은 한 구매자만 선점하고 모두 확정한다")
    void onlyCurrentLockPreventsOverlap() throws Exception {
        Result none = run(noSeatLock);
        Result current = run(forUpdateSeatLock);

        print(none, current);

        int sold = SEATS * ROUNDS;
        assertThat(current).isEqualTo(new Result(sold, 0, 0, 0, 0));
        assertThat(countSoldSeats()).isEqualTo(sold);
        assertThat(count("SELECT COUNT(*) FROM orders")).isEqualTo(sold);
        assertThat(countConfirmedOrders()).isEqualTo(sold);
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isEqualTo(sold);
        assertThat(count("""
                SELECT COUNT(*) FROM seat s
                JOIN orders o ON o.id = s.current_order_id AND o.status = 'CONFIRMED'
                JOIN order_seat os ON os.order_id = o.id AND os.seat_id = s.id
                """)).isEqualTo(sold);
        assertThat(none.seatsSoldTwice()).isZero();
    }

    private void runBetweenReadAndWriteOfNextHold(Runnable otherBuyer) {
        seatLock.use(seatIds -> {
            List<Seat> readBeforeOtherBuyer = noSeatLock.lock(seatIds);
            seatLock.use(noSeatLock);
            CompletableFuture.runAsync(otherBuyer).orTimeout(30, TimeUnit.SECONDS).join();
            return readBeforeOtherBuyer;
        });
    }

    private Result run(ReservedSeatLock lock) throws Exception {
        databaseCleaner.clean();
        seatLock.use(lock);
        Map<Long, String> held = new ConcurrentHashMap<>();
        AtomicInteger deadlocks = new AtomicInteger();
        for (int round = 0; round < ROUNDS; round++) {
            holdConcurrently(round, held, deadlocks);
        }
        int seatsHeldByTwo = countSeatsHeldByTwo();
        int unconfirmed = 0;
        for (Map.Entry<Long, String> order : held.entrySet()) {
            try {
                orderService.confirm(order.getKey(), order.getValue());
            } catch (IllegalStateException e) {
                unconfirmed++;
            }
        }
        return new Result(held.size(), seatsHeldByTwo, unconfirmed, countSeatsSoldTwice(), deadlocks.get());
    }

    private void holdConcurrently(int round, Map<Long, String> held, AtomicInteger deadlocks) throws Exception {
        Showtime showtime = createShowtime();
        List<Long> seatIds = createSeats(showtime, SEATS);
        Random seatChoice = new Random(round);
        ExecutorService executor = Executors.newFixedThreadPool(THREADS);
        try {
            CountDownLatch start = new CountDownLatch(1);
            List<Future<?>> requests = new ArrayList<>();
            for (int i = 0; i < BUYERS; i++) {
                long buyerId = (long) round * BUYERS + i;
                Long seatId = seatIds.get(seatChoice.nextInt(SEATS));
                requests.add(executor.submit(() -> {
                    start.await();
                    try {
                        held.put(buyerId, hold(buyerId, showtime, seatId));
                    } catch (SeatHoldRejectedException e) {
                        assertThat(e.getRejection()).isEqualTo(SeatHoldRejection.SEAT_NOT_AVAILABLE);
                    } catch (PessimisticLockingFailureException e) {
                        assertThat(e).rootCause().hasMessageContaining("Deadlock found");
                        deadlocks.incrementAndGet();
                    }
                    return null;
                }));
            }
            start.countDown();
            for (Future<?> request : requests) {
                request.get(60, TimeUnit.SECONDS);
            }
        } finally {
            executor.shutdownNow();
            assertThat(executor.awaitTermination(30, TimeUnit.SECONDS)).isTrue();
        }
    }

    private String hold(Long buyerId, Showtime showtime, Long seatId) {
        return holdService.hold(buyerId, UUID.randomUUID(),
                new CreateOrderRequest(showtime.getId(), List.of(seatId), null, "밤산책")).token();
    }

    private int countSeatsHeldByTwo() {
        return count("""
                SELECT COUNT(*) FROM (SELECT seat_id FROM order_seat GROUP BY seat_id HAVING COUNT(*) > 1) overlapped
                """);
    }

    private int countSoldSeats() {
        return count("SELECT COUNT(*) FROM seat WHERE status = 'SOLD'");
    }

    private int countConfirmedOrders() {
        return count("SELECT COUNT(*) FROM orders WHERE status = 'CONFIRMED'");
    }

    private int countSeatsSoldTwice() {
        return count("""
                SELECT COUNT(*) FROM (
                    SELECT os.seat_id FROM order_seat os JOIN orders o ON o.id = os.order_id
                    WHERE o.status = 'CONFIRMED' GROUP BY os.seat_id HAVING COUNT(*) > 1) sold_twice
                """);
    }

    private int count(String sql) {
        return jdbcTemplate.queryForObject(sql, Integer.class);
    }

    private Showtime createShowtime() {
        Performance performance = performanceRepository.save(Performance.create("좌석 잠금 비교", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED, startsAt,
                startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 10, 4));
    }

    private List<Long> createSeats(Showtime showtime, int count) {
        List<Seat> seats = new ArrayList<>();
        for (int i = 1; i <= count; i++) {
            seats.add(Seat.forSale(showtime, SeatType.RESERVED, "A" + i));
        }
        return seatRepository.saveAll(seats).stream().map(Seat::getId).toList();
    }

    // reproduceHoldOverlap 작업이 '|'로 시작하는 줄만 화면에 보여 준다(build.gradle)
    private void print(Result none, Result current) {
        System.out.printf("""
                | 좌석 %d개에 구매자 %,d명, %d번 합계 | 잠금 없음 | 지금 방식(FOR UPDATE) |
                |---|---:|---:|
                | 선점에 성공한 구매자 | %d | %d |
                | 두 명 이상이 선점한 좌석 | %d | %d |
                | 선점하고도 확정하지 못한 구매자 | %d | %d |
                | 두 번 확정된 좌석 | %d | %d |
                | 교착으로 실패한 선점 | %d | %d |
                """, SEATS, BUYERS, ROUNDS, none.held(), current.held(), none.seatsHeldByTwo(),
                current.seatsHeldByTwo(), none.unconfirmed(), current.unconfirmed(), none.seatsSoldTwice(),
                current.seatsSoldTwice(), none.deadlocks(), current.deadlocks());
    }

    private record Result(int held, int seatsHeldByTwo, int unconfirmed, int seatsSoldTwice, int deadlocks) {
    }

    static class ChosenSeatLock implements ReservedSeatLockStrategy {

        static final String NAME = "chosen-by-test";

        private volatile ReservedSeatLock chosen;

        void use(ReservedSeatLock lock) {
            chosen = lock;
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
            return chosen.lock(seatIds);
        }
    }
}
