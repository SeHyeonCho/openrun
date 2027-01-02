// 부하 측정 명세(docs/perf/load-test.md) 2.3절의 구간과 2.4절의 한 세션 흐름을 따르는 k6 스크립트.
// perf/run.py가 앱을 띄운 뒤 환경변수로 시나리오 값을 넘겨 실행한다.
import http from 'k6/http';
import { sleep } from 'k6';
import exec from 'k6/execution';
import { Counter } from 'k6/metrics';

const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8080';
const LOADTEST_TOKEN = __ENV.LOADTEST_TOKEN;
const LOADTEST_TOKEN_HEADER = 'X-Loadtest-Token';
const SEAT_TYPE = __ENV.SEAT_TYPE;
const ROWS = Number(__ENV.ROWS || 0);
const COLUMNS = Number(__ENV.COLUMNS || 0);
const SEATS = Number(__ENV.SEATS || 0);
const BUYERS = Number(__ENV.BUYERS);
const SESSIONS = Number(__ENV.SESSIONS);
const RUSH_SECONDS = Number(__ENV.RUSH_SECONDS);

// 준비 구간은 2분이다(2.3절). 앞 1분에는 k6가 세션을 모두 띄우느라 멈출 수 있어 요청을 보내지 않고, 뒤 1분에 서버를 데우고 로그인한다
const SETTLE_SECONDS = 60;
const WARMUP_SECONDS = 60;
const PREPARE_SECONDS = SETTLE_SECONDS + WARMUP_SECONDS;
const AFTER_SECONDS = 180;
const GRACEFUL_STOP_SECONDS = 30;
// 로그인 첫 시도는 러시 10초 전까지 나눠 시작하고, 실패한 로그인도 이때까지만 다시 시작한다(2.4절)
const LAST_LOGIN_START_BEFORE_RUSH_SECONDS = 10;
const LOGIN_WINDOW_SECONDS = WARMUP_SECONDS - LAST_LOGIN_START_BEFORE_RUSH_SECONDS;
const LATE_ARRIVAL_MS = 1000;
const REFRESH_MS = 3000;
const REQUEST_TIMEOUT = '10s';
const BUYER_NAME = '측정구매자';

const KINDS = ['login', 'warmup', 'entry_me', 'entry_performance', 'entry_seats', 'entry_availability', 'refresh',
    'hold', 'reread', 'order', 'confirm', 'cancel', 'poll'];
const READ_KINDS = new Set(['entry_me', 'entry_performance', 'entry_seats', 'entry_availability', 'refresh',
    'reread', 'order', 'poll']);
const HOLD_REJECTIONS = new Set(['SEAT_NOT_AVAILABLE', 'SEAT_LIMIT_EXCEEDED']);

const failedRequests = new Counter('failed_requests');
const unexpectedResponses = new Counter('unexpected_responses');
const holdResults = new Counter('hold_results');
const sentRequests = new Counter('sent_requests');
const sessionSteps = new Counter('session_steps');
const lateArrivals = new Counter('late_arrivals');
const lateLogins = new Counter('late_logins');
const loginRetries = new Counter('login_retries');

// k6는 이 파일의 함수 밖 코드를 세션마다 한 번씩 실행하고, 옵션은 첫 실행(__VU가 0)에서만 읽는다.
// 그때만 만들어, 결과 요약용 설정 100여 개가 세션마다 메모리에 남지 않게 한다
export const options = __VU === 0 ? buildOptions() : {};

