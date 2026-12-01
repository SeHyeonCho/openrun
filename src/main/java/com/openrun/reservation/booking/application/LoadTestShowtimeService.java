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

    private static final Duration SHOW_AFTER_SALES_CLOSE = Duration.ofDays(1);
    private static final Duration RUNNING_TIME = Duration.ofHours(2);
    private static final List<String> DELETE_BY_SHOWTIME = List.of(
            "DELETE FROM order_entry_number WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM hold_request WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM order_seat WHERE order_id IN (SELECT id FROM orders WHERE showtime_id IN (:showtimeIds))",
            "DELETE FROM seat WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM orders WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime_buyer WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime_entry_sequence WHERE showtime_id IN (:showtimeIds)",
            "DELETE FROM showtime WHERE id IN (:showtimeIds)");

    private final PerformanceRepository performanceRepository;
    private final ShowtimeRepository showtimeRepository;
    private final SeatRepository seatRepository;
    private final NamedParameterJdbcTemplate jdbcTemplate;

    @Transactional
    public void deleteAll() {
        MapSqlParameterSource titles = new MapSqlParameterSource("titles", LoadTestPerformances.TITLES);
        List<Long> showtimeIds = jdbcTemplate.queryForList("""
                SELECT s.id FROM showtime s JOIN performance p ON p.id = s.performance_id
                WHERE p.title IN (:titles)
                """, titles, Long.class);
        if (!showtimeIds.isEmpty()) {
            MapSqlParameterSource ids = new MapSqlParameterSource("showtimeIds", showtimeIds);
            DELETE_BY_SHOWTIME.forEach(sql -> jdbcTemplate.update(sql, ids));
        }
        jdbcTemplate.update("DELETE FROM performance WHERE title IN (:titles)", titles);
    }

    @Transactional
    public LoadTestShowtimes create(LoadTestShowtimeSpec spec) {
        Showtime measurement = createShowtime(LoadTestPerformances.MEASUREMENT_TITLE, spec);
        Showtime warmup = createShowtime(LoadTestPerformances.WARMUP_TITLE, spec);
        return new LoadTestShowtimes(measurement.getPerformance().getId(), measurement.getId(),
                warmup.getPerformance().getId(), warmup.getId());
    }

    private Showtime createShowtime(String title, LoadTestShowtimeSpec spec) {
        Performance performance = performanceRepository.save(Performance.create(title, LoadTestPerformances.VENUE));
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
