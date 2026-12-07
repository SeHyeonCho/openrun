package com.openrun.reservation.common.config;

import java.time.Clock;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpStatus;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.csrf.CsrfFilter;
import org.springframework.security.web.csrf.CsrfTokenRepository;

@Configuration
@Profile("loadtest")
class LoadTestSecurityConfig {

    static final String LOADTEST_PATHS = "/api/loadtest/**";

    @Bean
    @Order(1)
    public SecurityFilterChain loadTestSecurityFilterChain(HttpSecurity http, CsrfTokenRepository csrfTokenRepository,
            Clock clock, @Value("${openrun.loadtest.token}") String token) throws Exception {
        http
                .securityMatcher(LOADTEST_PATHS)
                .authorizeHttpRequests(authorize -> authorize.anyRequest().permitAll())
                .csrf(csrf -> csrf.spa().csrfTokenRepository(csrfTokenRepository))
                .addFilterBefore(new LoadTestTokenFilter(token, clock), CsrfFilter.class)
                .addFilterAfter(new CsrfCookieFilter(), CsrfFilter.class)
                .exceptionHandling(exceptions -> exceptions
                        .authenticationEntryPoint((request, response, e) ->
                                SecurityConfig.writeProblem(response, HttpStatus.UNAUTHORIZED, clock))
                        .accessDeniedHandler((request, response, e) ->
                                SecurityConfig.writeProblem(response, HttpStatus.FORBIDDEN, clock)));
        return http.build();
    }
}