function buildOptions() {
    const thresholds = { late_arrivals: ['count>=0'], late_logins: ['count>=0'], login_retries: ['count>=0'] };
    for (const kind of KINDS) {
        thresholds[`http_req_duration{kind:${kind}}`] = ['max>=0'];
        thresholds[`failed_requests{kind:${kind}}`] = ['count>=0'];
        for (const reason of ['5xx', 'no_response']) {
            thresholds[`failed_requests{kind:${kind},reason:${reason}}`] = ['count>=0'];
        }
        for (const phase of ['rush', 'after']) {
            thresholds[`sent_requests{phase:${phase},kind:${kind}}`] = ['count>=0'];
        }
    }
    for (const phase of ['rush', 'after']) {
        for (const status of ['201', '409']) {
            thresholds[`http_req_duration{kind:hold,phase:${phase},status:${status}}`] = ['max>=0'];
        }
    }
    for (const phase of ['warmup', 'rush', 'after']) {
        for (const group of ['warmup', 'read', 'hold', 'write', 'login']) {
            thresholds[`sent_requests{phase:${phase},group:${group}}`] = ['count>=0'];
        }
    }
    for (const result of ['201', 'SEAT_NOT_AVAILABLE', 'SEAT_LIMIT_EXCEEDED', 'failed', 'unexpected']) {
        thresholds[`hold_results{result:${result}}`] = ['count>=0'];
    }
    for (const step of ['login_failed', 'arrived', 'left_entry_failed', 'no_hold', 'hold_success', 'stopped', 'waiting', 'left_waiting',
        'confirm', 'cancel', 'abandon', 'left_after_failure', 'left_at_measure_end']) {
        thresholds[`session_steps{step:${step}}`] = ['count>=0'];
    }

    return {
        // 세션이 끝나면 그 세션의 연결을 닫는다. 떠난 구매자의 연결이 서버의 연결 수를 차지하지 않게 한다(2.4절)
        noVUConnectionReuse: true,
        setupTimeout: '180s',
        summaryTrendStats: ['count', 'min', 'med', 'p(95)', 'p(99)', 'max'],
        thresholds,
        scenarios: {
            warmup: {
                executor: 'constant-arrival-rate',
                exec: 'warmup',
                startTime: `${SETTLE_SECONDS}s`,
                rate: 1,
                timeUnit: '1s',
                duration: `${WARMUP_SECONDS}s`,
                preAllocatedVUs: 5,
                maxVUs: 20,
                gracefulStop: '10s',
            },
            session: {
                executor: 'per-vu-iterations',
                exec: 'session',
                vus: SESSIONS,
                iterations: 1,
                maxDuration: `${PREPARE_SECONDS + RUSH_SECONDS + AFTER_SECONDS}s`,
                gracefulStop: `${GRACEFUL_STOP_SECONDS}s`,
            },
        },
    };
}

export function setup() {
    if (!LOADTEST_TOKEN) {
        exec.test.abort('LOADTEST_TOKEN이 없다. perf/run.py로 실행하거나 앱과 같은 접근 키를 넘긴다');
    }
    const jar = new http.CookieJar();
    http.get(`${BASE_URL}/api/me`, { jar, tags: { kind: 'setup' } });
    const setupStartedAt = Date.now();
    const salesOpenAt = new Date(setupStartedAt + (PREPARE_SECONDS - 1) * 1000);
    const salesCloseAt = new Date(setupStartedAt + 60 * 60 * 1000);
    const request = { seatType: SEAT_TYPE, buyers: BUYERS, salesOpenAt, salesCloseAt };
    if (SEAT_TYPE === 'RESERVED') {
        request.rows = ROWS;
        request.columns = COLUMNS;
    } else {
        request.seats = SEATS;
    }
    const res = http.post(`${BASE_URL}/api/loadtest/dataset`, JSON.stringify(request), {
        jar,
        timeout: '120s',
        headers: { 'Content-Type': 'application/json', 'X-XSRF-TOKEN': xsrfToken(jar), [LOADTEST_TOKEN_HEADER]: LOADTEST_TOKEN },
        redirects: 0,
        tags: { kind: 'setup' },
    });
    // 키를 담은 요청의 응답 본문은 받은 쪽이 키를 되돌려 줄 수 있어, 실패 메시지와 요약(setup_data)에 그대로 남기지 않는다
    const dataset = res.status === 200 ? datasetOf(res) : null;
    if (!dataset) {
        const reason = res.status === 200 ? '응답이 측정 데이터 모양(양의 정수 ID, 번호가 이어지는 구매자 ID 목록)이 아니다' : '원인은 앱 로그(app.log)에서 본다';
        exec.test.abort(`측정 데이터 준비 실패: ${res.status}. ${reason}`);
    }
    const startedAt = Date.now();
    return {
        dataset,
        salesOpenAt: salesOpenAt.toISOString(),
        rushStart: startedAt + PREPARE_SECONDS * 1000,
        rushEnd: startedAt + (PREPARE_SECONDS + RUSH_SECONDS) * 1000,
        measureEnd: startedAt + (PREPARE_SECONDS + RUSH_SECONDS + AFTER_SECONDS) * 1000,
    };
}

