package com.openrun.reservation.buyer.application;

import com.openrun.reservation.buyer.domain.Buyer;
import com.openrun.reservation.buyer.domain.BuyerRepository;
import com.openrun.reservation.common.web.ApiProblemException;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@Profile("loadtest")
@RequiredArgsConstructor
public class LoadTestBuyerService {

    private final BuyerRepository buyerRepository;

    @Transactional(readOnly = true)
    public LoginBuyer login(String publicId) {
        return buyerRepository.findByPublicId(publicId)
                .filter(Buyer::isLoadTest)
                .map(LoginBuyer::of)
                .orElseThrow(() -> new ApiProblemException(HttpStatus.NOT_FOUND, "LOAD_TEST_BUYER_NOT_FOUND",
                        "측정용 구매자가 없다"));
    }
}
