package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import com.openrun.reservation.booking.domain.Performance;
import com.openrun.reservation.booking.domain.PerformanceRepository;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.SeatType;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import com.openrun.reservation.buyer.domain.Buyer;
import com.openrun.reservation.buyer.domain.BuyerRepository;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import tools.jackson.databind.json.JsonMapper;

@SpringBootTest
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@AutoConfigureMockMvc
@ActiveProfiles("loadtest")
class LoadTestDatasetTest {

    @Value("${LOADTEST_TOKEN}")
    private String loadTestToken;

    private static final Instant SALES_OPEN_AT = Instant.now().truncatedTo(ChronoUnit.SECONDS).minus(Duration.ofMinutes(1));
    private static final Instant SALES_CLOSE_AT = SALES_OPEN_AT.plus(Duration.ofHours(1));

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JsonMapper jsonMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private BuyerRepository buyerRepository;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("기준 부하 값이면 15행 × 20열 지정석 300석과 측정용 구매자 300명, 준비용 공연을 만든다")
    void preparesBaselineDataset() throws Exception {
        LoadTestDatasetResponse dataset = prepare("""
                {"seatType": "RESERVED", "rows": 15, "columns": 20, "buyers": 300,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT));

        assertShowtime(dataset.showtimeId(), "RESERVED", 300);
        assertThat(labels(dataset.showtimeId())).contains("A1", "A20", "O1", "O20").doesNotContain("P1", "A21");
        assertThat(performanceTitle(dataset.performanceId())).isEqualTo("부하 측정 공연");
        assertThat(performanceTitle(dataset.warmupPerformanceId())).isEqualTo("부하 측정 준비 공연");
        assertShowtime(dataset.warmupShowtimeId(), "RESERVED", 300);
        assertBuyers(dataset.buyerIds(), 300);
    }

    @Test
    @DisplayName("스트레스 부하 값이면 20행 × 25열 지정석 500석과 측정용 구매자 5,000명을 만든다")
    void preparesStressDataset() throws Exception {
        LoadTestDatasetResponse dataset = prepare("""
                {"seatType": "RESERVED", "rows": 20, "columns": 25, "buyers": 5000,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT));

        assertShowtime(dataset.showtimeId(), "RESERVED", 500);
        assertThat(labels(dataset.showtimeId())).contains("A1", "T25").doesNotContain("U1", "A26");
        assertBuyers(dataset.buyerIds(), 5000);
    }

    @Test
    @DisplayName("자유석이면 번호만 있는 좌석 S개를 만든다")
    void preparesGeneralAdmissionDataset() throws Exception {
        LoadTestDatasetResponse dataset = prepare("""
                {"seatType": "GENERAL", "seats": 300, "buyers": 10,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT));

        assertShowtime(dataset.showtimeId(), "GENERAL", 300);
        assertThat(labels(dataset.showtimeId())).contains("1", "300").doesNotContain("301");
        assertBuyers(dataset.buyerIds(), 10);
    }

    @Test
    @DisplayName("측정용 구매자 ID는 준비할 때마다 다른 앞부분에 1부터 시작하는 여섯 자리 번호를 붙인 값이다")
    void numbersLoadTestBuyerIds() throws Exception {
        String body = """
                {"seatType": "GENERAL", "seats": 1, "buyers": 3,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT);

        List<String> first = prepare(body).buyerIds();
        List<String> second = prepare(body).buyerIds();

        String prefix = first.getFirst().substring(0, 18);
        assertThat(prefix).matches("b_[A-Za-z0-9_-]{16}");
        assertThat(first).containsExactly(prefix + "000001", prefix + "000002", prefix + "000003");
        assertThat(second.getFirst()).doesNotStartWith(prefix);
    }

    @Test
    @DisplayName("앱의 기본 로케일이 숫자를 0~9로 쓰지 않아도 측정용 구매자 ID의 번호는 k6가 만드는 것과 같은 0~9다")
    void numbersLoadTestBuyerIdsRegardlessOfDefaultLocale() throws Exception {
        Locale original = Locale.getDefault(Locale.Category.FORMAT);
        Locale.setDefault(Locale.Category.FORMAT, Locale.forLanguageTag("ar-u-nu-arab"));
        try {
            LoadTestDatasetResponse dataset = prepare("""
                    {"seatType": "GENERAL", "seats": 1, "buyers": 1,
                     "salesOpenAt": "%s", "salesCloseAt": "%s"}
                    """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT));

            assertThat(dataset.buyerIds()).singleElement().asString().endsWith("000001");
        } finally {
            Locale.setDefault(Locale.Category.FORMAT, original);
        }
    }