export function warmup(data) {
    send({ data, jar: new http.CookieJar() }, 'warmup', 'GET', `/api/performances/${data.dataset.warmupPerformanceId}`);
}

export function session(data) {
    const index = exec.scenario.iterationInTest;
    const buyerId = buyerOf(index, data.dataset);
    const ctx = { data, jar: new http.CookieJar(), buyerId };
    const warmupStart = data.rushStart - WARMUP_SECONDS * 1000;
    sleepUntil(ctx, warmupStart + (index / SESSIONS) * LOGIN_WINDOW_SECONDS * 1000);
    const loggedIn = loginWithRetry(ctx);
    if (Date.now() >= data.rushStart) {
        lateLogins.add(1);
    }
    if (loggedIn !== 'ok') {
        step('login_failed');
        return;
    }
    const arrivalAt = data.rushStart + (index * RUSH_SECONDS * 1000) / SESSIONS;
    if (!sleepUntil(ctx, arrivalAt)) {
        step('left_at_measure_end');
        return;
    }
    if (Date.now() - arrivalAt > LATE_ARRIVAL_MS) {
        lateArrivals.add(1);
    }
    step('arrived');
    const arrivedAt = Date.now();
    const left = enter(ctx);
    if (left) {
        step(left);
        return;
    }
    ctx.nextRefresh = arrivedAt + REFRESH_MS;
    const desired = Math.random() < 0.59 ? 1 : 2;

    if (Math.random() >= 0.9) {
        refreshUntil(ctx, data.rushEnd);
        step('no_hold');
        return;
    }
    refreshUntil(ctx, arrivedAt + 1000 + Math.random() * 2000);
    const outcome = holdWithOneRetry(ctx, desired);
    if (outcome.kind === 'success') {
        afterHold(ctx, outcome.token);
    } else if (outcome.kind === 'stopped') {
        waitForCancellations(ctx, desired);
    } else if (outcome.kind === 'measure_end') {
        step('left_at_measure_end');
    } else {
        step('left_after_failure');
    }
}

// 입장 조회 3건을 차례로 보낸다. 모두 성공하면 null을, 하나라도 실패하면 세션이 떠나는 단계를 돌려준다
function enter(ctx) {
    const results = [
        send(ctx, 'entry_me', 'GET', '/api/me'),
        send(ctx, 'entry_performance', 'GET', `/api/performances/${ctx.data.dataset.performanceId}`),
        readSeats(ctx, SEAT_TYPE === 'RESERVED' ? 'entry_seats' : 'entry_availability'),
    ];
    if (results.every((result) => result.ok)) {
        return null;
    }
    return results.some((result) => !result.ok && !result.stopped) ? 'left_entry_failed' : 'left_at_measure_end';
}

function buyerOf(index, dataset) {
    const owner = Math.floor((index * dataset.buyers) / SESSIONS);
    const firstOfOwner = index === 0 || owner !== Math.floor(((index - 1) * dataset.buyers) / SESSIONS);
    return buyerIdAt(dataset, firstOfOwner ? owner : Math.floor(Math.random() * dataset.buyers));
}

function buyerIdAt(dataset, position) {
    return dataset.buyerIdPrefix + String(position + 1).padStart(BUYER_NUMBER_DIGITS, '0');
}

function holdWithOneRetry(ctx, desired) {
    const first = hold(ctx, desired);
    if (first.kind !== 'rejected' || first.code !== 'SEAT_NOT_AVAILABLE') {
        return first.kind === 'rejected' || first.kind === 'zero' ? { kind: 'stopped' } : first;
    }
    const reread = readSeats(ctx, 'reread');
    if (!reread.ok) {
        return { kind: reread.stopped ? 'measure_end' : 'failed' };
    }
    const second = hold(ctx, desired);
    if (second.kind === 'rejected' || second.kind === 'zero') {
        return { kind: 'stopped' };
    }
    return second;
}

