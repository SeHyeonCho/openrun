package com.openrun.reservation.booking.application;

import org.springframework.dao.CannotAcquireLockException;

// 선점을 되돌리고 새 트랜잭션에서 처음부터 다시 처리하라는 뜻이다(HoldService).
// 다시 처리해도 끝나지 않으면 잠금 대기 초과와 같은 503으로 답하도록 잠금 예외를 잇는다
class HoldRestartException extends CannotAcquireLockException {

    HoldRestartException(String message) {
        super(message);
    }
}
