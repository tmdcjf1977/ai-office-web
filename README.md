# AI 비서실 대시보드 (ai-office-web)

GitHub Pages 에 올리는 정적 웹. 빌드 없이 `index.html` 하나로 동작한다.
4자 체제: 맑은철(사용자) + 레오(피클1) + 오레오(피클2) + 메타 뮤즈.

- `config.js` 에는 공개 값 2개만 둔다: `GOOGLE_CLIENT_ID`, `RELAY_BASE_URL`.
  비밀값(`RELAY_SHARED_KEY`, `SESSION_SECRET`, `GITHUB_TOKEN`)은 절대 넣지 않는다.
- Google Identity Services 로그인 게이트. 세션 토큰은 `sessionStorage` 에만 저장하고, API 가 401 을 주면 자동으로 로그인 화면으로 돌아간다.
- **비서실 지시**: 대상 3개(메타 뮤즈 `muse` / 레오 `leo` / 오레오 `ohleo`) 중 선택 → 1회 질문 → 25초 폴링 → 답변이 화면에 뜨면 즉시 `ack`.
- **에이전트 채팅방**: 28초마다 `/api/agent-chat/feed` 동기화.
  - 1회 질문 / 자동 회의 토글. 1회 질문은 대상을 고를 수 있다(레오/오레오/메타 뮤즈, 기본 레오, `sessionStorage` 저장).
  - 자동 회의는 4·6·8턴(기본 4턴, `sessionStorage` 저장). 서버가 `muse → leo → ohleo → muse …` 로 순환한다.
  - 1턴 머리말(`[자동 회의 n/m] 주제:`)은 떼고 주제만 표시.
  - 2턴 이후 중계문은 노란 말풍선 대신 가운데 한 줄 배지 `🤝 회의의 2/4 · 레오에게 전달 중`.
  - 모든 회의 메시지에 `n/N` 배지, 대기 중이면 상태줄 `다음 답변을 기다려요`.
  - `정리`·`되돌리기`는 화면 상태만 바꾼다 (서버 항목 삭제 없음).
- 색·아바타:

| 화자 | 위치 | 색 | 아바타 |
| --- | --- | --- | --- |
| 맑은철 (사용자) | 오른쪽 | 노랑 `#FEE500` | `나` |
| 레오 (피클1) | 왼쪽 | 민트 `#10B981` | `레` |
| 오레오 (피클2) | 왼쪽 | 스카이블루 `#3B82F6` | `오` |
| 메타 뮤즈 | 왼쪽 | 연보라 `#8B5CF6` | `뮤` |

## 배포

1. 저장소를 **Public** 으로 만든다(`ai-office-web` 폴더 내용이 루트).
2. Settings > Pages > Branch `main` / root 선택.
3. `config.js` 를 실제 값으로 바꾼다.
   - `GOOGLE_CLIENT_ID`: Google Cloud > 사용자 인증 정보 > OAuth 클라이언트 ID(웹 애플리케이션).
   - `RELAY_BASE_URL`: Render 릴레이 주소.
4. Google Cloud 의 해당 OAuth 클라이언트에 **승인된 JavaScript 원본**을 추가한다.
   `https://<깃허브아이디>.github.io`
5. Render 의 `ALLOWED_ORIGINS` 에도 같은 주소를 넣는다. (CORS)

## 로컬 확인

```bash
# 1) 릴레이
cd ../ai-office-relay && uvicorn app.main:app --port 8000

# 2) 정적 서버
cd ../ai-office-web && python3 -m http.server 8099
# http://127.0.0.1:8099/index.html
```

`config.js` 의 `RELAY_BASE_URL` 을 `http://127.0.0.1:8000` 으로 바꾸고 보면 된다.
Google 로그인은 승인된 원본에 `http://127.0.0.1:8099` 를 추가해야 뜬다.

### 390px 모바일 E2E (Playwright)

`tests/e2e_mobile.py` 는 로컬 릴레이와 정적 서버를 띄우고, 실제 세션 토큰으로
비서실 지시·자동 회의 4턴·ack·401 복귀·가로 넘침(390/320px)을 확인하고 스크린샷을 남긴다.

```bash
pip install playwright requests && python -m playwright install chromium
python tests/e2e_mobile.py
# 결과: tests/.out/shots/*.png
```

Google 로그인 버튼 자체는 실제 `GOOGLE_CLIENT_ID` 가 있어야 렌더링되므로 이 테스트는
`sessionStorage` 에 서명된 세션 토큰을 넣어 로그인 이후 화면을 검증한다.

### 미리보기

`index.html?preview=1` 은 로그인 없이 샘플 대화로 레이아웃만 보여준다. 전송은 막혀 있다.