function hold(ctx, desired) {
    const body = holdBody(ctx, desired);
    if (body === null) {
        return { kind: 'zero' };
    }
    const result = send(ctx, 'hold', 'POST', '/api/orders', JSON.stringify(body), {
        'Idempotency-Key': crypto.randomUUID(),
        'Expected-Buyer-Id': ctx.buyerId,
    });
    if (result.stopped) {
        return { kind: 'measure_end' };
    }
    if (result.failed || result.unexpected) {
        return { kind: 'failed' };
    }
    if (result.res.status === 201) {
        return { kind: 'success', token: result.res.json('token') };
    }
    return { kind: 'rejected', code: result.code };
}

function holdBody(ctx, desired) {
    const showtimeId = ctx.data.dataset.showtimeId;
    if (SEAT_TYPE === 'RESERVED') {
        const count = Math.min(desired, ctx.availableSeatIds.length);
        if (count === 0) {
            return null;
        }
        return { showtimeId, seatIds: pick(ctx.availableSeatIds, count), buyerName: BUYER_NAME };
    }
    const { remaining, maxSeatsPerBuyer, ownedCount } = ctx.availability;
    const purchasable = Math.min(remaining, maxSeatsPerBuyer - ownedCount);
    const count = Math.min(desired, purchasable);
    if (count <= 0) {
        return null;
    }
    return { showtimeId, quantity: count, buyerName: BUYER_NAME };
}

function afterHold(ctx, token) {
    step('hold_success');
    const order = send(ctx, 'order', 'GET', `/api/orders/${token}`);
    if (!order.ok) {
        step(order.stopped ? 'left_at_measure_end' : 'left_after_failure');
        return;
    }
    if (!sleepUntil(ctx, Date.now() + 30000 + Math.random() * 60000)) {
        step('left_at_measure_end');
        return;
    }
    // 서버가 쉬던 연결을 닫는 순간과 겹친 요청은 응답 없이 끊긴다. k6가 쓰는 Go net/http는 GET이나 이 머리글이 있는 요청이면
    // 그때 새 연결로 다시 보낸다(2.4절). 서버는 이 머리글을 읽지 않는다
    const resendable = { 'X-Idempotency-Key': token };
    const choice = Math.random();
    if (choice < 0.9) {
        const result = send(ctx, 'confirm', 'POST', `/api/orders/${token}/confirm`, null, resendable);
        step(result.stopped ? 'left_at_measure_end' : 'confirm');
    } else if (choice < 0.95) {
        const result = send(ctx, 'cancel', 'POST', `/api/orders/${token}/cancel`, null, resendable);
        step(result.stopped ? 'left_at_measure_end' : 'cancel');
    } else {
        step('abandon');
    }
}

function waitForCancellations(ctx, desired) {
    step('stopped');
    if (Math.random() >= 0.3) {
        return;
    }
    step('waiting');
    if (!sleepUntil(ctx, ctx.data.rushEnd)) {
        step('left_at_measure_end');
        return;
    }
    // 기다리던 세션이 모두 같은 순간에 조회하지 않게 첫 조회를 한 주기 안에서 흩는다
    let nextPoll = Date.now() + Math.random() * REFRESH_MS;
    while (sleepUntil(ctx, nextPoll)) {
        nextPoll += REFRESH_MS;
        const poll = readSeats(ctx, 'poll');
        if (poll.stopped) {
            break;
        }
        if (!poll.ok || holdBody(ctx, desired) === null) {
            continue;
        }
        const outcome = hold(ctx, desired);
        if (outcome.kind === 'success') {
            afterHold(ctx, outcome.token);
            return;
        }
        if (outcome.kind === 'failed') {
            step('left_after_failure');
            return;
        }
    }
    step('left_waiting');
}

function refreshUntil(ctx, until) {
    while (ctx.nextRefresh <= until && Date.now() < ctx.data.measureEnd) {
        sleepUntil(ctx, ctx.nextRefresh);
        ctx.nextRefresh += REFRESH_MS;
        send(ctx, 'refresh', 'GET', `/api/performances/${ctx.data.dataset.performanceId}`);
    }
    sleepUntil(ctx, until);
}

