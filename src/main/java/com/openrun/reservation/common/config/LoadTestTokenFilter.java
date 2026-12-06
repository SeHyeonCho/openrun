package com.openrun.reservation.common.config;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Clock;
import org.springframework.http.HttpStatus;
import org.springframework.web.filter.OncePerRequestFilter;

class LoadTestTokenFilter extends OncePerRequestFilter {

    static final String TOKEN_HEADER = "X-Loadtest-Token";

    private final byte[] token;
    private final Clock clock;

    LoadTestTokenFilter(String token, Clock clock) {
        this.token = token.getBytes(StandardCharsets.UTF_8);
        this.clock = clock;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String provided = request.getHeader(TOKEN_HEADER);
        if (provided == null || !MessageDigest.isEqual(token, provided.getBytes(StandardCharsets.UTF_8))) {
            SecurityConfig.writeProblem(response, HttpStatus.UNAUTHORIZED, clock);
            return;
        }
        chain.doFilter(request, response);
    }
}
