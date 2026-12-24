package com.openrun.reservation.buyer.application;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.dao.PessimisticLockingFailureException;
import org.springframework.security.oauth2.client.userinfo.DefaultOAuth2UserService;
import org.springframework.security.oauth2.client.userinfo.OAuth2UserRequest;
import org.springframework.security.oauth2.client.userinfo.OAuth2UserService;
import org.springframework.security.oauth2.core.OAuth2AuthenticationException;
import org.springframework.security.oauth2.core.OAuth2Error;
import org.springframework.security.oauth2.core.OAuth2ErrorCodes;
import org.springframework.security.oauth2.core.user.OAuth2User;
import org.springframework.stereotype.Service;
import org.springframework.transaction.CannotCreateTransactionException;

@Slf4j
@Service
@RequiredArgsConstructor
public class KakaoOAuth2UserService implements OAuth2UserService<OAuth2UserRequest, OAuth2User> {

    private static final OAuth2Error SERVER_BUSY = new OAuth2Error(OAuth2ErrorCodes.TEMPORARILY_UNAVAILABLE);

    private final OAuth2UserService<OAuth2UserRequest, OAuth2User> kakaoUserInfoClient = new DefaultOAuth2UserService();
    private final BuyerService buyerService;

    @Override
    public OAuth2User loadUser(OAuth2UserRequest request) throws OAuth2AuthenticationException {
        OAuth2User kakaoUser = kakaoUserInfoClient.loadUser(request);
        KakaoAccount account = KakaoAccount.from(kakaoUser.getAttributes());
        try {
            return login(account);
        } catch (PessimisticLockingFailureException | CannotCreateTransactionException e) {
            log.warn("서버가 바빠 로그인을 처리하지 못했다 ({})", e.getClass().getSimpleName());
            throw new OAuth2AuthenticationException(SERVER_BUSY, e);
        }
    }

    public LoginBuyer login(KakaoAccount account) {
        try {
            return buyerService.loginWithKakao(account);
        } catch (DataIntegrityViolationException e) {
            return buyerService.loginWithKakao(account);
        }
    }
}