// 좌석을 읽고 고르는 데 필요한 값만 세션에 남긴다. 지정석은 비어 보이는 좌석의 ID뿐이다. 세션 8,333개가 저마다 좌석 500개의
// 목록과 응답을 떠날 때까지 들고 있으면 k6 메모리가 커져, 같은 장비에서 도는 앱과 MySQL까지 느려진다(6.4절)
function readSeats(ctx, kind) {
    const showtimeId = ctx.data.dataset.showtimeId;
    const reserved = SEAT_TYPE === 'RESERVED';
    const result = send(ctx, kind, 'GET', `/api/showtimes/${showtimeId}/${reserved ? 'seats' : 'availability'}`);
    if (result.ok && reserved) {
        ctx.availableSeatIds = result.res.json('seats.#(status=="AVAILABLE")#.seatId');
    } else if (result.ok) {
        ctx.availability = result.res.json();
    }
    return { ok: result.ok, stopped: result.stopped };
}

// 로그인은 재려는 부하가 아니라 준비 작업이라, 연결이 끊기거나 응답이 없거나 5xx를 받으면 1~3초 뒤 처음부터 다시 한다.
// 다시 보내도 같은 답을 받을 실패(4xx)는 다시 하지 않는다
function loginWithRetry(ctx) {
    const retryUntil = ctx.data.rushStart - LAST_LOGIN_START_BEFORE_RUSH_SECONDS * 1000;
    let result = login(ctx);
    while (result === 'failed') {
        const retryAt = Date.now() + 1000 + Math.random() * 2000;
        if (retryAt > retryUntil) {
            return result;
        }
        sleepUntil(ctx, retryAt);
        // k6가 멈췄다 풀리면 정한 시각보다 늦게 깬다. 그때 기한이 지났으면 다시 시작하지 않는다
        if (Date.now() > retryUntil) {
            return result;
        }
        loginRetries.add(1);
        result = login(ctx);
    }
    return result;
}

// 로그인해 두고 판매를 기다리는 구매자는 연결을 쥐고 있지 않으므로(2.4절), 로그인 응답을 받으면 연결을 닫는다
function login(ctx) {
    const page = sendLogin(ctx, 'GET', '/api/me');
    if (page.failed) {
        return 'failed';
    }
    const result = sendLogin(ctx, 'POST', '/api/loadtest/login', JSON.stringify({ buyerId: ctx.buyerId }),
        { [LOADTEST_TOKEN_HEADER]: LOADTEST_TOKEN, Connection: 'close' }, { redirects: 0 });
    if (result.failed) {
        return 'failed';
    }
    return result.ok ? 'ok' : 'rejected';
}

// 러시가 시작된 뒤에는 로그인 요청을 보내지 않고 실패로 끝낸다. 늦은 로그인이 재려는 러시 부하에 섞이지 않게 하려는 것이다
function sendLogin(ctx, method, path, ...rest) {
    return Date.now() >= ctx.data.rushStart ? { failed: true, ok: false } : send(ctx, 'login', method, path, ...rest);
}

// 접근 키를 담은 요청은 extraParams로 redirects: 0을 넘겨, 다른 출처로 리다이렉트될 때 키가 따라가지 않게 한다
function send(ctx, kind, method, path, body = null, extraHeaders = {}, extraParams = {}) {
    if (Date.now() >= ctx.data.measureEnd) {
        return { stopped: true, ok: false };
    }
    const now = Date.now();
    const phase = now < ctx.data.rushStart ? 'warmup' : now < ctx.data.rushEnd ? 'rush' : 'after';
    sentRequests.add(1, { phase, group: groupOf(kind), kind });
    const headers = Object.assign({}, extraHeaders);
    if (method !== 'GET') {
        headers['Content-Type'] = 'application/json';
        headers['X-XSRF-TOKEN'] = xsrfToken(ctx.jar);
    }
    const res = http.request(method, `${BASE_URL}${path}`, body, Object.assign({
        jar: ctx.jar,
        headers,
        timeout: REQUEST_TIMEOUT,
        tags: { kind, phase },
        responseCallback: http.expectedStatuses({ min: 200, max: 499 }),
    }, extraParams));
    const failed = res.status === 0 || res.status >= 500;
    // 키를 담은 요청의 응답 본문은 읽지 않는다(받은 쪽이 키를 되돌려 주면 지표 태그로 원시 기록에 남는다)
    const code = LOADTEST_TOKEN_HEADER in extraHeaders ? null : problemCode(res);
    const unexpected = !failed && !isExpected(kind, res.status, code);
    if (failed) {
        failedRequests.add(1, { kind, reason: res.status === 0 ? 'no_response' : '5xx' });
    }
    if (unexpected) {
        unexpectedResponses.add(1, { kind, status: String(res.status), code: code || '' });
    }
    if (kind === 'hold') {
        holdResults.add(1, { result: failed ? 'failed' : unexpected ? 'unexpected' : res.status === 201 ? '201' : code });
    }
    return { res, code, failed, unexpected, ok: !failed && !unexpected && res.status < 300 };
}

