package com.openrun.reservation.common.web;

import jakarta.servlet.http.HttpServletRequest;
import java.util.regex.Pattern;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.dao.PessimisticLockingFailureException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ProblemDetail;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.HandlerMapping;

@Slf4j
@RestControllerAdvice
@Order(Ordered.LOWEST_PRECEDENCE)
public class ServerFailureProblemAdvice {

    private static final String RETRY_AFTER_SECONDS = "1";
    private static final String IDEMPOTENCY_KEY = "Idempotency-Key";
    private static final Pattern UUID = Pattern.compile("[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}");

    @ExceptionHandler({PessimisticLockingFailureException.class, CannotCreateTransactionException.class})
    public ResponseEntity<ProblemDetail> busy(Exception e, HttpServletRequest request) {
        log.warn("서버가 바빠 요청을 처리하지 못했다: {} ({})", describe(request), e.getClass().getSimpleName());
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .header(HttpHeaders.RETRY_AFTER, RETRY_AFTER_SECONDS)
                .body(ProblemDetail.forStatusAndDetail(HttpStatus.SERVICE_UNAVAILABLE,
                        "요청이 많아 지금 처리하지 못했습니다. 잠시 뒤 다시 시도해 주세요."));
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ProblemDetail> unexpected(Exception e, HttpServletRequest request) {
        log.error("요청을 처리하다 예상하지 못한 예외가 났다: {} ({})", describe(request), e.getClass().getSimpleName(), e);
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .body(ProblemDetail.forStatusAndDetail(HttpStatus.INTERNAL_SERVER_ERROR, "서버에서 요청을 처리하지 못했습니다."));
    }

    private static String describe(HttpServletRequest request) {
        Object pattern = request.getAttribute(HandlerMapping.BEST_MATCHING_PATTERN_ATTRIBUTE);
        String path = pattern != null ? pattern.toString() : "(경로 패턴 없음)";
        String idempotencyKey = request.getHeader(IDEMPOTENCY_KEY);
        String key = idempotencyKey == null ? ""
                : " " + IDEMPOTENCY_KEY + "=" + (UUID.matcher(idempotencyKey).matches() ? idempotencyKey : "(UUID 아님)");
        return request.getMethod() + " " + path + key;
    }
}
