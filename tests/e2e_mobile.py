"""390px/320px 모바일 뷰포트에서 4자 체제(맑은철·레오·오레오·메타 뮤즈) 대시보드 E2E 검증.

- 로컬 uvicorn 릴레이 + 정적 서버를 띄우고
- 실제 세션 토큰(sessionStorage)으로 로그인 상태를 만들어
- 비서실 지시(대상 3개) 전송 → 답변 → ack, 1회 질문 대상 선택,
  자동 회의 4턴(muse→leo→ohleo→muse) 순환 → 중계 배지/색/종료까지 확인
- 레이아웃 가로 넘침/콘솔 오류/JS 예외 확인 + 스크린샷(루트 `screenshots/` 갱신)
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import requests

WEB_DIR = Path(__file__).resolve().parents[1]
ROOT = WEB_DIR.parent
RELAY_DIR = ROOT / "ai-office-relay"
TMP = WEB_DIR / "tests" / ".out"
SHOTS = TMP / "shots"
PUBLIC_SHOTS = WEB_DIR / "screenshots"

RELAY_PORT = int(os.environ.get("E2E_RELAY_PORT", "8765"))
WEB_PORT = int(os.environ.get("E2E_WEB_PORT", "8099"))
API_KEY = "e2e-key-0123456789abcdef0123456789"
SESSION_SECRET = "e2e-session-0123456789abcdef0123456789"
GOOGLE_CLIENT_ID = "e2e-client.apps.googleusercontent.com"
STATE_PATH = TMP / "state.json"

BASE = f"http://127.0.0.1:{RELAY_PORT}"
WEB = f"http://127.0.0.1:{WEB_PORT}"
HEADERS = {"X-API-Key": API_KEY}

# 앱이 실제로 칠하는 색 (styles.css 와 같아야 한다)
COLORS = {
    "user": "rgb(254, 229, 0)",  # #FEE500
    "leo": "rgb(16, 185, 129)",  # #10B981
    "ohleo": "rgb(59, 130, 246)",  # #3B82F6
    "muse": "rgb(139, 92, 246)",  # #8B5CF6
}


def wait_http(url: str, tries: int = 60) -> None:
    for _ in range(tries):
        try:
            r = requests.get(url, timeout=1)
            if r.status_code < 500:
                return
        except requests.RequestException:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"server not ready: {url}")


def main() -> int:
    sys.path.insert(0, str(RELAY_DIR))
    from app.security import issue_session_token

    # 워크스페이스에 풀어 둔 시스템 라이브러리(크로미움 의존성)를 쓰도록 한다.
    syslibs = ROOT / ".syslibs" / "all" / "usr" / "lib" / "x86_64-linux-gnu"
    if syslibs.is_dir():
        current = os.environ.get("LD_LIBRARY_PATH", "")
        os.environ["LD_LIBRARY_PATH"] = str(syslibs) + ((":" + current) if current else "")

    SHOTS.mkdir(parents=True, exist_ok=True)
    PUBLIC_SHOTS.mkdir(parents=True, exist_ok=True)
    if STATE_PATH.exists():
        STATE_PATH.unlink()

    config_path = WEB_DIR / "config.js"
    original_config = config_path.read_text(encoding="utf-8")
    config_path.write_text(
        "window.AI_OFFICE_CONFIG = {\n"
        f'  GOOGLE_CLIENT_ID: "{GOOGLE_CLIENT_ID}",\n'
        f'  RELAY_BASE_URL: "{BASE}",\n'
        "};\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env.update(
        {
            "RELAY_SHARED_KEY": API_KEY,
            "SESSION_SECRET": SESSION_SECRET,
            "GOOGLE_CLIENT_ID": GOOGLE_CLIENT_ID,
            "ALLOWED_EMAILS": "me@example.com",
            "ALLOWED_ORIGINS": WEB,
            "STATE_PATH": str(STATE_PATH),
            "GITHUB_TOKEN": "",
            "SNAPSHOT_GIST_ID": "",
            "RATE_LIMIT_PER_MINUTE": "600",
        }
    )

    relay = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(RELAY_PORT), "--log-level", "warning"],
        cwd=str(RELAY_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    web = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(WEB_PORT), "--bind", "127.0.0.1", "--directory", str(WEB_DIR)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    results = {"checks": [], "errors": [], "shots": []}

    def check(name: str, ok: bool, detail: str = "") -> None:
        results["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""))

    def shot(page, name: str, public_name: str | None = None) -> str:
        path = SHOTS / f"{name}.png"
        page.screenshot(path=str(path), full_page=False)
        results["shots"].append(str(path))
        if public_name:
            target = PUBLIC_SHOTS / f"{public_name}.png"
            shutil.copyfile(path, target)
            results["shots"].append(str(target))
        return str(path)

    def bubble_bg(page, selector: str) -> str:
        return page.eval_on_selector(selector, "e => getComputedStyle(e).backgroundColor")

    try:
        wait_http(f"{BASE}/healthz")
        wait_http(f"{WEB}/index.html")

        from playwright.sync_api import sync_playwright

        token, _exp = issue_session_token("me@example.com", SESSION_SECRET, ttl_seconds=86400)

        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            context = browser.new_context(
                viewport={"width": 390, "height": 844},
                device_scale_factor=2,
                is_mobile=True,
                has_touch=True,
                locale="ko-KR",
            )
            page = context.new_page()
            page_errors: list[str] = []
            console_errors: list[str] = []
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

            # ---------- 1) 미리보기: 로그인 없이 4자 레이아웃 확인 (390px)
            page.goto(f"{WEB}/index.html?preview=1", wait_until="networkidle")
            page.wait_for_selector(".relay-badge")

            check("header: 3AI subtitle", "레오 · 오레오 · 메타 뮤즈 릴레이" in page.inner_text(".brand p"),
                  page.inner_text(".brand p"))

            badge_texts = page.locator(".relay-badge").all_inner_texts()
            check("preview: relay badge 2/4 → 레오", any("회의의 2/4" in b and "레오에게" in b for b in badge_texts), str(badge_texts))
            check("preview: relay badge 4/4 → 메타 뮤즈",
                  any("회의의 4/4" in b and "메타 뮤즈에게" in b for b in badge_texts), str(badge_texts))

            check("preview: 레오 버블", page.locator(".msg.leo .bubble").count() >= 1)
            check("preview: 오레오 버블", page.locator(".msg.ohleo .bubble").count() >= 1)
            check("preview: 메타 뮤즈 버블", page.locator(".msg.muse .bubble").count() >= 1)
            avatars = page.locator(".avatar").all_inner_texts()
            for glyph in ("나", "레", "오", "뮤"):
                check(f"preview: avatar {glyph}", glyph in avatars, str(avatars))

            check("color: 사용자 노랑 #FEE500", bubble_bg(page, ".msg.user .bubble") == COLORS["user"], bubble_bg(page, ".msg.user .bubble"))
            check("color: 레오 민트 #10B981", bubble_bg(page, ".msg.leo .bubble") == COLORS["leo"], bubble_bg(page, ".msg.leo .bubble"))
            check("color: 오레오 스카이 #3B82F6", bubble_bg(page, ".msg.ohleo .bubble") == COLORS["ohleo"], bubble_bg(page, ".msg.ohleo .bubble"))
            check("color: 메타 뮤즈 연보라 #8B5CF6", bubble_bg(page, ".msg.muse .bubble") == COLORS["muse"], bubble_bg(page, ".msg.muse .bubble"))

            check("preview: waitline", page.is_visible(".waitline"))
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview chat: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            wide = page.evaluate(
                """() => Array.from(document.querySelectorAll('body *'))
                    .filter(e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.right > window.innerWidth + 1; })
                    .map(e => e.className || e.tagName).slice(0, 5)"""
            )
            check("preview chat: no element past 390px", not wide, str(wide))
            shot(page, "01-preview-chat-390")

            # 320px 에서도 넘침 없음
            page.set_viewport_size({"width": 320, "height": 700})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview chat @320: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot(page, "02-preview-chat-320")
            page.set_viewport_size({"width": 390, "height": 844})

            # 비서실 지시 탭: 대상 3개
            page.click('#tabs button[data-tab="office"]')
            page.wait_for_selector(".order-card")
            targets = page.locator("#officeTarget button").all_inner_texts()
            check("office: 3 targets (뮤즈/레오/오레오)", targets == ["메타 뮤즈", "레오", "오레오"], str(targets))
            pressed = page.eval_on_selector_all(
                "#officeTarget button", "els => els.filter(e => e.getAttribute('aria-pressed') === 'true').map(e => e.dataset.target)"
            )
            check("office: default target 레오", pressed == ["leo"], str(pressed))
            check("office: 오레오 chip in list", "오레오" in page.inner_text("#officeList"), page.inner_text(".order-card .target-chip"))
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview office: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            page.screenshot(path=str(SHOTS / "03-preview-office-390.png"))
            results["shots"].append(str(SHOTS / "03-preview-office-390.png"))

            # 320px 소형 화면에서도 넘침 없음
            page.set_viewport_size({"width": 320, "height": 700})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview office @320: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot(page, "04-preview-office-320")
            page.set_viewport_size({"width": 390, "height": 844})

            # ---------- 2) 실제 로그인 세션으로 E2E
            page.goto(f"{WEB}/index.html", wait_until="domcontentloaded")
            page.evaluate(
                """([token, exp, name]) => {
                    sessionStorage.setItem('ai_office_session', JSON.stringify({token, email: 'me@example.com', name, exp}));
                    sessionStorage.setItem('ai_office_meeting_turns', '4');
                    sessionStorage.removeItem('ai_office_single_target');
                    sessionStorage.removeItem('ai_office_office_ids');
                    sessionStorage.removeItem('ai_office_chat_ids');
                }""",
                [token, int(time.time()) + 86400, "맑은철"],
            )
            page.goto(f"{WEB}/index.html", wait_until="networkidle")
            page.wait_for_selector("#appbar:not([hidden])")
            check("login: appbar visible, login gate hidden", page.is_visible("#appbar") and page.is_hidden("#loginView"))
            check("login: user chip", page.inner_text("#userChip").strip() == "맑은철", page.inner_text("#userChip"))

            # 비서실 지시: 기본 대상 레오
            page.click('#tabs button[data-tab="office"]')
            page.fill("#officeInput", "E2E 지시: 내일 브리핑에 교재 진행 상황 넣어줘")
            page.click("#officeSend")
            page.wait_for_selector(".order-card", timeout=10000)
            check("office: card appears", page.locator(".order-card").count() == 1)
            check("office: pending status", "답변 대기 중" in page.inner_text(".order-card"))

            feed = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()
            office_item = feed["items"][0]
            check("office: server item source=leo pending",
                  office_item["source"] == "leo" and office_item["status"] == "pending",
                  json.dumps({k: office_item[k] for k in ("source", "status", "max_turns", "turns_left")}, ensure_ascii=False))

            r = requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                              json={"id": office_item["id"], "reply": "네, 내일 7시 브리핑 3번 항목에 '교재 v3 검수'로 넣겠습니다."},
                              timeout=10)
            check("office: reply accepted", r.status_code == 200, r.text[:120])
            page.evaluate("() => window.AI_OFFICE.refreshFeed()")
            page.wait_for_selector(".reply-box", timeout=10000)
            check("office: reply rendered", "교재 v3 검수" in page.inner_text(".reply-box"))
            check("office: 레오 chip", page.inner_text(".order-card .target-chip").strip() == "레오",
                  page.inner_text(".order-card .target-chip"))

            time.sleep(1.0)
            acked = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()["items"][0]["acked"]
            check("office: auto ack after display", acked is True, f"acked={acked}")
            shot(page, "05-office-live-390", "office-390")

            # 비서실 지시: 대상을 오레오로 바꿔 1회 더
            page.click('#officeTarget button[data-target="ohleo"]')
            check("office: target switch to 오레오",
                  page.get_attribute('#officeTarget button[data-target="ohleo"]', "aria-pressed") == "true")
            page.fill("#officeInput", "E2E 지시: 핫딜 감시 목록 새로 확인해줘")
            page.click("#officeSend")
            page.wait_for_function("() => document.querySelectorAll('.order-card').length === 2", timeout=10000)
            feed = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()
            ohleo_item = [i for i in feed["items"] if i["source"] == "ohleo"][0]
            check("office: 오레오에게 간 지시 source=ohleo", ohleo_item["message"].startswith("E2E 지시: 핫딜 감시"),
                  json.dumps({k: ohleo_item[k] for k in ("source", "status")}, ensure_ascii=False))
            requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                          json={"id": ohleo_item["id"], "reply": "핫딜 감시 목록 3건 새로 확인했습니다."}, timeout=10)
            page.evaluate("() => window.AI_OFFICE.refreshFeed()")
            page.wait_for_function(
                "() => document.querySelectorAll('.order-card .reply-box').length === 2", timeout=10000
            )
            check("office: 오레오 답변 label", "오레오 답변" in page.inner_text("#officeList"), page.inner_text("#officeList")[:200])

            # 320px 지시 탭 (실데이터)
            page.set_viewport_size({"width": 320, "height": 700})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("office live @320: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot(page, "06-office-live-320", "office-320")
            page.set_viewport_size({"width": 390, "height": 844})

            # ---------- 3) 1회 질문 (대상 선택)
            page.click('#tabs button[data-tab="chat"]')
            check("chat single: target row visible", page.is_visible("#singleRow"))
            check("chat single: default 레오",
                  page.get_attribute('#singleTarget button[data-target="leo"]', "aria-pressed") == "true")
            check("chat single: placeholder names 레오", "레오" in page.get_attribute("#chatInput", "placeholder"),
                  page.get_attribute("#chatInput", "placeholder"))
            check("chat single: hint names 레오", "레오" in page.inner_text("#composerHint"), page.inner_text("#composerHint"))

            page.fill("#chatInput", "E2E 1회 질문: 오늘 남은 일정만 짧게")
            page.click("#chatSend")
            page.wait_for_selector(".msg.user", timeout=10000)
            pending = requests.get(f"{BASE}/api/muse-chat/pending", headers=HEADERS, timeout=10).json()["items"]
            single = [p for p in pending if p["meeting_id"] is None][0]
            check("chat single: server source=leo", single["source"] == "leo", single["source"])
            requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                          json={"id": single["id"], "reply": "4시 20분 경기 합격자반 하나 남았습니다."}, timeout=10)
            page.evaluate("() => window.AI_OFFICE.refreshFeed()")
            page.wait_for_selector(".msg.leo .bubble", timeout=10000)
            check("chat single: 레오 speaks", page.locator(".msg.leo .bubble").count() >= 1)
            check("chat single: speaker label 레오", page.locator(".msg.leo .speaker").first.inner_text().startswith("레오"),
                  page.locator(".msg.leo .speaker").first.inner_text())
            page.wait_for_function("() => document.getElementById('toast').hidden", timeout=8000)
            shot(page, "07-chat-single-390", "chat-single-390")

            page.click('#singleTarget button[data-target="ohleo"]')
            check("chat single: target switch to 오레오",
                  page.get_attribute('#singleTarget button[data-target="ohleo"]', "aria-pressed") == "true")
            check("chat single: placeholder follows target", "오레오" in page.get_attribute("#chatInput", "placeholder"),
                  page.get_attribute("#chatInput", "placeholder"))
            saved_target = page.evaluate("() => sessionStorage.getItem('ai_office_single_target')")
            check("chat single: target saved", saved_target == "ohleo", str(saved_target))

            # 토스트가 입력창을 가리지 않는지 (입력창이 길어진 만큼 위로 올라가야 한다)
            page.click("#refreshChat")
            page.wait_for_selector("#toast:not([hidden])", timeout=5000)
            toast_box = page.locator("#toast").bounding_box()
            composer_box = page.locator(".composer").bounding_box()
            check("toast: 위로 올라가 입력창을 가리지 않음",
                  toast_box["y"] + toast_box["height"] <= composer_box["y"] + 1,
                  f"toast bottom={toast_box['y'] + toast_box['height']:.0f}, composer top={composer_box['y']:.0f}")
            page.wait_for_timeout(3400)
            page.click('#singleTarget button[data-target="leo"]')

            # ---------- 4) 자동 회의 4턴 (muse → leo → ohleo → muse)
            page.click('#modeToggle button[data-mode="meeting"]')
            check("chat: turn pills visible", page.is_visible("#turnPills"))
            check("chat: target row hidden in meeting", page.is_hidden("#singleRow"))
            check("chat: default 4 turns", page.get_attribute('#turnPills button[data-turns="4"]', "aria-pressed") == "true")
            check("chat: meeting hint", "4턴 순환 회의" in page.inner_text("#composerHint"), page.inner_text("#composerHint"))
            check("chat: meeting hint names", "메타 뮤즈가 시작해 레오·오레오와" in page.inner_text("#composerHint"),
                  page.inner_text("#composerHint"))

            before_meeting = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()["count"]

            page.fill("#chatInput", "E2E 회의 주제: 지구과학 교재 홍보 문구")
            page.click("#chatSend")
            page.wait_for_function("() => document.querySelectorAll('.msg.user').length >= 2", timeout=10000)
            last_user = page.locator(".msg.user .bubble").last.inner_text()
            check("meeting: turn1 user bubble shows topic only", "E2E 회의 주제" in last_user, last_user)
            check("meeting: turn1 has no meeting header in bubble", "[자동 회의" not in last_user, last_user)
            typing_seen = True
            try:
                page.wait_for_selector(".typing", timeout=8000)
            except Exception:
                typing_seen = False
            check("meeting: typing indicator", typing_seen)

            pending = requests.get(f"{BASE}/api/muse-chat/pending", headers=HEADERS, timeout=10).json()["items"]
            check("meeting: server turn1 pending muse",
                  len(pending) == 1 and pending[0]["source"] == "muse"
                  and pending[0]["turn_index"] == 1 and pending[0]["max_turns"] == 4,
                  json.dumps({k: pending[0][k] for k in ("source", "turn_index", "max_turns", "turns_left")}, ensure_ascii=False))

            replies = {
                1: "1턴(메타 뮤즈): 첫 줄은 개정 교육과정 반영, 둘째 줄은 목차로 잡습니다.",
                2: "2턴(레오): 상세페이지 3줄 카피부터 확정하고, 교재 문의 전화는 제가 받겠습니다.",
                3: "3턴(오레오): '영재학교 지구과학' 키워드 반응을 이번 주 브리핑에 넣겠습니다.",
                4: "4턴(메타 뮤즈): 최종 결론 — 3줄 카피 확정, 내일 상세페이지 반영.",
            }
            expected_sources = {2: "leo", 3: "ohleo", 4: "muse"}
            for turn in range(1, 5):
                pending = requests.get(f"{BASE}/api/muse-chat/pending", headers=HEADERS, timeout=10).json()["items"]
                if turn > 1:
                    check(f"meeting: turn{turn} pending source={expected_sources[turn]}",
                          len(pending) == 1 and pending[0]["turn_index"] == turn
                          and pending[0]["source"] == expected_sources[turn],
                          json.dumps([{k: p[k] for k in ("source", "turn_index", "turns_left")} for p in pending], ensure_ascii=False))
                item_id = pending[0]["id"] if pending else None
                if item_id is None:
                    break
                resp = requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                                     json={"id": item_id, "reply": replies[turn]}, timeout=10).json()
                page.evaluate("() => window.AI_OFFICE.refreshFeed()")
                page.wait_for_timeout(300)
                if turn < 4:
                    check(f"meeting: turn{turn} chains next source={expected_sources[turn + 1]}",
                          resp.get("next") is not None and resp["next"]["turn_index"] == turn + 1
                          and resp["next"]["source"] == expected_sources[turn + 1])

            page.wait_for_timeout(600)
            body_text = page.inner_text("#chatLog")
            check("meeting: final reply rendered", "최종 결론" in body_text)
            check("meeting: waiting line gone", page.locator(".waitline").count() == 0)
            check("meeting: typing gone", page.locator(".typing").count() == 0)
            badges = page.locator(".relay-badge").all_inner_texts()
            check("meeting: relay badges 2/4 레오 · 3/4 오레오 · 4/4 메타 뮤즈",
                  any("2/4" in b and "레오에게" in b for b in badges)
                  and any("3/4" in b and "오레오에게" in b for b in badges)
                  and any("4/4" in b and "메타 뮤즈에게" in b for b in badges), str(badges))
            check("meeting: turn badges in bubbles", page.locator(".turn-badge").count() >= 4)
            check("meeting: 세 AI 말풍선 모두 등장",
                  page.locator(".msg.muse .bubble").count() >= 2
                  and page.locator(".msg.leo .bubble").count() >= 2
                  and page.locator(".msg.ohleo .bubble").count() >= 1)
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("chat live: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot(page, "08-chat-meeting-390", "chat-meeting-390")

            page.set_viewport_size({"width": 320, "height": 700})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("chat live @320: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot(page, "09-chat-meeting-320")
            page.set_viewport_size({"width": 390, "height": 844})

            # 정리 → 되돌리기 (화면 상태만)
            page.click("#clearChat")
            page.wait_for_timeout(200)
            check("chat: clear hides messages", page.locator(".msg").count() == 0)
            page.click("#undoChat")
            page.wait_for_timeout(200)
            check("chat: undo restores messages", page.locator(".msg").count() > 0)
            server_count = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()["count"]
            check("chat: clear/undo did not delete server items", server_count == before_meeting + 4,
                  f"server items={server_count}, before meeting={before_meeting}")

            # 6턴/8턴 선택 저장
            page.click('#turnPills button[data-turns="8"]')
            saved = page.evaluate("() => sessionStorage.getItem('ai_office_meeting_turns')")
            check("chat: 8턴 selection saved", saved == "8", f"saved={saved}")
            check("chat: hint follows turns", "8턴 순환 회의" in page.inner_text("#composerHint"), page.inner_text("#composerHint"))
            page.click('#turnPills button[data-turns="4"]')

            # ---------- 5) 401 → 로그인 화면 복귀
            page.evaluate("() => sessionStorage.setItem('ai_office_session', JSON.stringify({token: 'broken', email: 'me@example.com', name: '맑은철', exp: Math.floor(Date.now()/1000)+3600}))")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(800)
            check("401: returns to login gate", page.is_visible("#loginView") and page.is_hidden("#appbar"))
            check("401: note shown", page.is_visible("#loginNote") and "만료" in page.inner_text("#loginNote"),
                  page.inner_text("#loginNote") if page.is_visible("#loginNote") else "")
            check("login: copy names 3 AIs", "레오, 오레오, 메타 뮤즈가 같은 방에서 일합니다." in page.inner_text(".login-card"),
                  page.inner_text(".login-card")[:120])
            shot(page, "10-login-390", "login-390")

            check("no page JS errors", not page_errors, "; ".join(page_errors[:3]))
            real_console = [c for c in console_errors if "favicon" not in c and "accounts.google.com" not in c and "GSI_LOGGER" not in c and "Failed to load resource" not in c]
            check("no console errors (excluding favicon/GIS)", not real_console, "; ".join(real_console[:3]))

            context.close()
            browser.close()

    finally:
        for proc in (relay, web):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        config_path.write_text(original_config, encoding="utf-8")

    passed = sum(1 for c in results["checks"] if c["ok"])
    total = len(results["checks"])
    print(f"\n{passed}/{total} checks passed")
    print("shots:", json.dumps(results["shots"], ensure_ascii=False))
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
