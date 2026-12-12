"""390px 모바일 뷰포트에서 대시보드 E2E 검증.

- 로컬 uvicorn 릴레이 + 정적 서버를 띄우고
- 실제 세션 토큰(sessionStorage)으로 로그인 상태를 만들어
- 비서실 지시 전송 → 답변 → ack, 자동 회의 4턴 → 배지/종료까지 확인
- 레이아웃 가로 넘침/콘솔 오류/JS 예외 확인 + 스크린샷
"""

import json
import os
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

RELAY_PORT = int(os.environ.get("E2E_RELAY_PORT", "8765"))
WEB_PORT = int(os.environ.get("E2E_WEB_PORT", "8099"))
API_KEY = "e2e-key-0123456789abcdef0123456789"
SESSION_SECRET = "e2e-session-0123456789abcdef0123456789"
GOOGLE_CLIENT_ID = "e2e-client.apps.googleusercontent.com"
STATE_PATH = TMP / "state.json"

BASE = f"http://127.0.0.1:{RELAY_PORT}"
WEB = f"http://127.0.0.1:{WEB_PORT}"
HEADERS = {"X-API-Key": API_KEY}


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

    SHOTS.mkdir(parents=True, exist_ok=True)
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

            # ---------- 1) 미리보기: 로그인 없이 레이아웃 확인 (390px)
            page.goto(f"{WEB}/index.html?preview=1", wait_until="networkidle")
            page.wait_for_selector(".relay-badge")
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview chat: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            wide = page.evaluate(
                """() => Array.from(document.querySelectorAll('body *'))
                    .filter(e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                        return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.right > window.innerWidth + 1; })
                    .map(e => e.className || e.tagName).slice(0, 5)"""
            )
            check("preview chat: no element past 390px", not wide, str(wide))
            check("preview: relay badge text", "회의의 2/4" in page.inner_text(".relay-badge"), page.inner_text(".relay-badge"))
            check("preview: waitline", page.is_visible(".waitline"))
            shot = SHOTS / "01-preview-chat-390.png"
            page.screenshot(path=str(shot), full_page=False)
            results["shots"].append(str(shot))

            # 비서실 지시 탭 미리보기
            page.click('#tabs button[data-tab="office"]')
            page.wait_for_selector(".order-card")
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview office: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot = SHOTS / "02-preview-office-390.png"
            page.screenshot(path=str(shot), full_page=False)
            results["shots"].append(str(shot))

            # 320px 소형 화면에서도 넘침 없음
            page.set_viewport_size({"width": 320, "height": 700})
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("preview office @320: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")
            shot = SHOTS / "03-preview-office-320.png"
            page.screenshot(path=str(shot), full_page=False)
            results["shots"].append(str(shot))
            page.set_viewport_size({"width": 390, "height": 844})

            # ---------- 2) 실제 로그인 세션으로 E2E
            page.goto(f"{WEB}/index.html", wait_until="domcontentloaded")
            page.evaluate(
                """([token, exp, name]) => {
                    sessionStorage.setItem('ai_office_session', JSON.stringify({token, email: 'me@example.com', name, exp}));
                    sessionStorage.setItem('ai_office_meeting_turns', '4');
                    sessionStorage.removeItem('ai_office_office_ids');
                    sessionStorage.removeItem('ai_office_chat_ids');
                }""",
                [token, int(time.time()) + 86400, "맑은철"],
            )
            page.goto(f"{WEB}/index.html", wait_until="networkidle")
            page.wait_for_selector("#appbar:not([hidden])")
            check("login: appbar visible, login gate hidden", page.is_visible("#appbar") and page.is_hidden("#loginView"))
            check("login: user chip", page.inner_text("#userChip").strip() == "맑은철", page.inner_text("#userChip"))

            # 비서실 지시 전송
            page.click('#tabs button[data-tab="office"]')
            page.fill("#officeInput", "E2E 지시: 내일 브리핑에 교재 진행 상황 넣어줘")
            page.click("#officeSend")
            page.wait_for_selector(".order-card", timeout=10000)
            check("office: card appears", page.locator(".order-card").count() == 1)
            check("office: pending status", "답변 대기 중" in page.inner_text(".order-card"))

            feed = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()
            office_item = feed["items"][0]
            check("office: server item source=web pending", office_item["source"] == "web" and office_item["status"] == "pending",
                  json.dumps({k: office_item[k] for k in ("source", "status", "max_turns", "turns_left")}, ensure_ascii=False))

            r = requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                              json={"id": office_item["id"], "reply": "네, 내일 7시 브리핑 3번 항목에 '교재 v3 검수'로 넣겠습니다."},
                              timeout=10)
            check("office: reply accepted", r.status_code == 200, r.text[:120])
            page.evaluate("() => window.AI_OFFICE.refreshFeed()")
            page.wait_for_selector(".reply-box", timeout=10000)
            check("office: reply rendered", "교재 v3 검수" in page.inner_text(".reply-box"))

            time.sleep(1.0)
            acked = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()["items"][0]["acked"]
            check("office: auto ack after display", acked is True, f"acked={acked}")
            shot = SHOTS / "04-office-live-390.png"
            page.screenshot(path=str(shot), full_page=False)
            results["shots"].append(str(shot))

            # ---------- 3) 자동 회의 4턴
            page.click('#tabs button[data-tab="chat"]')
            page.click('#modeToggle button[data-mode="meeting"]')
            check("chat: turn pills visible", page.is_visible("#turnPills"))
            check("chat: default 4 turns", page.get_attribute('#turnPills button[data-turns="4"]', "aria-pressed") == "true")
            check("chat: meeting hint", "4턴 회의" in page.inner_text("#composerHint"), page.inner_text("#composerHint"))

            page.fill("#chatInput", "E2E 회의 주제: 지구과학 교재 홍보 문구")
            page.click("#chatSend")
            page.wait_for_selector(".msg.user", timeout=10000)
            check("meeting: turn1 user bubble shows topic only", "E2E 회의 주제" in page.inner_text(".msg.user .bubble"))
            check("meeting: turn1 has no meeting header in bubble", "[자동 회의" not in page.inner_text(".msg.user .bubble"))
            check("meeting: typing indicator", page.is_visible(".typing"))

            pending = requests.get(f"{BASE}/api/muse-chat/pending", headers=HEADERS, timeout=10).json()["items"]
            check("meeting: server turn1 pending agent-room", len(pending) == 1 and pending[0]["source"] == "agent-room"
                  and pending[0]["turn_index"] == 1 and pending[0]["max_turns"] == 4,
                  json.dumps({k: pending[0][k] for k in ("source", "turn_index", "max_turns", "turns_left")}, ensure_ascii=False))

            replies = {
                1: "1턴(메타 뮤즈): 첫 줄은 개정 교육과정 반영, 둘째 줄은 목차로 잡습니다.",
                2: "2턴(피클AI): 상세페이지 3줄 카피부터 확정하고 후기를 붙이죠.",
                3: "3턴(메타 뮤즈): 카피는 '개정 교육과정 그대로, 영재학교 지구과학'으로 확정합니다.",
                4: "4턴(피클AI): 최종 결론 — 3줄 카피 확정, 내일 상세페이지 반영.",
            }
            for turn in range(1, 5):
                pending = requests.get(f"{BASE}/api/muse-chat/pending", headers=HEADERS, timeout=10).json()["items"]
                if turn > 1:
                    check(f"meeting: turn{turn} pending exists", len(pending) == 1 and pending[0]["turn_index"] == turn,
                          json.dumps([{k: p[k] for k in ("source", "turn_index", "turns_left")} for p in pending], ensure_ascii=False))
                item_id = pending[0]["id"] if pending else None
                if item_id is None:
                    break
                resp = requests.post(f"{BASE}/api/muse-chat/reply", headers=HEADERS,
                                     json={"id": item_id, "reply": replies[turn]}, timeout=10).json()
                page.evaluate("() => window.AI_OFFICE.refreshFeed()")
                page.wait_for_timeout(300)
                if turn < 4:
                    check(f"meeting: turn{turn} chains next", resp.get("next") is not None and resp["next"]["turn_index"] == turn + 1)

            page.wait_for_timeout(600)
            body_text = page.inner_text("#chatLog")
            check("meeting: final reply rendered", "최종 결론" in body_text)
            check("meeting: waiting line gone", page.locator(".waitline").count() == 0)
            check("meeting: typing gone", page.locator(".typing").count() == 0)
            badges = page.locator(".relay-badge").all_inner_texts()
            check("meeting: relay badges 2/4~4/4",
                  any("2/4" in b and "피클AI" in b for b in badges)
                  and any("3/4" in b and "메타 뮤즈" in b for b in badges)
                  and any("4/4" in b and "피클AI" in b for b in badges), str(badges))
            check("meeting: turn badges in bubbles", page.locator(".turn-badge").count() >= 4)
            overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            check("chat live: horizontal overflow = 0", overflow <= 0, f"overflow={overflow}px")

            shot = SHOTS / "05-chat-meeting-390.png"
            page.screenshot(path=str(shot), full_page=False)
            results["shots"].append(str(shot))

            # 정리 → 되돌리기 (화면 상태만)
            page.click("#clearChat")
            page.wait_for_timeout(200)
            check("chat: clear hides messages", page.locator(".msg").count() == 0)
            page.click("#undoChat")
            page.wait_for_timeout(200)
            check("chat: undo restores messages", page.locator(".msg").count() > 0)
            server_count = requests.get(f"{BASE}/api/agent-chat/feed", headers=HEADERS, timeout=10).json()["count"]
            check("chat: clear/undo did not delete server items", server_count == 5, f"server items={server_count}")

            # 6턴 선택이 sessionStorage 에 저장되는지
            page.click('#turnPills button[data-turns="6"]')
            saved = page.evaluate("() => sessionStorage.getItem('ai_office_meeting_turns')")
            check("chat: 6턴 selection saved", saved == "6", f"saved={saved}")
            check("chat: hint follows turns", "6턴 회의" in page.inner_text("#composerHint"))
            page.click('#turnPills button[data-turns="4"]')

            # ---------- 4) 401 → 로그인 화면 복귀
            page.evaluate("() => sessionStorage.setItem('ai_office_session', JSON.stringify({token: 'broken', email: 'me@example.com', name: '맑은철', exp: Math.floor(Date.now()/1000)+3600}))")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(800)
            check("401: returns to login gate", page.is_visible("#loginView") and page.is_hidden("#appbar"))
            check("401: note shown", page.is_visible("#loginNote") and "만료" in page.inner_text("#loginNote"), page.inner_text("#loginNote") if page.is_visible("#loginNote") else "")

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
