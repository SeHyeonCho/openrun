package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Profile("loadtest")
@RequiredArgsConstructor
public class LoadTestShowtimeService {

    private static final String MEASUREMENT_TITLE = "부하 측정 공연";
    private static final String WARMUP_TITLE = "부하 측정 준비 공연";
    private static final String VENUE = "부하 측정 전용";
    private static final Duration SHOW_AFTER_SALES_CLOSE = Duration.ofDays(1);
    private static final Duration RUNNING_TIME = Duration.ofHours(2);
    // ADR 0003 잠금 순서(선점 요청 기록 → 구매자 잠금 → 좌석 → 주문 → 회차 순번)를 따르고, 외래 키가 가리키는 행보다 먼저 지운다
    private static final List<String> DELETE_BY_SHOWTIME = List.of(
            "DELETE FROM hold_request WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime_buyer WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM order_seat WHERE order_id IN (SELECT id FROM orders WHERE showtime_id IN (:showtimeIds))",
            "DELETE FROM seat WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM order_entry_number WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM orders WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime_entry_sequence WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime WHERE id IN (:showtimeIds)");

    private final PerformanceRepository performanceRepository;
    private final ShowtimeRepository showtimeRepository;
    private final SeatRepository seatRepository;
    private final NamedParameterJdbcTemplate jdbcTemplate;

    @Transactional
    public void deleteAll() {
        List<Long> performanceIds = jdbcTemplate.getJdbcTemplate()
                .queryForList("SELECT performance_id FROM load_test_performance", Long.class);
        if (performanceIds.isEmpty()) {
            return;
        }
        MapSqlParameterSource performances = new MapSqlParameterSource("performanceIds", performanceIds);
        List<Long> showtimeIds = jdbcTemplate.queryForList(
                "SELECT id FROM showtime WHERE performance_id IN (:performanceIds)", performances, Long.class);
        if (!showtimeIds.isEmpty()) {
            MapSqlParameterSource showtimes = new MapSqlParameterSource("showtimeIds", showtimeIds);
            DELETE_BY_SHOWTIME.forEach(sql -> jdbcTemplate.update(sql, showtimes));
        }
        jdbcTemplate.update("DELETE FROM load_test_performance WHERE performance_id IN (:performanceIds)",
                performances);
        jdbcTemplate.update("DELETE FROM performance WHERE id IN (:performanceIds)", performances);
    }

    @Transactional(readOnly = true)
    public List<Long> buyerIdsWithRecords() {
        return jdbcTemplate.getJdbcTemplate().queryForList("""
                SELECT buyer_id FROM orders
                UNION SELECT buyer_id FROM hold_request
                UNION SELECT buyer_id FROM showtime_buyer
                """, Long.class);
    }

    @Transactional
    public LoadTestShowtimes create(LoadTestShowtimeSpec spec) {
        Showtime measurement = createShowtime(MEASUREMENT_TITLE, spec);
        Showtime warmup = createShowtime(WARMUP_TITLE, spec);
        return new LoadTestShowtimes(measurement.getPerformance().getId(), measurement.getId(),
                warmup.getPerformance().getId(), warmup.getId());
    }

    private Showtime createShowtime(String title, LoadTestShowtimeSpec spec) {
        Performance performance = performanceRepository.saveAndFlush(Performance.create(title, VENUE));
        jdbcTemplate.getJdbcTemplate()
                .update("INSERT INTO load_test_performance (performance_id) VALUES (?)", performance.getId());
        Instant startsAt = spec.salesCloseAt().plus(SHOW_AFTER_SALES_CLOSE);
        Showtime showtime = showtimeRepository.save(Showtime.create(performance, spec.seatType(),
                startsAt, startsAt.plus(RUNNING_TIME), spec.salesOpenAt(), spec.salesCloseAt(),
                LoadTestShowtimeSpec.HOLD_MINUTES, LoadTestShowtimeSpec.MAX_SEATS_PER_USER));
        seatRepository.saveAll(seats(showtime, spec));
        return showtime;
    }

    private List<Seat> seats(Showtime showtime, LoadTestShowtimeSpec spec) {
        List<Seat> seats = new ArrayList<>();
        if (spec.seatType() == SeatType.RESERVED) {
            for (int row = 0; row < spec.rows(); row++) {
                char rowLabel = (char) ('A' + row);
                for (int column = 1; column <= spec.columns(); column++) {
                    seats.add(Seat.forSale(showtime, SeatType.RESERVED, rowLabel + String.valueOf(column)));
                }
            }
            return seats;
        }
        for (int number = 1; number <= spec.seats(); number++) {
            seats.add(Seat.forSale(showtime, SeatType.GENERAL, String.valueOf(number)));
        }
        return seats;
    }
}
