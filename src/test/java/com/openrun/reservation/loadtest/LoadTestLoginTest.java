package com.openrun.reservation.loadtest;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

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
import java.util.UUID;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.transaction.annotation.Transactional;

@SpringBootTest
@Import(TestcontainersConfiguration.class)
@AutoConfigureMockMvc
@ActiveProfiles("loadtest")
@Transactional
class LoadTestLoginTest {

    @Value("${openrun.loadtest.token}")
    private String loadTestToken;

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private BuyerRepository buyerRepository;

    @Autowired
    private PerformanceRepository performanceRepository;

    @Autowired
    private ShowtimeRepository showtimeRepository;

    @Autowired
    private SeatRepository seatRepository;

    @Test
    @DisplayName("측정용 구매자로 로그인한 세션으로 내 정보를 조회하고 좌석을 선점할 수 있다")
    void loadTestBuyerUsesLoggedInApis() throws Exception {
        Buyer buyer = buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자1"));
        Showtime showtime = openShowtime();
        Long seatId = seatRepository.save(Seat.forSale(showtime, SeatType.RESERVED, "A1")).getId();

        MockHttpSession session = (MockHttpSession) login(buyer.getPublicId())
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.buyerId").value(buyer.getPublicId()))
                .andReturn().getRequest().getSession(false);

        mockMvc.perform(get("/api/me").session(session))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.buyerId").value(buyer.getPublicId()))
                .andExpect(jsonPath("$.nickname").value("측정구매자1"));
        mockMvc.perform(post("/api/orders").session(session).with(csrf())
                        .header("Idempotency-Key", UUID.randomUUID().toString())
                        .header("Expected-Buyer-Id", buyer.getPublicId())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"showtimeId": %d, "seatIds": [%d], "buyerName": "측정구매자1"}
                                """.formatted(showtime.getId(), seatId)))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("HELD"));
    }

    @Test
    @DisplayName("실제 구매자(카카오)로는 측정용 로그인을 할 수 없다")
    void rejectsKakaoBuyer() throws Exception {
        Buyer kakaoBuyer = buyerRepository.saveAndFlush(Buyer.registerWithKakao(1001L, "밤산책"));

        login(kakaoBuyer.getPublicId())
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("LOAD_TEST_BUYER_NOT_FOUND"));
        mockMvc.perform(get("/api/me")).andExpect(status().isUnauthorized());
    }

    @Test
    @DisplayName("없는 구매자이거나 구매자를 지정하지 않으면 로그인하지 않는다")
    void rejectsUnknownOrMissingBuyer() throws Exception {
        login("b_unknown").andExpect(status().isNotFound());
        mockMvc.perform(post("/api/loadtest/login").header("X-Loadtest-Token", loadTestToken).with(csrf())
                        .contentType(MediaType.APPLICATION_JSON).content("{}"))
                .andExpect(status().isBadRequest());
    }

    @Test
    @DisplayName("측정용 로그인도 CSRF 토큰이 없으면 다른 API와 같은 실패 응답(Problem Details, serverTime)으로 거부한다")
    void requiresCsrfToken() throws Exception {
        Buyer buyer = buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자1"));

        mockMvc.perform(post("/api/loadtest/login").header("X-Loadtest-Token", loadTestToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"buyerId": "%s"}
                                """.formatted(buyer.getPublicId())))
                .andExpect(status().isForbidden())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.status").value(403))
                .andExpect(jsonPath("$.serverTime").exists());
    }

    private ResultActions login(String buyerId) throws Exception {
        return mockMvc.perform(post("/api/loadtest/login").header("X-Loadtest-Token", loadTestToken).with(csrf())
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                        {"buyerId": "%s"}
                        """.formatted(buyerId)));
    }

    private Showtime openShowtime() {
        Performance performance = performanceRepository.save(Performance.create("측정 로그인 공연", "테스트 공연장"));
        Instant now = Instant.now();
        Instant startsAt = now.plus(Duration.ofDays(7));
        return showtimeRepository.save(Showtime.create(performance, SeatType.RESERVED,
                startsAt, startsAt.plus(Duration.ofHours(2)), now.minus(Duration.ofHours(1)), 2, 4));
    }
}
