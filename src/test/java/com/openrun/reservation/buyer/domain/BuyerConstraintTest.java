package com.openrun.reservation.buyer.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.openrun.reservation.TestcontainersConfiguration;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.annotation.Transactional;

@SpringBootTest
@Import(TestcontainersConfiguration.class)
@Transactional
class BuyerConstraintTest {

    @Autowired
    private BuyerRepository buyerRepository;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    @DisplayName("카카오 구매자는 카카오 ID와 함께, 측정용 구매자는 카카오 ID 없이 저장된다")
    void savesKakaoAndLoadTestBuyers() {
        Buyer kakao = buyerRepository.saveAndFlush(Buyer.registerWithKakao(1001L, "밤산책"));
        Buyer loadTest = buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자1"));

        assertThat(kakao.getType()).isEqualTo(BuyerType.KAKAO);
        assertThat(kakao.isLoadTest()).isFalse();
        assertThat(loadTest.getType()).isEqualTo(BuyerType.LOAD_TEST);
        assertThat(loadTest.getKakaoId()).isNull();
        assertThat(loadTest.isLoadTest()).isTrue();
    }

    @Test
    @DisplayName("측정용 구매자는 카카오 ID가 없으므로 여러 명을 저장할 수 있다")
    void allowsManyLoadTestBuyersWithoutKakaoId() {
        buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자1"));
        buyerRepository.saveAndFlush(Buyer.registerForLoadTest("측정구매자2"));

        assertThat(jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM buyer WHERE type = 'LOAD_TEST' AND kakao_id IS NULL", Integer.class))
                .isEqualTo(2);
    }

    @ParameterizedTest
    @CsvSource(value = {
            "KAKAO, NULL",
            "LOAD_TEST, 2001",
            "UNKNOWN, 2002"
    })
    @DisplayName("구매자 종류와 카카오 ID가 어긋나는 행은 DB가 거부한다")
    void rejectsTypeAndKakaoIdMismatch(String type, String kakaoId) {
        String kakaoIdValue = "NULL".equals(kakaoId) ? "NULL" : kakaoId;

        assertThatThrownBy(() -> jdbcTemplate.update("""
                INSERT INTO buyer (public_id, type, kakao_id, nickname, created_at, updated_at)
                VALUES ('b_constraint', '%s', %s, '제약', NOW(6), NOW(6))
                """.formatted(type, kakaoIdValue)))
                .isInstanceOf(DataAccessException.class)
                .hasMessageContaining("chk_buyer_type");
    }
}