    @Test
    @DisplayName("다시 준비하면 이전 측정의 주문·선점 요청 기록·구매자를 지우고, 측정용이 아닌 데이터는 제목이 같아도 그대로 둔다")
    void replacesOnlyLoadTestData() throws Exception {
        Showtime other = otherShowtime("직접 만든 공연");
        Showtime sameTitle = otherShowtime("부하 측정 공연");
        Long otherSeat = seatRepository.save(Seat.forSale(other, SeatType.RESERVED, "A1")).getId();
        Long kakaoBuyer = buyerRepository.saveAndFlush(Buyer.registerWithKakao(1001L, "밤산책")).getId();
        String body = """
                {"seatType": "RESERVED", "rows": 1, "columns": 2, "buyers": 2,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT);
        LoadTestDatasetResponse first = prepare(body);
        hold(first.buyerIds().getFirst(), first.showtimeId(), seatIds(first.showtimeId()).getFirst());
        assertThat(count("SELECT COUNT(*) FROM orders WHERE showtime_id = ?", first.showtimeId())).isEqualTo(1);

        LoadTestDatasetResponse second = prepare(body);

        assertThat(count("SELECT COUNT(*) FROM orders")).isZero();
        assertThat(count("SELECT COUNT(*) FROM order_seat")).isZero();
        assertThat(count("SELECT COUNT(*) FROM hold_request")).isZero();
        assertThat(count("SELECT COUNT(*) FROM showtime_buyer")).isZero();
        assertThat(count("SELECT COUNT(*) FROM showtime WHERE id = ?", first.showtimeId())).isZero();
        assertThat(count("SELECT COUNT(*) FROM buyer WHERE public_id IN (?, ?)",
                first.buyerIds().get(0), first.buyerIds().get(1))).isZero();
        assertThat(count("SELECT COUNT(*) FROM load_test_performance")).isEqualTo(2);
        assertThat(count("SELECT COUNT(*) FROM showtime WHERE id = ?", sameTitle.getId())).isEqualTo(1);
        assertShowtime(second.showtimeId(), "RESERVED", 2);
        assertThat(count("SELECT COUNT(*) FROM showtime WHERE id = ?", other.getId())).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM seat WHERE id = ? AND status = 'AVAILABLE'", otherSeat)).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM buyer WHERE id = ? AND type = 'KAKAO'", kakaoBuyer)).isEqualTo(1);
    }

    @Test
    @DisplayName("측정 공연 밖에 주문이 남은 측정용 구매자는 다시 준비해도 지우지 않고, 새 구매자 목록에도 넣지 않는다")
    void keepsLoadTestBuyerWithOrderOutsideMeasurement() throws Exception {
        Showtime other = otherShowtime("직접 만든 공연");
        Long otherSeat = seatRepository.save(Seat.forSale(other, SeatType.RESERVED, "A1")).getId();
        String body = """
                {"seatType": "RESERVED", "rows": 1, "columns": 2, "buyers": 2,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_CLOSE_AT);
        LoadTestDatasetResponse first = prepare(body);
        String buyerWithOrder = first.buyerIds().getFirst();
        hold(buyerWithOrder, other.getId(), otherSeat);

        LoadTestDatasetResponse second = prepare(body);

        assertThat(count("SELECT COUNT(*) FROM orders WHERE showtime_id = ?", other.getId())).isEqualTo(1);
        assertThat(count("""
                SELECT COUNT(*) FROM orders o JOIN buyer b ON b.id = o.buyer_id
                WHERE o.showtime_id = ? AND b.public_id = ?
                """, other.getId(), buyerWithOrder)).isEqualTo(1);
        assertThat(count("SELECT COUNT(*) FROM buyer WHERE public_id = ?", first.buyerIds().get(1))).isZero();
        assertThat(second.buyerIds()).hasSize(2).doesNotContain(buyerWithOrder);
        assertThat(count("SELECT COUNT(*) FROM buyer WHERE type = 'LOAD_TEST'")).isEqualTo(3);
    }

    @ParameterizedTest
    @ValueSource(strings = {
            "{\"seatType\": \"RESERVED\", \"rows\": 15, \"buyers\": 10}",
            "{\"seatType\": \"RESERVED\", \"rows\": 27, \"columns\": 1, \"buyers\": 10}",
            "{\"seatType\": \"RESERVED\", \"rows\": 15, \"columns\": 20, \"seats\": 300, \"buyers\": 10}",
            "{\"seatType\": \"GENERAL\", \"rows\": 15, \"columns\": 20, \"buyers\": 10}",
            "{\"seatType\": \"GENERAL\", \"seats\": 0, \"buyers\": 10}",
            "{\"seatType\": \"GENERAL\", \"seats\": 300, \"buyers\": 0}",
            "{\"seatType\": \"GENERAL\", \"seats\": 300, \"buyers\": 20001}",
            "{\"seats\": 300, \"buyers\": 10}",
            "{\"seatType\": \"GENERAL\", \"seats\": 10001, \"buyers\": 10}",
            "{\"seatType\": \"GENERAL\", \"seats\": 2147483647, \"buyers\": 10}",
            "{\"seatType\": \"RESERVED\", \"rows\": 26, \"columns\": 2147483647, \"buyers\": 10}"
    })
    @DisplayName("좌석·구매자 값이 맞지 않으면 400으로 거부하고 데이터를 만들지 않는다")
    void rejectsInvalidRequest(String fields) throws Exception {
        String body = fields.replace("}", ", \"salesOpenAt\": \"%s\", \"salesCloseAt\": \"%s\"}"
                .formatted(SALES_OPEN_AT, SALES_CLOSE_AT));

        request(body).andExpect(status().isBadRequest());
        assertThat(count("SELECT COUNT(*) FROM performance")).isZero();
        assertThat(count("SELECT COUNT(*) FROM buyer")).isZero();
    }

