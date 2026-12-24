package com.openrun.reservation.common.web;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.dao.CannotAcquireLockException;
import org.springframework.dao.PessimisticLockingFailureException;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

@ExtendWith(OutputCaptureExtension.class)
class ServerFailureProblemAdviceTest {

    private static final Instant NOW = Instant.parse("2026-12-13T07:00:00Z");
    private static final String SECRET_TOKEN = "order-token-that-must-not-be-logged";

    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        Clock clock = Clock.fixed(NOW, ZoneOffset.UTC);
        mockMvc = MockMvcBuilders.standaloneSetup(new FailingController())
                .setControllerAdvice(new ServerFailureProblemAdvice(), new ServerTimeProblemDetailAdvice(clock))
                .build();
    }

    @Test
    @DisplayName("잠금 대기 시간 초과는 다시 보내도 되는 503 Problem Details와 서버 시각으로 응답한다")
    void lockWaitTimeoutIsServiceUnavailable() throws Exception {
        mockMvc.perform(post("/test/lock").header("Idempotency-Key", "11111111-1111-1111-1111-111111111111"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().string("Retry-After", "1"))
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.status").value(503))
                .andExpect(jsonPath("$.code").doesNotExist())
                .andExpect(jsonPath("$.serverTime").value(NOW.toString()));
    }

    @Test
    @DisplayName("비관적 잠금 실패와 커넥션 획득 실패도 503으로 응답한다")
    void otherResourceWaitsAreServiceUnavailable() throws Exception {
        mockMvc.perform(post("/test/pessimistic")).andExpect(status().isServiceUnavailable());
        mockMvc.perform(get("/test/connection")).andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.serverTime").value(NOW.toString()));
    }

    @Test
    @DisplayName("그 밖의 예상하지 못한 예외는 500 Problem Details와 서버 시각으로 응답한다")
    void unexpectedExceptionIsInternalServerError() throws Exception {
        mockMvc.perform(get("/test/unexpected"))
                .andExpect(status().isInternalServerError())
                .andExpect(header().doesNotExist("Retry-After"))
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_PROBLEM_JSON))
                .andExpect(jsonPath("$.status").value(500))
                .andExpect(jsonPath("$.detail").value("서버에서 요청을 처리하지 못했습니다."))
                .andExpect(jsonPath("$.serverTime").value(NOW.toString()));
    }

    @Test
    @DisplayName("실패 로그에는 요청 경로 대신 경로 패턴과 선점 요청 식별자, 예외 이름을 남기고 주문 토큰은 남기지 않는다")
    void failureLogNamesRequestWithoutToken(CapturedOutput output) throws Exception {
        mockMvc.perform(post("/test/orders/{token}/confirm", SECRET_TOKEN)
                .header("Idempotency-Key", "22222222-2222-2222-2222-222222222222"));

        assertThat(output.getAll())
                .contains("POST /test/orders/{token}/confirm")
                .contains("22222222-2222-2222-2222-222222222222")
                .contains("CannotAcquireLockException")
                .doesNotContain(SECRET_TOKEN);
    }

    @Test
    @DisplayName("UUID가 아닌 선점 요청 식별자는 로그에 그대로 쓰지 않는다")
    void malformedIdempotencyKeyIsNotLogged(CapturedOutput output) throws Exception {
        mockMvc.perform(post("/test/lock").header("Idempotency-Key", "forged\nFAKE LOG LINE"));

        assertThat(output.getAll()).contains("Idempotency-Key=(UUID 아님)").doesNotContain("FAKE LOG LINE");
    }

    @Test
    @DisplayName("예상하지 못한 예외는 원인을 찾을 수 있게 스택과 함께 남긴다")
    void unexpectedExceptionLogsStack(CapturedOutput output) throws Exception {
        mockMvc.perform(get("/test/unexpected"));

        assertThat(output.getAll())
                .contains("GET /test/unexpected")
                .contains("IllegalStateException")
                .contains("at com.openrun.reservation.common.web.ServerFailureProblemAdviceTest$FailingController");
    }

    @RestController
    static class FailingController {

        @PostMapping("/test/lock")
        void lock() {
            throw new CannotAcquireLockException("Lock wait timeout exceeded");
        }

        @PostMapping("/test/pessimistic")
        void pessimistic() {
            throw new PessimisticLockingFailureException("lock failed");
        }

        @GetMapping("/test/connection")
        void connection() {
            throw new CannotCreateTransactionException("Connection is not available, request timed out");
        }

        @GetMapping("/test/unexpected")
        void unexpected() {
            throw new IllegalStateException("뜻밖의 실패");
        }

        @PostMapping("/test/orders/{token}/confirm")
        void confirm(@PathVariable String token) {
            throw new CannotAcquireLockException("Lock wait timeout exceeded");
        }
    }
}
