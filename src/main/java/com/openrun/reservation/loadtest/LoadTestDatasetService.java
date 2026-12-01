package com.openrun.reservation.loadtest;

import com.openrun.reservation.booking.application.LoadTestShowtimeService;
import com.openrun.reservation.booking.application.LoadTestShowtimeSpec;
import com.openrun.reservation.booking.application.LoadTestShowtimes;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.buyer.application.LoadTestBuyerService;
import com.openrun.reservation.common.web.ApiProblemException;
import java.util.List;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Profile("loadtest")
@RequiredArgsConstructor
class LoadTestDatasetService {

    static final int MAX_ROWS = 26;
    static final int MAX_SEATS = 10_000;
    static final int MAX_BUYERS = 20_000;

    private final LoadTestShowtimeService loadTestShowtimeService;
    private final LoadTestBuyerService loadTestBuyerService;

    @Transactional
    public LoadTestDatasetResponse prepare(LoadTestDatasetRequest request) {
        LoadTestShowtimeSpec spec = specOf(request);
        loadTestShowtimeService.deleteAll();
        // 측정 공연 밖에 기록(주문·선점 요청·구매자 잠금)이 남은 구매자는 지우지 않아 남은 기록이 없는 구매자를 가리키지 않게 한다
        List<String> buyerIds = loadTestBuyerService.replaceBuyers(request.buyers(),
                loadTestShowtimeService.buyerIdsWithRecords());
        LoadTestShowtimes showtimes = loadTestShowtimeService.create(spec);
        return new LoadTestDatasetResponse(showtimes.performanceId(), showtimes.showtimeId(),
                showtimes.warmupPerformanceId(), showtimes.warmupShowtimeId(), buyerIds);
    }

    private LoadTestShowtimeSpec specOf(LoadTestDatasetRequest request) {
        if (request.seatType() == null) {
            throw ApiProblemException.badRequest("seatType이 필요하다");
        }
        if (request.buyers() == null || request.buyers() < 1 || request.buyers() > MAX_BUYERS) {
            throw ApiProblemException.badRequest("buyers는 1 이상 " + MAX_BUYERS + " 이하여야 한다");
        }
        if (request.salesOpenAt() == null || request.salesCloseAt() == null
                || !request.salesOpenAt().isBefore(request.salesCloseAt())) {
            throw ApiProblemException.badRequest("salesOpenAt은 salesCloseAt보다 앞서야 한다");
        }
        if (request.seatType() == SeatType.RESERVED) {
            if (request.rows() == null || request.columns() == null || request.seats() != null
                    || request.rows() < 1 || request.rows() > MAX_ROWS || request.columns() < 1) {
                throw ApiProblemException.badRequest(
                        "지정석은 rows(1~" + MAX_ROWS + ")와 columns(1 이상)만 정한다");
            }
            long seats = (long) request.rows() * request.columns();
            if (seats > MAX_SEATS) {
                throw ApiProblemException.badRequest("좌석은 " + MAX_SEATS + "석 이하여야 한다");
            }
            return new LoadTestShowtimeSpec(SeatType.RESERVED, request.rows(), request.columns(), (int) seats,
                    request.salesOpenAt(), request.salesCloseAt());
        }
        if (request.seats() == null || request.rows() != null || request.columns() != null || request.seats() < 1
                || request.seats() > MAX_SEATS) {
            throw ApiProblemException.badRequest("자유석은 seats(1~" + MAX_SEATS + ")만 정한다");
        }
        return new LoadTestShowtimeSpec(SeatType.GENERAL, 0, 0, request.seats(), request.salesOpenAt(),
                request.salesCloseAt());
    }
}