    @Test
    @DisplayName("판매 마감이 판매 시작보다 늦지 않으면 400으로 거부한다")
    void rejectsSalesCloseNotAfterOpen() throws Exception {
        request("""
                {"seatType": "GENERAL", "seats": 10, "buyers": 10,
                 "salesOpenAt": "%s", "salesCloseAt": "%s"}
                """.formatted(SALES_OPEN_AT, SALES_OPEN_AT))
                .andExpect(status().isBadRequest());
    }

    private void assertShowtime(Long showtimeId, String seatType, int seats) {
        Map<String, Object> showtime = jdbcTemplate.queryForMap("""
                SELECT seat_type, hold_minutes, max_seats_per_user, sales_open_at, sales_close_at
                FROM showtime WHERE id = ?
                """, showtimeId);
        assertThat(showtime.get("seat_type")).isEqualTo(seatType);
        assertThat(((Number) showtime.get("hold_minutes")).intValue()).isEqualTo(2);
        assertThat(((Number) showtime.get("max_seats_per_user")).intValue()).isEqualTo(4);
        assertThat(showtimeRepository.findById(showtimeId).orElseThrow())
                .satisfies(found -> {
                    assertThat(found.getSalesOpenAt()).isEqualTo(SALES_OPEN_AT);
                    assertThat(found.getSalesCloseAt()).isEqualTo(SALES_CLOSE_AT);
                });
        assertThat(count("SELECT COUNT(*) FROM seat WHERE showtime_id = ? AND status = 'AVAILABLE' AND type = ?",
                showtimeId, seatType)).isEqualTo(seats);
        assertThat(count("SELECT COUNT(*) FROM seat WHERE showtime_id = ?", showtimeId)).isEqualTo(seats);
    }

    private void assertBuyers(List<String> buyerIds, int buyers) {
        assertThat(buyerIds).hasSize(buyers);
        assertThat(new HashSet<>(buyerIds)).hasSize(buyers);
        assertThat(count("SELECT COUNT(*) FROM buyer WHERE type = 'LOAD_TEST' AND kakao_id IS NULL"))
                .isEqualTo(buyers);
    }

    private List<String> labels(Long showtimeId) {
        return jdbcTemplate.queryForList("SELECT label FROM seat WHERE showtime_id = ?", String.class, showtimeId);
    }

    private List<Long> seatIds(Long showtimeId) {
        return jdbcTemplate.queryForList("SELECT id FROM seat WHERE showtime_id = ? ORDER BY id", Long.class,
                showtimeId);
    }

    private String performanceTitle(Long performanceId) {
        return jdbcTemplate.queryForObject("SELECT title FROM performance WHERE id = ?", String.class, performanceId);
    }

    private int count(String sql, Object... args) {
        return jdbcTemplate.queryForObject(sql, Integer.class, args);
    }

    private LoadTestDatasetResponse prepare(String body) throws Exception {
        String json = request(body).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        return jsonMapper.readValue(json, LoadTestDatasetResponse.class);
    }

    private ResultActions request(String body) throws Exception {
        return mockMvc.perform(post("/api/loadtest/dataset").header("X-Loadtest-Token", loadTestToken).with(csrf())
                .contentType(MediaType.APPLICATION_JSON).content(body));
    }

    private void hold(String buyerId, Long showtimeId, Long seatId) throws Exception {
        MockHttpSession session = (MockHttpSession) mockMvc.perform(post("/api/loadtest/login").header("X-Loadtest-Token", loadTestToken).with(csrf())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"buyerId\": \"%s\"}".formatted(buyerId)))
                .andExpect(status().isOk())
                .andReturn().getRequest().getSession(false);
        mockMvc.perform(post("/api/orders").session(session).with(csrf())
                        .header("Idempotency-Key", UUID.randomUUID().toString())
                        .header("Expected-Buyer-Id", buyerId)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"showtimeId": %d, "seatIds": [%d], "buyerName": "측정구매자1"}
                                """.formatted(showtimeId, seatId)))
                .andExpect(status().isCreated());
    }

    private Showtime otherShowtime(String title) {
        Performance performance = performanceRepository.save(Performance.create(title, "테스트 공연장"));
        Instant startsAt = Instant.now().plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED,
                startsAt, startsAt.plus(Duration.ofHours(2)), Instant.now().minus(Duration.ofHours(1)), 10, 4));
    }
}