function isExpected(kind, status, code) {
    if (kind === 'hold') {
        return status === 201 || (status === 409 && HOLD_REJECTIONS.has(code));
    }
    if (kind === 'confirm' || kind === 'cancel') {
        return (status >= 200 && status < 300) || (status === 409 && code === 'ORDER_EXPIRED');
    }
    if (kind === 'login' && status === 401) {
        return true;
    }
    if (kind === 'entry_me') {
        return status === 200;
    }
    return status >= 200 && status < 300;
}

function groupOf(kind) {
    if (kind === 'warmup') {
        return 'warmup';
    }
    if (kind === 'hold') {
        return 'hold';
    }
    if (kind === 'login') {
        return 'login';
    }
    return READ_KINDS.has(kind) ? 'read' : 'write';
}

// 측정용 구매자 ID는 측정 데이터마다 다른 앞부분에 1부터 시작하는 여섯 자리 번호를 붙인 값이다(LoadTestBuyerService).
// k6는 setup()이 돌려준 값을 세션마다 복사하므로, 구매자 목록 대신 앞부분과 구매자 수만 넘기고 세션이 자기 ID를 만든다
const BUYER_ID_PREFIX = /^b_[A-Za-z0-9_-]{16}$/;
const BUYER_NUMBER_DIGITS = 6;

// 측정에 쓰는 값만, 앱이 만드는 모양(양의 정수, 번호가 이어지는 구매자 ID)일 때만 꺼낸다. 모양이 다르면 null이다
function datasetOf(res) {
    let body;
    try {
        body = JSON.parse(res.body);
    } catch (e) {
        return null;
    }
    const ids = ['performanceId', 'showtimeId', 'warmupPerformanceId'];
    if (!body || ids.some((key) => !Number.isSafeInteger(body[key]) || body[key] <= 0)
        || !Array.isArray(body.buyerIds) || typeof body.buyerIds[0] !== 'string') {
        return null;
    }
    const dataset = { performanceId: body.performanceId, showtimeId: body.showtimeId,
        warmupPerformanceId: body.warmupPerformanceId,
        buyerIdPrefix: body.buyerIds[0].slice(0, -BUYER_NUMBER_DIGITS), buyers: body.buyerIds.length };
    const numbered = BUYER_ID_PREFIX.test(dataset.buyerIdPrefix)
        && body.buyerIds.every((id, position) => id === buyerIdAt(dataset, position));
    return numbered ? dataset : null;
}

function problemCode(res) {
    if (res.status < 400 || !res.body) {
        return null;
    }
    try {
        return JSON.parse(res.body).code || null;
    } catch (e) {
        return null;
    }
}

function xsrfToken(jar) {
    const cookies = jar.cookiesForURL(BASE_URL)['XSRF-TOKEN'];
    return cookies && cookies.length > 0 ? cookies[cookies.length - 1] : '';
}

function sleepUntil(ctx, at) {
    const until = Math.min(at, ctx.data.measureEnd);
    const wait = until - Date.now();
    if (wait > 0) {
        sleep(wait / 1000);
    }
    return Date.now() < ctx.data.measureEnd;
}

function pick(items, count) {
    const pool = items.slice();
    const picked = [];
    for (let i = 0; i < count; i++) {
        picked.push(pool.splice(Math.floor(Math.random() * pool.length), 1)[0]);
    }
    return picked;
}

function step(name) {
    sessionSteps.add(1, { step: name });
}

export function handleSummary(data) {
    const out = {};
    if (__ENV.SUMMARY_PATH) {
        out[__ENV.SUMMARY_PATH] = JSON.stringify(data, null, 2);
    }
    out.stdout = `측정 끝: ${JSON.stringify(data.setup_data ? data.setup_data.dataset.showtimeId : null)} 회차\n`;
    return out;
}
