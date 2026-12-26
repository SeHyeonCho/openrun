package com.openrun.reservation.buyer.application;

import com.openrun.reservation.buyer.domain.Buyer;
import com.openrun.reservation.buyer.domain.BuyerRepository;
import com.openrun.reservation.buyer.domain.BuyerType;
import com.openrun.reservation.common.token.RandomToken;
import com.openrun.reservation.common.web.ApiProblemException;
import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Locale;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Profile("loadtest")
@RequiredArgsConstructor
public class LoadTestBuyerService {

    private static final String PUBLIC_ID_PREFIX = "b_";
    private static final int PUBLIC_ID_RANDOM_LENGTH = 16;
    private static final String NICKNAME_PREFIX = "측정구매자";
    private static final int BATCH_SIZE = 1_000;

    private final BuyerRepository buyerRepository;
    private final JdbcTemplate jdbcTemplate;
    private final NamedParameterJdbcTemplate namedJdbcTemplate;
    private final Clock clock;

    @Transactional(readOnly = true)
    public LoginBuyer login(String publicId) {
        return buyerRepository.findByPublicId(publicId)
                .filter(Buyer::isLoadTest)
                .map(LoginBuyer::of)
                .orElseThrow(() -> new ApiProblemException(HttpStatus.NOT_FOUND, "LOAD_TEST_BUYER_NOT_FOUND",
                        "측정용 구매자가 없다"));
    }

    @Transactional
    public List<String> replaceBuyers(int count, Collection<Long> keptBuyerIds) {
        if (keptBuyerIds.isEmpty()) {
            jdbcTemplate.update("DELETE FROM buyer WHERE type = ?", BuyerType.LOAD_TEST.name());
        } else {
            namedJdbcTemplate.update("DELETE FROM buyer WHERE type = :type AND id NOT IN (:kept)",
                    new MapSqlParameterSource("type", BuyerType.LOAD_TEST.name()).addValue("kept", keptBuyerIds));
        }
        LocalDateTime now = LocalDateTime.ofInstant(clock.instant(), ZoneOffset.UTC);
        // k6는 측정 데이터를 세션마다 복사한다. 세션이 구매자 목록 없이 자기 ID를 만들 수 있게 같은 앞부분에 번호를 이어 붙인다
        String numberedIdPrefix = RandomToken.generate(PUBLIC_ID_PREFIX)
                .substring(0, PUBLIC_ID_PREFIX.length() + PUBLIC_ID_RANDOM_LENGTH);
        List<String> publicIds = new ArrayList<>(count);
        List<Object[]> rows = new ArrayList<>(count);
        for (int number = 1; number <= count; number++) {
            String publicId = numberedIdPrefix + String.format(Locale.ROOT, "%06d", number);
            publicIds.add(publicId);
            rows.add(new Object[]{publicId, BuyerType.LOAD_TEST.name(), NICKNAME_PREFIX + number, now, now});
        }
        for (int from = 0; from < rows.size(); from += BATCH_SIZE) {
            jdbcTemplate.batchUpdate("""
                    INSERT INTO buyer (public_id, type, kakao_id, nickname, created_at, updated_at)
                    VALUES (?, ?, NULL, ?, ?, ?)
                    """, rows.subList(from, Math.min(from + BATCH_SIZE, rows.size())));
        }
        return publicIds;
    }
}
