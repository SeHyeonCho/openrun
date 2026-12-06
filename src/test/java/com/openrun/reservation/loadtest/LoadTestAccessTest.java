package com.openrun.reservation.loadtest;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.csrf;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.TestcontainersConfiguration;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import tools.jackson.databind.json.JsonMapper;

@SpringBootTest
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@AutoConfigureMockMvc
@ActiveProfiles("loadtest")
class LoadTestAccessTest {

    private static final Instant SALES_OPEN_AT = Instant.now().truncatedTo(ChronoUnit.SECONDS).minus(Duration.ofMinutes(1));
    private static final Instant SALES_CLOSE_AT = SALES_OPEN_AT.plus(Duration.ofHours(1));

    @Value("${openrun.loadtest.token}")
    private String loadTestToken;

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private JsonMapper jsonMapper;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @AfterEach
    void tearDown() {
        databaseCleaner.clean();
    }

    @ParameterizedTest(name = "접근 키: {0}")
    @NullSource
    @ValueSource(strings = {"", "wrong-token-0123456789abcdef0123456789", "test-loadtest-token-0123456789abcde"})
    @DisplayName("접근 키가 없거나 다르면 측정 데이터 준비를 거부하고 측정 데이터와 측정용 구매자를 그대로 둔다")
    void rejectsDatasetWithoutValidToken(String token) throws Exception {
        LoadTestDatasetResponse before = prepare(withToken(dataset(3), loadTestToken));
        List<Long> performances = loadTestPerformances();
        List<String> buyers = loadTestBuyers();

        mockMvc.perform(withToken(dataset(5), token))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.status").value(401))
                .andExpect(jsonPath("$.serverTime").exists());

        assertThat(loadTestPerformances()).isEqualTo(performances).contains(before.performanceId());
        assertThat(loadTestBuyers()).isEqualTo(buyers).hasSize(3);
    }

    @ParameterizedTest(name = "접근 키: {0}")
    @NullSource
    @ValueSource(strings = {"wrong-token-0123456789abcdef0123456789"})
    @DisplayName("접근 키가 없거나 다르면 측정용 로그인을 거부하고 세션을 만들지 않는다")
    void rejectsLoginWithoutValidToken(String token) throws Exception {
        String buyerId = prepare(withToken(dataset(1), loadTestToken)).buyerIds().getFirst();

        MvcResult result = mockMvc.perform(withToken(post("/api/loadtest/login").with(csrf())
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"buyerId\": \"%s\"}".formatted(buyerId)), token))
                .andExpect(status().isUnauthorized())
                .andReturn();

        assertThat(result.getRequest().getSession(false)).isNull();
    }

    private MockHttpServletRequestBuilder dataset(int buyers) {
        return post("/api/loadtest/dataset").with(csrf())
                .contentType(MediaType.APPLICATION_JSON)
                .content("""
                        {"seatType": "GENERAL", "seats": 4, "buyers": %d,
                         "salesOpenAt": "%s", "salesCloseAt": "%s"}
                        """.formatted(buyers, SALES_OPEN_AT, SALES_CLOSE_AT));
    }

    private MockHttpServletRequestBuilder withToken(MockHttpServletRequestBuilder request, String token) {
        return token == null ? request : request.header("X-Loadtest-Token", token);
    }

    private LoadTestDatasetResponse prepare(MockHttpServletRequestBuilder request) throws Exception {
        String json = mockMvc.perform(request).andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        return jsonMapper.readValue(json, LoadTestDatasetResponse.class);
    }

    private List<Long> loadTestPerformances() {
        return jdbcTemplate.queryForList("SELECT performance_id FROM load_test_performance ORDER BY performance_id",
                Long.class);
    }

    private List<String> loadTestBuyers() {
        return jdbcTemplate.queryForList("SELECT public_id FROM buyer WHERE type = 'LOAD_TEST' ORDER BY public_id",
                String.class);
    }
}
