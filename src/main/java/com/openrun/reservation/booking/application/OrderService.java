package com.openrun.reservation.booking.application;

import com.openrun.reservation.booking.domain.CheckOnWriteSeatLock;
import com.openrun.reservation.booking.domain.EntrySequence;
import com.openrun.reservation.booking.domain.GeneralSeatLock;
import com.openrun.reservation.booking.domain.HoldRequest;
import com.openrun.reservation.booking.domain.HoldRequestRepository;
import com.openrun.reservation.booking.domain.HoldableSeatRange;
import com.openrun.reservation.booking.domain.Order;
import com.openrun.reservation.booking.domain.OrderEntryNumber;
import com.openrun.reservation.booking.domain.OrderEntryNumberRepository;
import com.openrun.reservation.booking.domain.OrderOwner;
import com.openrun.reservation.booking.domain.OrderRepository;
import com.openrun.reservation.booking.domain.OrderSeat;
import com.openrun.reservation.booking.domain.OrderSeatRepository;
import com.openrun.reservation.booking.domain.ReservedSeatLock;
import com.openrun.reservation.booking.domain.Seat;
import com.openrun.reservation.booking.domain.SeatRepository;
import com.openrun.reservation.booking.domain.Showtime;
import com.openrun.reservation.booking.domain.ShowtimeBuyerLock;
import com.openrun.reservation.booking.domain.ShowtimeRepository;
import com.openrun.reservation.common.web.ApiProblemException;
import java.time.Clock;
import java.time.Instant;
import java.util.HashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import java.util.stream.IntStream;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
public class OrderService {

    private final ShowtimeRepository showtimeRepository;
    private final SeatRepository seatRepository;
    private final OrderRepository orderRepository;
    private final OrderSeatRepository orderSeatRepository;
    private final ShowtimeBuyerLock showtimeBuyerLock;
    private final ReservedSeatLock reservedSeatLock;
    private final GeneralSeatLock generalSeatLock;
    private final OrderEntryNumberRepository orderEntryNumberRepository;
    private final EntrySequence entrySequence;
    private final HoldRequestRepository holdRequestRepository;
    private final OrderQueryService orderQueryService;
    private final Clock clock;

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Optional<HoldOutcome> hold(Long buyerId, UUID idempotencyKey, CreateOrderRequest request) {
        rejectInvalidSeatChoice(request);
        Instant now = clock.instant();
        String key = idempotencyKey.toString();
        Optional<HoldRequest> recorded = holdRequestRepository.findByBuyerIdAndIdempotencyKey(buyerId, key);
        if (recorded.isPresent()) {
            if (!recorded.get().isExpiredAt(now)) {
                return Optional.empty();
            }
            holdRequestRepository.delete(recorded.get());
            holdRequestRepository.flush();
        }

        Showtime showtime = showtimeRepository.findById(request.showtimeId())
                .orElseThrow(() -> new ShowtimeNotFoundException(request.showtimeId()));
        if (showtime.isGeneralAdmission() != request.choosesQuantity()) {
            throw ApiProblemException.badRequest(showtime.isGeneralAdmission()
                    ? "자유석 회차는 좌석 대신 수량(quantity)으로 선점합니다."
                    : "지정석 회차는 수량 대신 좌석(seatIds)으로 선점합니다.");
        }

        HoldRequest holdRequest = holdRequestRepository.saveAndFlush(HoldRequest.record(buyerId, key,
                request.showtimeId(), request.quantity(), request.seatIds(), request.buyerName(), now));
        try {
            Order order = holdSeats(buyerId, showtime, request, now);
            holdRequest.accept(order.getId());
            return Optional.of(HoldOutcome.accepted(
                    OrderResponse.of(order, request.requestedSeatCount(), List.of(), buyerId, now)));
        } catch (SeatHoldRejectedException rejection) {
            holdRequest.reject(rejection.getRejection().name(), rejection.getBody().getDetail(),
                    rejection.getSeatIds());
            return Optional.of(HoldOutcome.rejected(rejection));
        }
    }

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Optional<HoldOutcome> replayRecordedHold(Long buyerId, UUID idempotencyKey, CreateOrderRequest request) {
        Instant now = clock.instant();
        return holdRequestRepository.findByBuyerIdAndIdempotencyKey(buyerId, idempotencyKey.toString())
                .map(recorded -> replay(recorded, request, buyerId, now));
    }

