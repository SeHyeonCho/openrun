package com.openrun.reservation.common.config;

import com.openrun.reservation.loadtest.LoadTestAccessKey;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.time.Clock;
import org.springframework.http.HttpStatus;
import org.springframework.web.filter.OncePerRequestFilter;

class LoadTestTokenFilter extends OncePerRequestFilter {

    static final String TOKEN_HEADER = "X-Loadtest-Token";

    private final LoadTestAccessKey accessKey;
    private final Clock clock;

    LoadTestTokenFilter(LoadTestAccessKey accessKey, Clock clock) {
        this.accessKey = accessKey;
        this.clock = clock;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        if (!accessKey.matches(request.getHeader(TOKEN_HEADER))) {
            SecurityConfig.writeProblem(response, HttpStatus.UNAUTHORIZED, clock);
            return;
        }
        chain.doFilter(request, response);
    }
}
