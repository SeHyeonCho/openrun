package com.openrun.reservation.buyer.domain;

import com.openrun.reservation.common.entity.BaseEntity;
import com.openrun.reservation.common.token.RandomToken;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Buyer extends BaseEntity {

    private static final String PUBLIC_ID_PREFIX = "b_";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 32, unique = true)
    private String publicId;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 20)
    private BuyerType type;

    @Column(unique = true)
    private Long kakaoId;

    @Column(nullable = false, length = 100)
    private String nickname;

    private Buyer(String publicId, BuyerType type, Long kakaoId, String nickname) {
        this.publicId = publicId;
        this.type = type;
        this.kakaoId = kakaoId;
        this.nickname = nickname;
    }

    public static Buyer registerWithKakao(Long kakaoId, String nickname) {
        return new Buyer(RandomToken.generate(PUBLIC_ID_PREFIX), BuyerType.KAKAO, kakaoId, nickname);
    }

    public static Buyer registerForLoadTest(String nickname) {
        return new Buyer(RandomToken.generate(PUBLIC_ID_PREFIX), BuyerType.LOAD_TEST, null, nickname);
    }

    public boolean isLoadTest() {
        return type == BuyerType.LOAD_TEST;
    }

    public void refreshNickname(String nickname) {
        this.nickname = nickname;
    }
}
