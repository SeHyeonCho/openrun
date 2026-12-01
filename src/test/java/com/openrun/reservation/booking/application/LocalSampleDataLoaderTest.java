package com.openrun.reservation.booking.application;

import static org.assertj.core.api.Assertions.assertThat;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.MutableClock;
import com.openrun.reservation.MutableClockConfiguration;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.SalesStatus;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.time.Duration;
import java.time.Instant;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

@SpringBootTest
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class, MutableClockConfiguration.class})
class LocalSampleDataLoaderTest {

    private static final Instant NOW = Instant.parse("2026-11-04T10:30:00Z");

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private PerformanceQueryService performanceQueryService;

    @Autowired
    private MutableClock clock;

    @Autowired
    private TransactionTemplate transactionTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    private LocalSampleDataLoader loader;

    @BeforeEach
    void setUp() {
        loader = new LocalSampleDataLoader(performanceRepository, showtimeRepository, seatRepository, clock);
    }

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("빈 DB에서는 포스터가 있는 샘플 공연과 판매 중인 회차 두 개를 만든다")
    void createsSampleWhenEmpty() {
        clock.setInstant(NOW);

        load();

        assertThat(performanceRepository.findAll()).singleElement()
                .satisfies(performance -> assertThat(performance.getPosterUrl()).isNotNull());
        Long performanceId = performanceRepository.findAll().getFirst().getId();
        assertThat(performanceQueryService.find(performanceId).showtimes())
                .hasSize(2)
                .allSatisfy(showtime -> assertThat(showtime.salesStatus()).isEqualTo(SalesStatus.ON_SALE));
    }

    @Test
    @DisplayName("판매가 끝나지 않은 회차가 있으면 새로 만들지 않는다")
    void skipsWhileShowtimeIsOnSale() {
        clock.setInstant(NOW);
        load();

        clock.setInstant(NOW.plus(Duration.ofDays(10)));
        load();

        assertThat(performanceRepository.count()).isEqualTo(1);
    }

    @Test
    @DisplayName("모든 회차의 판매가 끝났으면 기존 데이터는 두고 판매 중인 샘플 공연을 새로 만든다")
    void createsNewSampleWhenAllShowtimesClosed() {
        clock.setInstant(NOW);
        load();
        long seats = seatRepository.count();

        clock.setInstant(NOW.plus(Duration.ofDays(30)));
        load();

        assertThat(performanceRepository.count()).isEqualTo(2);
        assertThat(seatRepository.count()).isEqualTo(seats * 2);
        assertThat(showtimeRepository.existsBySalesOpenAtLessThanEqualAndSalesCloseAtAfter(clock.instant(),
                clock.instant())).isTrue();
    }

    @Test
    @DisplayName("판매 시작 전 회차만 있으면 판매 중인 회차가 없으므로 샘플 공연을 새로 만든다")
    void createsSampleWhenOnlyBeforeSaleShowtimeExists() {
        Performance performance = performanceRepository.save(Performance.create("판매 전 공연", "테스트 공연장"));
        Instant startsAt = NOW.plus(Duration.ofDays(14));
        showtimeRepository.save(Showtime.create(performance, SeatType.GENERAL, startsAt,
                startsAt.plus(Duration.ofHours(2)), NOW.plus(Duration.ofDays(1)), 10, 4));
        clock.setInstant(NOW);

        load();

        assertThat(performanceRepository.count()).isEqualTo(2);
        assertThat(showtimeRepository.existsBySalesOpenAtLessThanEqualAndSalesCloseAtAfter(NOW, NOW)).isTrue();
    }

    @Test
    @DisplayName("판매 중인 샘플 회차가 모두 매진이면 판매 기간이 남아 있어도 샘플 공연을 새로 만든다")
    void createsNewSampleWhenOnSaleShowtimesAreSoldOut() {
        clock.setInstant(NOW);
        load();
        jdbcTemplate.update("UPDATE seat SET status = 'NOT_FOR_SALE'");

        clock.setInstant(NOW.plus(Duration.ofDays(1)));
        load();

        assertThat(performanceRepository.count()).isEqualTo(2);
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM seat WHERE status = 'AVAILABLE'", Integer.class))
                .isPositive();
    }

    @Test
    @DisplayName("판매 중인 회차에 살 수 있는 좌석이 한 석이라도 남으면 새로 만들지 않는다")
    void skipsWhileOneSeatRemains() {
        clock.setInstant(NOW);
        load();
        jdbcTemplate.update("UPDATE seat SET status = 'NOT_FOR_SALE'");
        jdbcTemplate.update("UPDATE seat SET status = 'AVAILABLE' ORDER BY id LIMIT 1");

        clock.setInstant(NOW.plus(Duration.ofDays(1)));
        load();

        assertThat(performanceRepository.count()).isEqualTo(1);
    }

    @Test
    @DisplayName("판매 중인 회차가 부하 측정용 공연뿐이면 샘플 공연을 새로 만든다")
    void ignoresLoadTestPerformances() {
        Performance loadTest = performanceRepository.saveAndFlush(Performance.create("부하 측정 공연", "부하 측정 전용"));
        jdbcTemplate.update("INSERT INTO load_test_performance (performance_id) VALUES (?)", loadTest.getId());
        Instant startsAt = NOW.plus(Duration.ofDays(1));
        Showtime showtime = showtimeRepository.save(Showtime.create(loadTest, SeatType.RESERVED, startsAt,
                startsAt.plus(Duration.ofHours(2)), NOW.minus(Duration.ofHours(1)), 2, 4));
        seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1"));
        clock.setInstant(NOW);

        load();

        assertThat(performanceRepository.count()).isEqualTo(2);
    }

    private void load() {
        transactionTemplate.executeWithoutResult(status -> loader.run(null));
    }
}
