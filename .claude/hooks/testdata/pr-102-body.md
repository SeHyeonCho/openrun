## 📌 관련 이슈
- Closes #101

## ✨ 변경 사항
- 선점 요청 훅 테스트(`frontend/src/lib/useHoldSubmission.test.tsx`)에서 훅 상태(`phase`)를 `waitFor` 밖에서 바로 읽던 단언 세 개를, 그 상태가 될 때까지 기다린 뒤 확인하도록 바꿨다
  - 401 응답: `idle`
  - 판매 시작 전(409 `SALES_NOT_OPEN`): `waitingOpen`
  - 남은 좌석 부족(409 `SEAT_NOT_AVAILABLE`): `idle`
- 확인하는 값(상태, 보관한 요청의 삭제·유지, 함수 호출 횟수, 다시 보낸 요청의 식별자)은 그대로다. 훅 코드는 바꾸지 않았다

## 🧪 테스트 증명
```
$ (cd frontend && npm ci && npm test && npm run build)
 Test Files  14 passed (14)
      Tests  119 passed (119)
✓ built in 1.13s

$ ./gradlew build --rerun-tasks
> Task :compileJava
> Task :bootJar
> Task :compileTestJava
> Task :test
> Task :build
BUILD SUCCESSFUL in 2m 2s
8 actionable tasks: 8 executed
```
- CI: [`b471345`의 `build` 성공 실행](https://github.com/SeHyeonCho/openrun/actions/runs/49208539978)
- 화면 테스트 119개, 서버 테스트 243개 통과(서버는 테스트 결과 XML에서 집계). 테스트는 더하지 않고 단언 세 개를 기다리는 방식으로만 바꿨다
- 고친 파일만 `npx vitest run src/lib/useHoldSubmission.test.tsx`로 반복 실행한 결과

| 시점 | 실행 | 결과 |
|---|---|---|
| 고치기 전 | 30번 | 30번 통과. 로컬에서는 CI의 실패가 재현되지 않았다 |
| 401·좌석 부족 두 곳만 고친 뒤 | 30번 | 1번 실패: 판매 시작 전 테스트가 `expected 'holding' to be 'waitingOpen'` |
| 세 곳을 고친 뒤 | 50번 | 50번 통과 |

- 세 곳을 고친 뒤 화면 테스트 전체(`npm test`)를 26번 실행해 1번 실패했다. `npm ci` 바로 다음 첫 실행이었고, 출력의 끝 몇 줄만 남겨 어느 테스트가 실패했는지 확인하지 못했다. 그 뒤 25번 연속 통과했고, 그 가운데 `npm ci` 바로 다음 첫 실행이 3번(재현 시도 2번, 위 빌드 블록 1번) 있었다. 이 파일이 다시 실패한 것인지 다른 파일인지는 근거가 없어 판단하지 않았다
- PR 전 `bootRun --args='--spring.profiles.active=local'`로 확인했다. `Successfully validated 10 migrations`, "지정석 좌석 잠금 방식: for-update", `Started`를 확인했다. 데이터를 바꾸지 않는 요청만 보냈다: 샘플 회차 좌석 조회 200, 없는 회차 좌석 조회 404, 없는 주문 조회 404
- 빌드 출력은 일부 줄만 옮겼다

## 🏁 완성도
- [x] 기록: 아래 결정 사항

## 💭 결정 · 고민 사항
- 실패 원인은 테스트가 읽는 값이 갱신되는 시점이다. `renderHook`은 훅이 돌려준 값을 렌더할 때가 아니라 그 뒤 `useEffect`에서 `result.current`에 넣는다. 그래서 기다린 조건(함수 호출, 로그인 이동, 화면의 토스트)이 이미 맞아도 effect가 돌기 전이면 `result.current`는 이전 상태 `holding`이다. 기다린 조건과 상관없이 `result.current`는 `waitFor` 안에서 읽기로 했다
- 처음에는 판매 시작 전 테스트를 안전하다고 봤다. 토스트와 상태가 같은 렌더에서 그려지니 토스트를 찾으면 상태도 바뀌었다고 판단했다. 반복 실행에서 이 테스트가 실패했고, 위 이유로 화면에 그려진 것과 `result.current`가 바뀐 시점이 다르다는 것을 확인해 함께 고쳤다
- 기다리는 단언으로 바꿔도 일찍 통과하지 않는다. 요청을 보내는 순간 상태가 `holding`으로 바뀌고 이 변경은 `act` 안에서 끝나므로, `idle`이나 `waitingOpen`은 응답을 받은 뒤에만 보인다. 판매 시작 전 상태는 다시 보내기까지 1.5초 유지되어 `waitFor` 기본 시간(1초) 안에 확인된다
- 버린 대안: 상태 단언을 앞의 `waitFor` 안에 함께 넣는 것. 함수 호출과 상태 중 무엇을 기다리다 실패했는지 메시지에서 갈리지 않아, 기다리는 단언을 따로 두었다
- 다루지 않은 것: 훅 동작 변경, 화면 테스트 전체에서 한 번 난 원인 모를 실패. CI에서 다시 실패하면 그 로그로 원인을 확인한다

## ✅ 체크리스트
- [x] 브랜치 전략(GitHub Flow) 준수
- [x] 커밋 메시지 · 코드 스타일 컨벤션 준수
- [x] 로컬에서 빌드 및 실행이 정상
- [x] 불필요한 주석이나 더미 코드 제거


