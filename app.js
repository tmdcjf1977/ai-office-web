/*
 * AI 비서실 대시보드 (GitHub Pages 정적 웹) — 4자 체제
 *   맑은철(사용자) · 레오 · 오레오 · 메타 뮤즈
 * - Google Identity Services 로그인 → 세션 토큰은 sessionStorage 에만 보관
 * - 비서실 지시: 대상(메타 뮤즈/레오/오레오) 1회 질문, 25초 폴링, 화면 표시 즉시 ack
 * - 에이전트 채팅방: 28초 폴링, 1회 질문(대상 선택) / 자동 회의(4·6·8턴, muse→leo→ohleo 순환)
 * - '정리·되돌리기'는 화면 상태만 바꾼다 (서버 삭제 없음)
 */
(function () {
  "use strict";

  var CFG = window.AI_OFFICE_CONFIG || {};
  var KEYS = {
    session: "ai_office_session",
    turns: "ai_office_meeting_turns",
    singleTarget: "ai_office_single_target",
    officeIds: "ai_office_office_ids",
    chatIds: "ai_office_chat_ids",
  };

  // 화자 3명 + 사용자. 레거시 source(pickle/agent-room/web)는 같은 화자로 본다.
  var SPEAKERS = {
    muse: { label: "메타 뮤즈", klass: "muse", short: "뮤" },
    leo: { label: "레오", klass: "leo", short: "레" },
    ohleo: { label: "오레오", klass: "ohleo", short: "오" },
  };
  var SOURCE = {
    muse: SPEAKERS.muse,
    leo: SPEAKERS.leo,
    ohleo: SPEAKERS.ohleo,
    pickle: SPEAKERS.leo,
    "agent-room": SPEAKERS.muse,
    web: SPEAKERS.muse,
  };
  var TARGETS = ["muse", "leo", "ohleo"];
  var PLACEHOLDER = /REPLACE_WITH|YOUR_/;

  var state = {
    session: null,
    tab: "office",
    officeTarget: "leo",
    singleTarget: "leo",
    mode: "single",
    turns: 4,
    items: new Map(),
    officeIds: new Set(),
    chatIds: new Set(),
    pollTimer: null,
    acking: new Set(),
    chatHiddenBefore: null,
    undoHiddenBefore: null,
    preview: false,
    sending: false,
    googleTries: 0,
    googleStarted: false,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function readIds(key) {
    try {
      var raw = JSON.parse(sessionStorage.getItem(key) || "[]");
      return new Set(Array.isArray(raw) ? raw : []);
    } catch (err) {
      return new Set();
    }
  }

  function writeIds(key, set) {
    try {
      sessionStorage.setItem(key, JSON.stringify(Array.from(set).slice(-300)));
    } catch (err) {
      /* 저장 공간 부족은 무시 */
    }
  }

  function fmtTime(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit" });
  }

  function stripMeetingHeader(text) {
    return String(text || "").replace(/^\[자동 회의 \d+\/\d+\][^\n]*\n+/, "").trim();
  }

  var toastTimer = null;
  function showToast(message) {
    var node = $("toast");
    // 입력창이 길어졌으므로(1회 질문 대상 줄) 실제 입력창 높이만큼 토스트를 올린다.
    var composer = document.querySelector(".composer");
    var lift = 32;
    if (composer && !composer.closest("[hidden]") && state.tab === "chat") {
      lift = composer.offsetHeight + 16;
    }
    node.style.bottom = "calc(" + lift + "px + var(--safe-bottom))";
    node.textContent = message;
    node.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      node.hidden = true;
    }, 3200);
  }

  function emptyNode(text) {
    return el("div", "empty", text);
  }

  // ------------------------------------------------------------ API
  function ApiError(message, status) {
    this.name = "ApiError";
    this.message = message;
    this.status = status || 0;
  }
  ApiError.prototype = Object.create(Error.prototype);

  function api(path, options) {
    options = options || {};
    if (state.preview) {
      return Promise.reject(new ApiError("미리보기에서는 전송되지 않습니다.", 0));
    }
    var base = String(CFG.RELAY_BASE_URL || "").replace(/\/+$/, "");
    if (!base || PLACEHOLDER.test(base)) {
      return Promise.reject(new ApiError("config.js 의 RELAY_BASE_URL 을 채워 주세요.", 0));
    }
    var headers = {};
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    if (state.session && state.session.token) headers.Authorization = "Bearer " + state.session.token;

    return fetch(base + path, {
      method: options.method || "GET",
      headers: headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
    })
      .then(function (response) {
        if (response.status === 401) {
          handleUnauthorized();
          throw new ApiError("세션이 만료됐어요. 다시 로그인해 주세요.", 401);
        }
        return response
          .json()
          .catch(function () {
            return {};
          })
          .then(function (data) {
            if (!response.ok) {
              var detail = typeof data.detail === "string" ? data.detail : "요청 실패 (HTTP " + response.status + ")";
              throw new ApiError(detail, response.status);
            }
            return data;
          });
      })
      .catch(function (err) {
        if (err instanceof ApiError) throw err;
        throw new ApiError("릴레이에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.", 0);
      });
  }

  // ------------------------------------------------------------ 세션
  function loadSession() {
    try {
      var raw = sessionStorage.getItem(KEYS.session);
      if (!raw) return null;
      var session = JSON.parse(raw);
      if (!session.token || !session.exp || session.exp * 1000 <= Date.now() + 5000) {
        sessionStorage.removeItem(KEYS.session);
        return null;
      }
      return session;
    } catch (err) {
      return null;
    }
  }

  function saveSession(payload) {
    var session = {
      token: payload.session_token,
      email: payload.email,
      name: payload.name || payload.email,
      exp: payload.expires_at,
    };
    sessionStorage.setItem(KEYS.session, JSON.stringify(session));
    state.session = session;
  }

  function clearSession() {
    sessionStorage.removeItem(KEYS.session);
    state.session = null;
  }

  function handleUnauthorized() {
    stopPolling();
    clearSession();
    if (!state.preview) showLogin("세션이 만료됐어요. 다시 로그인해 주세요.");
  }

  // ------------------------------------------------------------ 화면 전환
  function showLogin(note) {
    $("loginView").hidden = false;
    $("appbar").hidden = true;
    $("tabs").hidden = true;
    $("officeView").hidden = true;
    $("chatView").hidden = true;
    if (note) {
      $("loginNote").hidden = false;
      $("loginNote").textContent = note;
    }
    initGoogle();
  }

  function showApp() {
    $("loginView").hidden = true;
    $("appbar").hidden = false;
    $("tabs").hidden = false;
    $("userChip").textContent = state.session.name || state.session.email || "";
    setTab(state.tab);
  }

  function setTab(tab) {
    state.tab = tab;
    Array.prototype.forEach.call(document.querySelectorAll("#tabs button"), function (button) {
      button.setAttribute("aria-selected", String(button.getAttribute("data-tab") === tab));
    });
    $("officeView").hidden = tab !== "office";
    $("chatView").hidden = tab !== "chat";
    renderActive();
    restartPolling();
    if (tab === "chat") scrollChatToBottom();
  }

  // ------------------------------------------------------------ Google 로그인
  function initGoogle() {
    var clientId = String(CFG.GOOGLE_CLIENT_ID || "");
    if (!clientId || PLACEHOLDER.test(clientId)) {
      $("loginNote").hidden = false;
      $("loginNote").textContent = "config.js 의 GOOGLE_CLIENT_ID 를 채워 주세요.";
      return;
    }
    if (state.googleStarted) return;
    state.googleStarted = true;

    var start = function () {
      if (window.google && window.google.accounts && window.google.accounts.id) {
        window.google.accounts.id.initialize({
          client_id: clientId,
          callback: onCredential,
          ux_mode: "popup",
          auto_select: false,
          cancel_on_tap_outside: true,
        });
        var holder = $("googleButton");
        holder.textContent = "";
        var buttonWidth = Math.min(300, Math.max(200, Math.floor(holder.clientWidth || 280)));
        window.google.accounts.id.renderButton(holder, {
          type: "standard",
          theme: "filled_black",
          size: "large",
          text: "signin_with",
          shape: "pill",
          logo_alignment: "left",
          locale: "ko",
          width: buttonWidth,
        });
        return;
      }
      state.googleTries += 1;
      if (state.googleTries > 40) {
        $("loginNote").hidden = false;
        $("loginNote").textContent = "Google 로그인 스크립트를 불러오지 못했어요. 네트워크를 확인해 주세요.";
        state.googleStarted = false;
        return;
      }
      setTimeout(start, 300);
    };
    start();
  }

  function onCredential(response) {
    if (!response || !response.credential) return;
    api("/api/auth/google", { method: "POST", body: { credential: response.credential } })
      .then(function (data) {
        saveSession(data);
        $("loginNote").hidden = true;
        showApp();
        return refreshFeed();
      })
      .catch(function (err) {
        showToast(err.message);
      });
  }

  // ------------------------------------------------------------ 폴링
  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function restartPolling() {
    stopPolling();
    if (!state.session || state.preview) return;
    var ms = state.tab === "chat" ? 28000 : 25000;
    state.pollTimer = setInterval(function () {
      refreshFeed().catch(function () {});
    }, ms);
  }

  function refreshFeed() {
    return api("/api/agent-chat/feed?limit=100").then(function (data) {
      (data.items || []).forEach(function (item) {
        if (item && item.id) state.items.set(item.id, item);
      });
      renderActive();
      autoAckOffice();
      return data;
    });
  }

  function renderActive() {
    if (state.tab === "office") renderOffice();
    else renderChat();
  }

  // 비서실 지시: 화면에 답변이 뜨면 즉시 ack
  function autoAckOffice() {
    if (!state.session || state.preview) return;
    state.officeIds.forEach(function (id) {
      var item = state.items.get(id);
      if (!item || item.status !== "done" || item.acked || state.acking.has(id)) return;
      state.acking.add(id);
      api("/api/muse-chat/ack", { method: "POST", body: { id: id } })
        .then(function (res) {
          if (res && res.item) {
            state.items.set(id, res.item);
            if (state.tab === "office") renderOffice();
          }
        })
        .catch(function () {})
        .then(function () {
          state.acking.delete(id);
        });
    });
  }

  // ------------------------------------------------------------ 비서실 지시 렌더
  function renderOffice() {
    var list = $("officeList");
    list.textContent = "";
    var items = Array.from(state.officeIds)
      .map(function (id) {
        return state.items.get(id);
      })
      .filter(Boolean)
      .sort(function (a, b) {
        return String(a.created_at).localeCompare(String(b.created_at));
      })
      .reverse();

    $("officeCount").textContent = String(items.length);
    if (!items.length) {
      list.appendChild(emptyNode("아직 보낸 지시가 없어요.\n위에서 대상을 고르고 한 번만 전달해 보세요."));
      return;
    }

    items.forEach(function (item) {
      var card = el("article", "card order-card");
      var top = el("div", "order-top");
      var who = SOURCE[item.source] || SPEAKERS.leo;
      top.appendChild(el("span", "target-chip " + who.klass, who.label));
      top.appendChild(el("span", "order-time", fmtTime(item.created_at)));
      card.appendChild(top);

      card.appendChild(el("p", "order-text", stripMeetingHeader(item.message)));
      card.appendChild(
        el("span", "status-pill" + (item.status === "done" ? " done" : ""), item.status === "done" ? "답변 완료" : "답변 대기 중")
      );

      if (item.reply) {
        var box = el("div", "reply-box");
        box.appendChild(el("span", "reply-label", who.label + " 답변"));
        box.appendChild(document.createTextNode(item.reply));
        card.appendChild(box);
      }
      list.appendChild(card);
    });
  }

  // ------------------------------------------------------------ 채팅 렌더
  function isChatItem(item) {
    return state.chatIds.has(item.id) || Boolean(item.meeting_id);
  }

  function isHidden(item) {
    if (!state.chatHiddenBefore) return false;
    var created = new Date(item.created_at);
    return !isNaN(created.getTime()) && created <= state.chatHiddenBefore;
  }

  function avatar(kind, text) {
    return el("span", "avatar", text);
  }

  function userMessage(item) {
    var wrap = el("div", "msg user");
    wrap.appendChild(avatar("user", "나"));
    var body = el("div", "msg-body");
    var head = el("div", "speaker");
    head.appendChild(el("span", null, "맑은철"));
    if (item.meeting_id) head.appendChild(el("span", "turn-badge", (item.turn_index || 1) + "/" + (item.max_turns || 1)));
    head.appendChild(el("span", "msg-time", fmtTime(item.created_at)));
    body.appendChild(head);

    var bubble = el("div", "bubble");
    bubble.textContent = item.meeting_id ? item.topic || stripMeetingHeader(item.message) : stripMeetingHeader(item.message);
    body.appendChild(bubble);
    wrap.appendChild(body);
    return wrap;
  }

  function speakerMessage(item) {
    var who = SOURCE[item.source] || SPEAKERS.leo;
    var wrap = el("div", "msg " + who.klass);
    wrap.appendChild(avatar(who.klass, who.short));
    var body = el("div", "msg-body");
    var head = el("div", "speaker");
    head.appendChild(el("span", null, who.label));
    if (item.meeting_id) head.appendChild(el("span", "turn-badge", (item.turn_index || 1) + "/" + (item.max_turns || 1)));
    head.appendChild(el("span", "msg-time", fmtTime(item.replied_at || item.created_at)));
    body.appendChild(head);
    body.appendChild(el("div", "bubble", item.reply || ""));
    wrap.appendChild(body);
    return wrap;
  }

  function typingMessage(item) {
    var who = SOURCE[item.source] || SPEAKERS.leo;
    var wrap = el("div", "msg " + who.klass);
    wrap.appendChild(avatar(who.klass, who.short));
    var body = el("div", "msg-body");
    var head = el("div", "speaker");
    head.appendChild(el("span", null, who.label));
    if (item.meeting_id) head.appendChild(el("span", "turn-badge", (item.turn_index || 1) + "/" + (item.max_turns || 1)));
    body.appendChild(head);
    var bubble = el("div", "bubble typing");
    bubble.appendChild(el("i"));
    bubble.appendChild(el("i"));
    bubble.appendChild(el("i"));
    body.appendChild(bubble);
    wrap.appendChild(body);
    return wrap;
  }

  // 2턴 이후 중계 배지: 지금 턴을 받는 화자(이 항목의 source)에게 전달 중
  function relayBadge(item) {
    var who = SOURCE[item.source] || SPEAKERS.leo;
    var turn = item.turn_index || 1;
    var max = item.max_turns || 1;
    return el("div", "relay-badge", "🤝 회의의 " + turn + "/" + max + " · " + who.label + "에게 전달 중");
  }

  function renderChat() {
    var log = $("chatLog");
    var nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 140;
    log.textContent = "";

    var items = Array.from(state.items.values())
      .filter(isChatItem)
      .filter(function (item) {
        return !isHidden(item);
      })
      .sort(function (a, b) {
        var byTime = String(a.created_at).localeCompare(String(b.created_at));
        if (byTime !== 0) return byTime;
        return (a.turn_index || 0) - (b.turn_index || 0);
      });

    var pending = null;
    items.forEach(function (item) {
      var turn = item.turn_index || 1;
      if (item.meeting_id && turn >= 2) log.appendChild(relayBadge(item));
      if (!item.meeting_id || turn === 1) log.appendChild(userMessage(item));
      if (item.reply) {
        log.appendChild(speakerMessage(item));
      } else if (item.status === "pending") {
        pending = item;
        log.appendChild(typingMessage(item));
      }
    });

    if (!items.length) {
      log.appendChild(emptyNode("아직 대화가 없어요.\n1회 질문을 보내거나 자동 회의를 켜 보세요."));
    }
    if (pending) log.appendChild(el("div", "waitline", "다음 답변을 기다려요"));

    updateMeetingState(pending);
    if (nearBottom || pending) scrollChatToBottom();
  }

  function updateMeetingState(pending) {
    var pill = $("meetingState");
    if (pending && pending.meeting_id) {
      pill.textContent = "회의 " + (pending.turn_index || 1) + "/" + (pending.max_turns || 1) + " 진행 중";
      pill.classList.add("live");
      return;
    }
    pill.textContent = state.mode === "meeting" ? "🤝 자동 회의 " + state.turns + "턴" : "💬 1회 질문";
    pill.classList.toggle("live", state.mode === "meeting");
  }

  function scrollChatToBottom() {
    var log = $("chatLog");
    log.scrollTop = log.scrollHeight;
  }

  // ------------------------------------------------------------ 입력/전송
  function syncModeUI() {
    var meeting = state.mode === "meeting";
    var target = SPEAKERS[state.singleTarget] || SPEAKERS.leo;
    $("turnPills").hidden = !meeting;
    $("singleRow").hidden = meeting;
    $("chatInput").placeholder = meeting ? "회의 주제를 적어 주세요" : target.label + "에게 한 번 묻기";
    $("composerHint").textContent = meeting
      ? "메타 뮤즈가 시작해 레오·오레오와 " + state.turns + "턴 순환 회의해요. 마지막 턴 답변이 오면 끝납니다."
      : "한 번 묻고 답을 받아요. 지금은 " + target.label + "가 답합니다.";
    Array.prototype.forEach.call($("modeToggle").querySelectorAll("button"), function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-mode") === state.mode));
    });
    Array.prototype.forEach.call($("turnPills").querySelectorAll("button"), function (button) {
      button.setAttribute("aria-pressed", String(Number(button.getAttribute("data-turns")) === state.turns));
    });
    syncSingleTarget();
    updateMeetingState(null);
  }

  function syncSingleTarget() {
    Array.prototype.forEach.call($("singleTarget").querySelectorAll("button"), function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-target") === state.singleTarget));
    });
  }

  function autoGrow(textarea) {
    textarea.style.height = "auto";
    textarea.style.height = Math.min(textarea.scrollHeight, 120) + "px";
  }

  function sendChat() {
    var input = $("chatInput");
    var message = input.value.trim();
    if (!message || state.sending) return;
    var meeting = state.mode === "meeting";
    state.sending = true;
    $("chatSend").disabled = true;

    api("/api/muse-chat/send", {
      method: "POST",
      body: {
        message: message,
        source: meeting ? "muse" : state.singleTarget,
        meeting_turns: meeting ? state.turns : 1,
      },
    })
      .then(function (data) {
        var item = data.item;
        state.items.set(item.id, item);
        state.chatIds.add(item.id);
        writeIds(KEYS.chatIds, state.chatIds);
        input.value = "";
        autoGrow(input);
        renderChat();
        scrollChatToBottom();
        setTimeout(function () {
          refreshFeed().catch(function () {});
        }, 4000);
        setTimeout(function () {
          refreshFeed().catch(function () {});
        }, 12000);
      })
      .catch(function (err) {
        showToast(err.message);
      })
      .then(function () {
        state.sending = false;
        $("chatSend").disabled = false;
      });
  }

  function sendOffice() {
    var input = $("officeInput");
    var message = input.value.trim();
    if (!message || state.sending) return;
    state.sending = true;
    $("officeSend").disabled = true;

    api("/api/muse-chat/send", {
      method: "POST",
      body: { message: message, source: state.officeTarget, meeting_turns: 1 },
    })
      .then(function (data) {
        var item = data.item;
        state.items.set(item.id, item);
        state.officeIds.add(item.id);
        writeIds(KEYS.officeIds, state.officeIds);
        input.value = "";
        renderOffice();
        showToast("전달했어요. 25초마다 새 답변을 확인합니다.");
        setTimeout(function () {
          refreshFeed().catch(function () {});
        }, 5000);
      })
      .catch(function (err) {
        showToast(err.message);
      })
      .then(function () {
        state.sending = false;
        $("officeSend").disabled = false;
      });
  }

  // ------------------------------------------------------------ 이벤트
  function bindEvents() {
    Array.prototype.forEach.call(document.querySelectorAll("#tabs button"), function (button) {
      button.addEventListener("click", function () {
        setTab(button.getAttribute("data-tab"));
      });
    });

    Array.prototype.forEach.call(document.querySelectorAll("#officeTarget button"), function (button) {
      button.addEventListener("click", function () {
        state.officeTarget = button.getAttribute("data-target");
        Array.prototype.forEach.call(document.querySelectorAll("#officeTarget button"), function (other) {
          other.setAttribute("aria-pressed", String(other === button));
        });
      });
    });

    Array.prototype.forEach.call($("singleTarget").querySelectorAll("button"), function (button) {
      button.addEventListener("click", function () {
        state.singleTarget = button.getAttribute("data-target");
        try {
          sessionStorage.setItem(KEYS.singleTarget, state.singleTarget);
        } catch (err) {
          /* 무시 */
        }
        syncModeUI();
      });
    });

    Array.prototype.forEach.call($("modeToggle").querySelectorAll("button"), function (button) {
      button.addEventListener("click", function () {
        state.mode = button.getAttribute("data-mode");
        syncModeUI();
      });
    });

    Array.prototype.forEach.call($("turnPills").querySelectorAll("button"), function (button) {
      button.addEventListener("click", function () {
        state.turns = Number(button.getAttribute("data-turns")) || 4;
        try {
          sessionStorage.setItem(KEYS.turns, String(state.turns));
        } catch (err) {
          /* 무시 */
        }
        syncModeUI();
      });
    });

    $("officeSend").addEventListener("click", sendOffice);
    $("chatSend").addEventListener("click", sendChat);

    $("chatInput").addEventListener("input", function (event) {
      autoGrow(event.target);
    });
    $("chatInput").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendChat();
      }
    });
    $("officeInput").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        sendOffice();
      }
    });

    $("refreshChat").addEventListener("click", function () {
      refreshFeed()
        .then(function () {
          showToast("새로 확인했어요.");
        })
        .catch(function (err) {
          showToast(err.message);
        });
    });

    $("clearChat").addEventListener("click", function () {
      if (!state.items.size) return;
      state.undoHiddenBefore = state.chatHiddenBefore;
      state.chatHiddenBefore = new Date();
      $("undoChat").disabled = false;
      renderChat();
    });

    $("undoChat").addEventListener("click", function () {
      if ($("undoChat").disabled) return;
      state.chatHiddenBefore = state.undoHiddenBefore;
      state.undoHiddenBefore = null;
      $("undoChat").disabled = true;
      renderChat();
    });

    $("logoutBtn").addEventListener("click", function () {
      stopPolling();
      clearSession();
      showLogin("로그아웃했어요. 다시 들어오려면 Google 계정으로 로그인해 주세요.");
    });
  }

  // ------------------------------------------------------------ 미리보기 (레이아웃 확인용)
  function seedPreviewData() {
    var now = Date.now();
    var iso = function (seconds) {
      return new Date(now + seconds * 1000).toISOString();
    };
    var meetingId = "preview-meeting";
    var topic = "지구과학 교재 홍보 문구";
    var rows = [
      {
        id: "pv1",
        message: "[자동 회의 1/4] 주제: " + topic + "\n\n지구과학 교재 홍보 문구를 만들어줘",
        source: "muse",
        status: "done",
        reply:
          "타깃을 영재학교 준비생 학부모로 좁히고, 첫 문장에 '2022 개정 교육과정 반영'을 세우는 안을 제안합니다. 문구는 세 줄로 나눠 보여주세요.",
        created_at: iso(-900),
        replied_at: iso(-840),
        acked: true,
        meeting_id: meetingId,
        topic: topic,
        turn_index: 1,
        max_turns: 4,
        turns_left: 3,
      },
      {
        id: "pv2",
        message: "[자동 회의 2/4] " + topic,
        source: "leo",
        status: "done",
        reply:
          "문구보다 실사용 후기를 먼저 붙이는 편이 전환에 낫습니다. 상세페이지 3줄 카피부터 확정하고, 교재 문의 전화는 제가 받아 둘게요.",
        created_at: iso(-780),
        replied_at: iso(-700),
        acked: true,
        meeting_id: meetingId,
        topic: topic,
        turn_index: 2,
        max_turns: 4,
        turns_left: 2,
      },
      {
        id: "pv3",
        message: "[자동 회의 3/4] " + topic,
        source: "ohleo",
        status: "done",
        reply:
          "'영재학교 지구과학' 키워드는 주간 검색량이 올라오는 중입니다. 이번 주 브리핑에 반응 추이를 넣고, 학습 자료 링크도 함께 걸어 두겠습니다.",
        created_at: iso(-660),
        replied_at: iso(-600),
        acked: true,
        meeting_id: meetingId,
        topic: topic,
        turn_index: 3,
        max_turns: 4,
        turns_left: 1,
      },
      {
        id: "pv4",
        message: "[자동 회의 4/4] " + topic,
        source: "muse",
        status: "pending",
        reply: null,
        created_at: iso(-120),
        replied_at: null,
        acked: false,
        meeting_id: meetingId,
        topic: topic,
        turn_index: 4,
        max_turns: 4,
        turns_left: 0,
      },
      {
        id: "pv5",
        message: "오늘 오후 일정 요약해줘",
        source: "leo",
        status: "done",
        reply: "4시 20분 경기 합격자반이 있습니다. 3시 50분에 출발하면 여유 있습니다.",
        created_at: iso(-300),
        replied_at: iso(-260),
        acked: true,
        meeting_id: null,
        topic: "오늘 오후 일정 요약해줘",
        turn_index: 1,
        max_turns: 1,
        turns_left: 0,
      },
      {
        id: "pv6",
        message: "내일 아침 브리핑에 지구과학 교재 진행 상황 넣어줘",
        source: "ohleo",
        status: "done",
        reply: "내일 7시 브리핑에 '교재 v3 최종 검수' 항목으로 넣어 두겠습니다.",
        created_at: iso(-5000),
        replied_at: iso(-4800),
        acked: false,
        meeting_id: null,
        topic: "내일 아침 브리핑",
        turn_index: 1,
        max_turns: 1,
        turns_left: 0,
      },
    ];
    rows.forEach(function (row) {
      state.items.set(row.id, row);
      if (row.meeting_id || row.id === "pv5") state.chatIds.add(row.id);
    });
    state.officeIds.add("pv6");
  }

  function startPreview() {
    state.preview = true;
    document.getElementById("phone").classList.add("preview-mode");
    $("previewBanner").hidden = false;
    state.session = { token: "preview", email: "me@example.com", name: "맑은철", exp: Math.floor(Date.now() / 1000) + 86400 };
    state.tab = "chat";
    seedPreviewData();
    showApp();
  }

  // ------------------------------------------------------------ 시작
  function boot() {
    state.officeIds = readIds(KEYS.officeIds);
    state.chatIds = readIds(KEYS.chatIds);
    var savedTurns = Number(sessionStorage.getItem(KEYS.turns));
    state.turns = [4, 6, 8].indexOf(savedTurns) >= 0 ? savedTurns : 4;
    var savedTarget = sessionStorage.getItem(KEYS.singleTarget);
    state.singleTarget = TARGETS.indexOf(savedTarget) >= 0 ? savedTarget : "leo";

    bindEvents();
    syncModeUI();
    syncOfficeTarget();

    var params = new URLSearchParams(window.location.search);
    if (params.get("preview") === "1") {
      startPreview();
      return;
    }

    var session = loadSession();
    if (session) {
      state.session = session;
      showApp();
      refreshFeed().catch(function (err) {
        if (err.status !== 401) showToast(err.message);
      });
    } else {
      showLogin();
    }

    window.addEventListener("online", function () {
      if (state.session && !state.preview) refreshFeed().catch(function () {});
    });
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && state.session && !state.preview) refreshFeed().catch(function () {});
    });
  }

  function syncOfficeTarget() {
    Array.prototype.forEach.call(document.querySelectorAll("#officeTarget button"), function (button) {
      button.setAttribute("aria-pressed", String(button.getAttribute("data-target") === state.officeTarget));
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }

  // 레이아웃 확인·디버깅용 (비밀값 없음)
  window.AI_OFFICE = { state: state, renderChat: renderChat, renderOffice: renderOffice, refreshFeed: refreshFeed };
})();
