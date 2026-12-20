## 📌 관련 이슈
- Closes #93

## ✨ 변경 사항
- README "지금 되는 것": "처리량과 응답 시간은 아직 재지 않았고"를 지금 사실로 바꿨다. 지금 방식(지정석 좌석 ID 순 `FOR UPDATE`, 자유석 `FOR UPDATE SKIP LOCKED`)부터 목표 수치로 쟀고, 기준 부하는 3번 모두 판정 기준을 지키고 확정 중복(초과 판매) 0건, 스트레스 부하는 3번 모두 서버 실패였다고 적고, 먼저 찬 자원과 반복별 차이는 명세 6.1절을 가리켰다. 노트북 한 대의 합성 부하라 전략끼리 비교하는 기준점이라는 점과, 측정 결과·부하 측정 명세 6절 링크를 붙였다. 수치는 P1을 닫을 때 옮긴다고 적었다
- 기술 스택: 부하 측정과 서버 지표 도구(k6, Prometheus, Grafana, 액추에이터·Micrometer, mysqld-exporter)를 더했다
- 문서 목록: 부하 측정 명세와 그 아래 측정 결과 폴더, 측정 실행 방법(`perf/README.md`)을 더했다
- 로컬 실행: 부하 측정 안내를 `bootRun`에서 `python3 perf/run.py`로 바꾸고 `perf/README.md`를 가리켰다

## 🧪 테스트 증명
```
$ ./gradlew build --rerun-tasks
> Task :compileJava
> Task :bootJar
> Task :compileTestJava
> Task :test
> Task :build
BUILD SUCCESSFUL in 1m 12s
8 actionable tasks: 8 executed
```
- CI: [`cd13945`의 `build` 성공 실행](https://github.com/SeHyeonCho/openrun/actions/runs/47712203314)
- 테스트 214개 통과 (테스트 결과 XML에서 집계). 문서만 바꿔서 테스트는 그대로다
- 이슈의 완료 조건을 문서와 대조했다

| 완료 조건 | 확인한 것 |
|---|---|
| README의 측정 문장이 결과·명세 6절과 어긋나지 않는다 | 기준 부하 판정과 확정 중복 0건은 명세 6절 표와 `2026-12-02-baseline-*`, `2026-12-03-baseline-*-metrics-*` 결과의 반복별 판정·확정 중복과 같다. 스트레스 부하 3번 모두 서버 실패는 명세 6절 표와 같다. 먼저 찬 자원은 README에 단정하지 않고 6.1절을 가리킨다(지정석 3번째 반복은 Tomcat 스레드 99/200, 자유석 1번째 반복은 열린 연결 8,115/8,192로 반복마다 달랐다) |
| 새 링크가 GitHub에서 열린다 | GitHub 웹에서 이 브랜치의 README를 열어 렌더링된 링크 주소를 읽고, 세 곳을 열어 확인했다. `docs/perf/results/`는 결과 폴더(파일 20개), `docs/perf/load-test.md`는 "부하 측정 명세"(6.1절 있음), `perf/README.md`는 "부하 측정 실행"이 열렸다 |

- PR 전 `bootRun --args='--spring.profiles.active=local'`로 확인했다. 배너의 `Spring Boot (v4.1.3)`, `Successfully validated 10 migrations`, `Started`를 확인했다. 데이터를 바꾸지 않는 요청만 보냈다: 샘플 공연 조회 200, 샘플 회차 좌석 조회 200, 없는 공연·주문 404, 로그인 없는 `GET /api/me` 401
- 빌드 출력은 일부 줄만 옮겼다

## 🏁 완성도
- [x] 기록: 아래 결정 사항

## 💭 결정 · 고민 사항
- 수치는 마일스톤을 닫을 때 그 시점 기준으로 README에 옮기는 규칙(CLAUDE.md)이 있고 #92 의 Spring Boot 4.1.3 재측정으로 비교 출발점이 바뀌어서, README에는 수치 없이 무엇을 쟀고 무엇을 봤는지와 결과 위치만 적기로 했다. 지금 수치(선점 p95 등)를 바로 옮기는 방법은 곧 바뀔 값이라 버렸다
- 선점 중첩과 1인 한도 초과는 #92 전까지 측정 도구가 세지 않아서, "세 불변식을 지켰다"고 쓰지 않고 측정 도구가 센 확정 중복(초과 판매) 0건까지만 적기로 했다
- 측정 도구가 jar를 측정 전용 프로필로 직접 띄우고 커넥션 풀·Tomcat 스레드 값을 정해 넘겨서, 로컬 실행의 부하 측정 안내를 `bootRun`이 아니라 `perf/run.py`로 바꾸기로 했다. `bootRun`으로 띄우면 측정과 같은 조건이 아니다

## ✅ 체크리스트
- [x] 브랜치 전략(GitHub Flow) 준수
- [x] 커밋 메시지 · 코드 스타일 컨벤션 준수
- [x] 로컬에서 빌드 및 실행이 정상
- [x] 불필요한 주석이나 더미 코드 제거




