package com.openrun.reservation.loadtest;

import com.openrun.reservation.buyer.application.LoadTestBuyerService;
import com.openrun.reservation.buyer.application.LoginBuyer;
import com.openrun.reservation.buyer.application.MeResponse;
import com.openrun.reservation.common.web.ApiProblemException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.time.Clock;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContext;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.core.context.SecurityContextHolderStrategy;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import org.springframework.security.web.context.SecurityContextRepository;
import org.springframework.security.web.csrf.CsrfTokenRepository;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Profile("loadtest")
@RequiredArgsConstructor
class LoadTestLoginController {

    private final LoadTestBuyerService loadTestBuyerService;
    private final CsrfTokenRepository csrfTokenRepository;
    private final Clock clock;
    private final SecurityContextRepository securityContextRepository = new HttpSessionSecurityContextRepository();
    private final SecurityContextHolderStrategy securityContextHolderStrategy =
            SecurityContextHolder.getContextHolderStrategy();

    @PostMapping("/api/loadtest/login")
    public MeResponse login(@RequestBody LoadTestLoginRequest request, HttpServletRequest httpRequest,
            HttpServletResponse httpResponse) {
        if (request == null || !StringUtils.hasText(request.buyerId())) {
            throw ApiProblemException.badRequest("buyerId가 필요하다");
        }
        LoginBuyer buyer = loadTestBuyerService.login(request.buyerId());
        if (httpRequest.getSession(false) != null) {
            httpRequest.changeSessionId();
        }
        SecurityContext context = securityContextHolderStrategy.createEmptyContext();
        context.setAuthentication(
                UsernamePasswordAuthenticationToken.authenticated(buyer, null, buyer.getAuthorities()));
        securityContextHolderStrategy.setContext(context);
        securityContextRepository.saveContext(context, httpRequest, httpResponse);
        // 카카오 로그인(CsrfAuthenticationStrategy)처럼 로그인 전 토큰을 버리고 새 토큰을 쿠키로 내려 준다
        csrfTokenRepository.saveToken(csrfTokenRepository.generateToken(httpRequest), httpRequest, httpResponse);
        return MeResponse.of(buyer, clock.instant());
    }
}
