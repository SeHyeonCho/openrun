package com.openrun.reservation.buyer.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.openrun.reservation.DatabaseCleaner;
import com.openrun.reservation.ProductionWaitLimits;
import com.openrun.reservation.TestcontainersConfiguration;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.Statement;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import javax.sql.DataSource;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.mock.web.MockHttpSession;
import org.springframework.test.context.ContextConfiguration;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.RequestBuilder;
import org.springframework.web.util.UriComponentsBuilder;
import org.springframework.web.util.UriUtils;

@SpringBootTest(properties = "spring.datasource.hikari.maximum-pool-size=" + LoginCallbackBusyTest.POOL_SIZE)
@Import({TestcontainersConfiguration.class, DatabaseCleaner.class})
@ContextConfiguration(initializers = ProductionWaitLimits.class)
@AutoConfigureMockMvc
@ExtendWith(OutputCaptureExtension.class)
class LoginCallbackBusyTest {

    static final int POOL_SIZE = 2;
    private static final Duration RESOURCE_WAIT = Duration.ofSeconds(2);
    private static final Duration RETURN_LIMIT = Duration.ofSeconds(10);
    private static final long KAKAO_ID = 1001L;
    private static final HttpServer KAKAO = startKakao();

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private DataSource dataSource;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private DatabaseCleaner databaseCleaner;

    @DynamicPropertySource
    static void kakaoEndpoints(DynamicPropertyRegistry registry) {
        String baseUrl = "http://127.0.0.1:" + KAKAO.getAddress().getPort();
        registry.add("spring.security.oauth2.client.provider.kakao.token-uri", () -> baseUrl + "/oauth/token");
        registry.add("spring.security.oauth2.client.provider.kakao.user-info-uri", () -> baseUrl + "/v2/user/me");
    }

    @AfterAll
    static void stopKakao() {
        KAKAO.stop(0);
    }

    @AfterEach
    void cleanUp() {
        databaseCleaner.clean();
    }

    @Test
    @DisplayName("커넥션 풀이 모두 쓰이는 동안 온 카카오 로그인 콜백은 커넥션 대기 상한 안에 로그인하지 않은 채 화면으로 돌려보내고, 다시 로그인하면 로그인된다")
    void callbackWithoutConnectionReturnsToScreenAndCanLoginAgain(CapturedOutput output) throws Exception {
        MockHttpSession session = new MockHttpSession();
        RequestBuilder callback = kakaoCallback(session);

        List<Connection> held = new ArrayList<>();
        Timed timed;
        try {
            for (int i = 0; i < POOL_SIZE; i++) {
                held.add(dataSource.getConnection());
            }
            timed = timed(callback);
        } finally {
            for (Connection connection : held) {
                connection.close();
            }
        }

        expectReturnedToScreenWithinWait(timed);
        mockMvc.perform(get("/api/me").session(session)).andExpect(status().isUnauthorized());
        assertThat(jdbcTemplate.queryForObject("SELECT COUNT(*) FROM buyer", Integer.class)).isZero();
        assertThat(output).contains("서버가 바빠 로그인을 처리하지 못했다", "CannotCreateTransactionException");

        mockMvc.perform(kakaoCallback(session)).andExpect(status().isFound());
        mockMvc.perform(get("/api/me").session(session)).andExpect(status().isOk());
    }

    @Test
    @DisplayName("다른 트랜잭션이 구매자 행을 잠근 동안 이미 로그인한 구매자가 바뀐 닉네임으로 다시 로그인하면 잠금 대기 상한 안에 화면으로 돌려보내고, 로그인 상태와 닉네임을 바꾸지 않는다")
    void callbackWaitingForBuyerRowReturnsToScreenAndKeepsLogin(CapturedOutput output) throws Exception {
        MockHttpSession session = new MockHttpSession();
        mockMvc.perform(kakaoCallback(session)).andExpect(status().isFound());
        jdbcTemplate.update("UPDATE buyer SET nickname = '밤산책' WHERE kakao_id = ?", KAKAO_ID);
        RequestBuilder callback = kakaoCallback(session);

        Timed timed;
        try (Connection other = dataSource.getConnection(); Statement statement = other.createStatement()) {
            other.setAutoCommit(false);
            statement.executeQuery("SELECT id FROM buyer WHERE kakao_id = " + KAKAO_ID + " FOR UPDATE").close();
            timed = timed(callback);
            other.rollback();
        }

        expectReturnedToScreenWithinWait(timed);
        mockMvc.perform(get("/api/me").session(session)).andExpect(status().isOk());
        assertThat(jdbcTemplate.queryForObject("SELECT nickname FROM buyer WHERE kakao_id = ?", String.class, KAKAO_ID))
                .isEqualTo("밤산책");
        assertThat(output).contains("서버가 바빠 로그인을 처리하지 못했다");
    }

    private RequestBuilder kakaoCallback(MockHttpSession session) throws Exception {
        String kakaoLoginUrl = mockMvc.perform(get("/oauth2/authorization/kakao").session(session))
                .andReturn().getResponse().getRedirectedUrl();
        String state = UriComponentsBuilder.fromUriString(kakaoLoginUrl).build().getQueryParams().getFirst("state");
        return get("/login/oauth2/code/kakao").session(session)
                .param("code", "test-code")
                .param("state", UriUtils.decode(state, StandardCharsets.UTF_8));
    }

    private void expectReturnedToScreenWithinWait(Timed timed) {
        assertThat(timed.response().getStatus()).isEqualTo(302);
        assertThat(timed.response().getRedirectedUrl()).isEqualTo("/");
        assertThat(timed.elapsed()).isGreaterThanOrEqualTo(RESOURCE_WAIT.minusMillis(100)).isLessThan(RETURN_LIMIT);
    }

    private Timed timed(RequestBuilder request) throws Exception {
        long started = System.nanoTime();
        MockHttpServletResponse response = mockMvc.perform(request).andReturn().getResponse();
        return new Timed(response, Duration.ofNanos(System.nanoTime() - started));
    }

    private static HttpServer startKakao() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0);
            respondJson(server, "/oauth/token", """
                    {"access_token": "test-access-token", "token_type": "bearer", "expires_in": 3600}""");
            respondJson(server, "/v2/user/me", """
                    {"id": %d, "kakao_account": {"profile": {"nickname": "새벽산책"}}}""".formatted(KAKAO_ID));
            server.start();
            return server;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static void respondJson(HttpServer server, String path, String json) {
        byte[] body = json.getBytes(StandardCharsets.UTF_8);
        server.createContext(path, exchange -> {
            exchange.getResponseHeaders().add("Content-Type", MediaType.APPLICATION_JSON_VALUE);
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
    }

    private record Timed(MockHttpServletResponse response, Duration elapsed) {
    }
}