    private HoldOutcome replay(HoldRequest recorded, CreateOrderRequest request, Long buyerId, Instant now) {
        if (!recorded.hasSameContent(request.showtimeId(), request.quantity(), request.seatIds(),
                request.buyerName())) {
            throw new IdempotencyKeyReusedException();
        }
        if (recorded.isRejected()) {
            return HoldOutcome.rejected(new SeatHoldRejectedException(
                    SeatHoldRejection.valueOf(recorded.getRejectionCode()), recorded.getRejectionDetail(),
                    recorded.rejectedSeatIds()));
        }
        Order order = orderRepository.findWithShowtimeById(recorded.getOrderId()).orElseThrow(OrderNotFoundException::new);
        return HoldOutcome.accepted(orderQueryService.responseOf(order, buyerId, now));
    }

    private Order holdSeats(Long buyerId, Showtime showtime, CreateOrderRequest request, Instant now) {
        if (!showtime.isSalesOpenAt(now)) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SALES_NOT_OPEN, "아직 판매가 시작되지 않았습니다.");
        }
        rejectIfSalesClosed(showtime, now);

        showtimeBuyerLock.acquire(showtime.getId(), buyerId);
        rejectIfSalesClosed(showtime, clock.instant());
        long activeSeats = orderSeatRepository.countActiveSeats(showtime.getId(), buyerId, now);
        if (activeSeats + request.requestedSeatCount() > showtime.getMaxSeatsPerUser()) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SEAT_LIMIT_EXCEEDED,
                    "1인 최대 좌석 수(" + showtime.getMaxSeatsPerUser() + "석)를 넘습니다.");
        }

        if (request.choosesQuantity() && generalSeatLock.equals(GeneralSeatLock.CONDITIONAL_UPDATE)) {
            return holdGeneralCheckingOnWrite(buyerId, showtime, request, now);
        }
        List<Seat> seats = request.choosesQuantity()
                ? seatRepository.findHoldableGeneralSeatsForUpdate(showtime.getId(), now, request.quantity())
                : reservedSeatLock.lock(request.seatIds());
        rejectIfSalesClosed(showtime, clock.instant());
        if (request.choosesQuantity()) {
            rejectShortGeneralSeats(seats.size(), request.quantity());
        } else {
            rejectSeatsOutsideShowtime(showtime, request.seatIds(), seats);
            rejectUnavailableSeats(seats, now);
            if (reservedSeatLock instanceof CheckOnWriteSeatLock seatLock) {
                return holdCheckingOnWrite(seatLock, buyerId, showtime, request, seats, now);
            }
        }
        List<Order> previousOrders = lockOrders(previousOrderIds(seats, now));
        rejectIfSalesClosed(showtime, clock.instant());
        previousOrders.forEach(Order::expire);

        Order order = orderRepository.save(Order.hold(showtime, buyerId, request.buyerName(), now));
        seats.forEach(seat -> seat.hold(order, now));
        orderSeatRepository.saveAll(seats.stream().map(seat -> OrderSeat.of(order, seat)).toList());
        return order;
    }

    // 좌석은 저장한 주문을 가리켜야 선점 상태가 되므로(chk_seat_state) 겹친 것을 알았을 때는 주문이 이미 있다.
    // 거절하면 그 주문이 함께 커밋되므로 전부 되돌리고 다시 처리한다.
    // 주문 좌석을 먼저 넣으면 외래 키 확인이 좌석에 공유 잠금을 걸어 교착이 나므로 좌석을 바꾼 뒤에 넣는다
    private Order holdCheckingOnWrite(CheckOnWriteSeatLock seatLock, Long buyerId, Showtime showtime,
            CreateOrderRequest request, List<Seat> seats, Instant now) {
        Order order = orderRepository.save(Order.hold(showtime, buyerId, request.buyerName(), now));
        for (Seat seat : seats) {
            if (!seatLock.hold(seat, order, now)) {
                throw new HoldRestartException("좌석을 읽은 뒤 다른 요청이 먼저 바꿨다: " + seat.getId());
            }
        }
        restartIfSalesClosed(showtime);
        // seats에는 UPDATE 전에 읽은 상태가 남아 있어, 기한이 지난 이전 주문을 그대로 찾을 수 있다
        return completeHoldCheckedOnWrite(showtime, order, seats, previousOrderIds(seats, now));
    }

    // 어느 좌석을 잡을지는 UPDATE가 정하고, 센 뒤에 다른 요청이 먼저 잡아 모자라면 위와 같이 되돌리고 다시 처리한다
    private Order holdGeneralCheckingOnWrite(Long buyerId, Showtime showtime, CreateOrderRequest request, Instant now) {
        HoldableSeatRange holdable = seatRepository.findHoldableGeneralSeatRange(showtime.getId(), now);
        rejectShortGeneralSeats(holdable.count(), request.quantity());

        Order order = orderRepository.save(Order.hold(showtime, buyerId, request.buyerName(), now));
        int held = seatRepository.holdGeneralSeats(showtime.getId(), holdable.firstId(), holdable.lastId(),
                order.getId(), order.getHeldUntil(), now, request.quantity());
        if (held < request.quantity()) {
            throw new HoldRestartException("자유석을 센 뒤 다른 요청이 먼저 잡았다: " + showtime.getId());
        }
        restartIfSalesClosed(showtime);
        List<Seat> seats = seatRepository.findByCurrentOrderIdOrderByIdAsc(order.getId());
        // 좌석은 이미 새 주문을 가리키므로, 기한이 지난 이전 주문은 주문 좌석에서 찾는다
        List<Long> previousOrderIds = orderSeatRepository.findHoldExpiredOrderIdsBySeatIds(
                seats.stream().map(Seat::getId).toList(), now);
        return completeHoldCheckedOnWrite(showtime, order, seats, previousOrderIds);
    }

    private Order completeHoldCheckedOnWrite(Showtime showtime, Order order, List<Seat> seats,
            List<Long> previousOrderIds) {
        List<Order> previousOrders = lockOrders(previousOrderIds);
        restartIfSalesClosed(showtime);
        previousOrders.forEach(Order::expire);
        orderSeatRepository.saveAll(seats.stream().map(seat -> OrderSeat.of(order, seat)).toList());
        return order;
    }

    private void restartIfSalesClosed(Showtime showtime) {
        if (showtime.isSalesClosedAt(clock.instant())) {
            throw new HoldRestartException("좌석이나 이전 주문을 기다리는 사이 판매가 끝났다: " + showtime.getId());
        }
    }

    private void rejectIfSalesClosed(Showtime showtime, Instant at) {
        if (showtime.isSalesClosedAt(at)) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SALES_CLOSED, "판매가 끝났습니다.");
        }
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public OrderResponse confirm(Long buyerId, String token) {
        LockedOrder locked = lockOwnOrder(buyerId, token);
        Order order = locked.order();
        List<Seat> seats = locked.seats();
        Long orderId = order.getId();
        Instant now = clock.instant();

        if (!order.isConfirmed()) {
            if (order.isCancelled()) {
                throw new OrderRejectedException(OrderRejection.ORDER_CANCELLED, "취소한 주문은 확정할 수 없습니다.");
            }
            rejectIfNotConfirmable(order, now);
            if (order.getShowtime().isGeneralAdmission()) {
                List<OrderEntryNumber> entryNumbers = reserveEntryNumbers(order, seats.size());
                now = clock.instant();
                rejectIfNotConfirmable(order, now);
                orderEntryNumberRepository.saveAll(entryNumbers);
            }
            order.confirm(now);
            seats.forEach(seat -> seat.confirm(order));
        }
        return OrderResponse.of(order, seats.size(), orderEntryNumberRepository.findEntryNumbersByOrderId(orderId),
                buyerId, now);
    }

    private void rejectIfNotConfirmable(Order order, Instant at) {
        if (!order.isConfirmableAt(at)) {
            throw new OrderRejectedException(OrderRejection.ORDER_EXPIRED, "선점 기한이 지난 주문입니다.");
        }
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public OrderResponse cancel(Long buyerId, String token) {
        LockedOrder locked = lockOwnOrder(buyerId, token);
        Order order = locked.order();
        Instant now = clock.instant();

        if (!order.isCancelled()) {
            if (order.isConfirmed()) {
                throw new OrderRejectedException(OrderRejection.ORDER_CONFIRMED, "이미 확정한 주문은 취소할 수 없습니다.");
            }
            if (!order.isCancellableAt(now)) {
                throw new OrderRejectedException(OrderRejection.ORDER_EXPIRED, "선점 기한이 지난 주문입니다.");
            }
            order.cancel(now);
            locked.seats().forEach(seat -> seat.release(order));
        }
        return OrderResponse.of(order, locked.seats().size(), List.of(), buyerId, now);
    }

    private LockedOrder lockOwnOrder(Long buyerId, String token) {
        OrderOwner owner = orderRepository.findOwnerByToken(token)
                .filter(found -> found.buyerId().equals(buyerId))
                .orElseThrow(OrderNotFoundException::new);
        showtimeBuyerLock.acquire(owner.showtimeId(), owner.buyerId());
        List<Seat> seats = seatRepository.findAllByIdForUpdate(
                orderSeatRepository.findSeatIdsByOrderId(owner.orderId()));
        Order order = orderRepository.findByIdForUpdate(owner.orderId()).orElseThrow(OrderNotFoundException::new);
        return new LockedOrder(order, seats);
    }

    private record LockedOrder(Order order, List<Seat> seats) {
    }

    private List<OrderEntryNumber> reserveEntryNumbers(Order order, int quantity) {
        int first = entrySequence.reserve(order.getShowtime().getId(), quantity);
        return IntStream.range(first, first + quantity)
                .mapToObj(number -> OrderEntryNumber.of(order, number))
                .toList();
    }

    private void rejectInvalidSeatChoice(CreateOrderRequest request) {
        List<Long> seatIds = request.seatIds();
        if ((seatIds == null) == (request.quantity() == null)) {
            throw ApiProblemException.badRequest("좌석(seatIds)과 수량(quantity) 가운데 하나만 보내야 합니다.");
        }
        if (seatIds != null && (seatIds.isEmpty() || new HashSet<>(seatIds).size() != seatIds.size())) {
            throw ApiProblemException.badRequest("좌석 목록이 비었거나 같은 좌석이 두 번 있습니다.");
        }
    }

    private void rejectShortGeneralSeats(long holdable, int quantity) {
        if (holdable < quantity) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SEAT_NOT_AVAILABLE, "남은 좌석이 요청한 수량보다 적습니다.");
        }
    }

    private void rejectSeatsOutsideShowtime(Showtime showtime, List<Long> seatIds, List<Seat> seats) {
        Set<Long> inShowtime = new HashSet<>();
        for (Seat seat : seats) {
            if (seat.getShowtime().getId().equals(showtime.getId())) {
                inShowtime.add(seat.getId());
            }
        }
        List<Long> outside = seatIds.stream().filter(id -> !inShowtime.contains(id)).sorted().toList();
        if (!outside.isEmpty()) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SEAT_NOT_IN_SHOWTIME,
                    "이 회차에 없는 좌석이 있습니다.", outside);
        }
    }

    private void rejectUnavailableSeats(List<Seat> seats, Instant now) {
        List<Long> unavailable = seats.stream().filter(seat -> !seat.isAvailableAt(now)).map(Seat::getId).toList();
        if (!unavailable.isEmpty()) {
            throw new SeatHoldRejectedException(SeatHoldRejection.SEAT_NOT_AVAILABLE,
                    "선점할 수 없는 좌석이 있습니다.", unavailable);
        }
    }

    private List<Long> previousOrderIds(List<Seat> seats, Instant now) {
        return seats.stream()
                .filter(seat -> seat.isHoldExpiredAt(now))
                .map(seat -> seat.getCurrentOrder().getId())
                .distinct()
                .toList();
    }

    private List<Order> lockOrders(List<Long> orderIds) {
        return orderIds.isEmpty() ? List.of() : orderRepository.findAllByIdForUpdate(orderIds);
    }
}
