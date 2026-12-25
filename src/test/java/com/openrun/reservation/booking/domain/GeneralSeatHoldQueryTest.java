package com.openrun.reservation.booking.domain;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

@SpringBootTest
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
class GeneralSeatHoldQueryTest {

    private static final int SEATS = 500;
    private static final int EARLIER_SHOWTIMES = 9;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DataSource dataSource;

    @Autowired
    private PlatformTransactionManager transactionManager;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @ParameterizedTest(name = "{0}석 남음")
    @ValueSource(ints = {500, 150, 100, 50, 25, 10})
    @DisplayName("한 트랜잭션이 한 석을 잡고 끝나지 않아도 다른 트랜잭션이 남은 좌석을 모두 잡을 수 있다")
    void locksOnlyRequestedSeats(int remaining) {
        createShowtimes(EARLIER_SHOWTIMES, SEATS);
        Long showtimeId = createShowtimes(1, remaining);

        inNewTransaction(() -> {
            assertThat(find(showtimeId, 1)).hasSize(1);
            inNewTransaction(() -> assertThat(find(showtimeId, SEATS)).hasSize(remaining - 1));
        });
    }

    @Test
    @DisplayName("다른 회차의 좌석을 읽지 않는다")
    void doesNotReadSeatsOfOtherShowtimes() {
        createShowtimes(EARLIER_SHOWTIMES, SEATS);
        Long showtimeId = createShowtimes(1, SEATS);

        inNewTransaction(() -> {
            long before = rowsRead();
            assertThat(find(showtimeId, 1)).hasSize(1);
            assertThat(rowsRead() - before).isLessThanOrEqualTo(SEATS);
        });
    }

    @Test
    @DisplayName("취소 중인 좌석을 지나간 선점이 끝나지 않아도, 취소가 끝난 좌석은 다른 트랜잭션이 잡을 수 있다")
    void findsSeatReleasedWhileAnotherHoldIsOpen() {
        createShowtimes(EARLIER_SHOWTIMES, SEATS);
        Long showtimeId = createShowtimes(1, SEATS);
        Long firstSeatId = jdbcTemplate.queryForObject("SELECT MIN(id) FROM seat WHERE showtime_id = ?", Long.class,
                showtimeId);
        jdbcTemplate.update("""
                UPDATE seat SET status = 'HELD', held_until = NOW(6) + INTERVAL 1 HOUR,
                                current_order_id = (SELECT id FROM orders WHERE showtime_id = ?)
                WHERE id = ?
                """, showtimeId, firstSeatId);

        inNewTransaction(() -> {
            whileReleasing(firstSeatId, () -> assertThat(find(showtimeId, 1)).hasSize(1));
            inNewTransaction(() -> assertThat(find(showtimeId, SEATS)).hasSize(SEATS - 1));
        });
    }

    private void whileReleasing(Long seatId, Runnable work) {
        try (Connection canceller = dataSource.getConnection();
                PreparedStatement release = canceller.prepareStatement("""
                        UPDATE seat SET status = 'AVAILABLE', held_until = NULL, current_order_id = NULL
                        WHERE id = ?
                        """)) {
            canceller.setAutoCommit(false);
            release.setLong(1, seatId);
            release.executeUpdate();
            work.run();
            canceller.commit();
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
    }

    private List<Seat> find(Long showtimeId, int count) {
        return seatRepository.findHoldableGeneralSeatsForUpdate(showtimeId, Instant.now(), count);
    }

    private long rowsRead() {
        return jdbcTemplate.query("""
                SHOW SESSION STATUS
                WHERE Variable_name IN ('Handler_read_first', 'Handler_read_key', 'Handler_read_next')
                """, (rs, row) -> rs.getLong("Value")).stream().mapToLong(Long::longValue).sum();
    }

    private void inNewTransaction(Runnable work) {
        TransactionTemplate template = new TransactionTemplate(transactionManager);
        template.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        template.setIsolationLevel(TransactionDefinition.ISOLATION_READ_COMMITTED);
        template.executeWithoutResult(status -> work.run());
    }

    private Long createShowtimes(int showtimes, int remaining) {
        Performance performance = performanceRepository.save(Performance.create("자유석 선점 쿼리 테스트 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        Long lastId = null;
        for (int i = 0; i < showtimes; i++) {
            lastId = showtimeRepository.save(Showtime.create(performance, SeatType.GENERAL, startsAt,
                    startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 10, 4)).getId();
            jdbcTemplate.update("""
                    INSERT INTO orders (token, showtime_id, buyer_id, buyer_name, status, held_until,
                                        created_at, updated_at)
                    VALUES (UUID(), ?, 1, '구매자', 'CONFIRMED', NOW(6), NOW(6), NOW(6))
                    """, lastId);
            jdbcTemplate.update("""
                    INSERT INTO seat (showtime_id, type, label, status, current_order_id, created_at, updated_at)
                    WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?)
                    SELECT o.showtime_id, 'GENERAL', n.i, IF(n.i <= ?, 'SOLD', 'AVAILABLE'), IF(n.i <= ?, o.id, NULL),
                           NOW(6), NOW(6)
                    FROM n JOIN orders o ON o.showtime_id = ?
                    """, SEATS, SEATS - remaining, SEATS - remaining, lastId);
        }
        jdbcTemplate.execute("ANALYZE TABLE seat");
        return lastId;
    }
}
