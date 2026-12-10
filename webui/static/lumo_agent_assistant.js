(function () {
  "use strict";

  var toggle = document.getElementById("lumoAgentToggle");
  var panel = document.getElementById("lumoAgentPanel");
  var closeButton = document.getElementById("lumoAgentClose");
  var clearButton = document.getElementById("lumoAgentClear");
  var form = document.getElementById("lumoAgentForm");
  var input = document.getElementById("lumoAgentQuestion");
  var submit = document.getElementById("lumoAgentSubmit");
  var messages = document.getElementById("lumoAgentMessages");
  var contextLabel = document.getElementById("lumoAgentContext");
  var contextBadge = contextLabel && contextLabel.parentElement;
  if (!toggle || !panel || !form || !input || !messages) return;

  var currentPage = document.body.dataset.page || "features";
  var context = { scope: "all", page: "features", title: "全部已接入数据集" };
  var contextKey = "all";
  var history = [];
  var positionKey = "lumo-agent-pet-position";
  var drag = null;
  var suppressClick = false;
  var menuLinks = Array.prototype.slice.call(document.querySelectorAll("[data-agent-menu]"));

  function historyStorageKey(key) {
    return "lumo-agent-history:v2:" + key;
  }

  function readHistory(key) {
    try {
      var raw = sessionStorage.getItem(historyStorageKey(key));
      if (!raw && key.indexOf("page:") === 0) {
        raw = sessionStorage.getItem("lumo-agent-history:" + key.slice(5));
      }
      var value = JSON.parse(raw || "[]");
      return Array.isArray(value) ? value.filter(function (item) {
        return item && (item.role === "user" || item.role === "assistant") && typeof item.content === "string";
      }).map(function (item) {
        return { role: item.role, content: item.content, evidence: Array.isArray(item.evidence) ? item.evidence.slice(0, 3) : [] };
      }).slice(-24) : [];
    } catch (_error) { return []; }
  }

  function saveHistory(key, items) {
    try { sessionStorage.setItem(historyStorageKey(key), JSON.stringify(items.slice(-24))); } catch (_error) {}
  }

  function scrollToBottom() { messages.scrollTop = messages.scrollHeight; }

  function appendMessage(role, content, evidence, isError) {
    var welcome = messages.querySelector(".lumo-agent-welcome");
    if (welcome) welcome.remove();
    var article = document.createElement("article");
    article.className = "lumo-agent-message " + role + (isError ? " error" : "");
    var label = document.createElement("div");
    label.className = "lumo-agent-message-label";
    label.textContent = isError ? "查询提示" : (role === "user" ? "你" : "智能体");
    article.appendChild(label);
    var body = document.createElement("div");
    body.textContent = content;
    article.appendChild(body);

    if (Array.isArray(evidence) && evidence.length) {
      var evidenceBox = document.createElement("div");
      evidenceBox.className = "lumo-agent-evidence";
      evidence.forEach(function (item) {
        var row = document.createElement("div");
        row.className = "lumo-agent-evidence-row";
        var dates = item.as_of && typeof item.as_of === "object" ? Object.keys(item.as_of).filter(function (key) {
          return item.as_of[key] !== null && item.as_of[key] !== "";
        }).map(function (key) {
          return key + " " + String(item.as_of[key]);
        }).join(" · ") : "";
        var coverage = item.coverage && Object.keys(item.coverage).length ? JSON.stringify(item.coverage) : "";
        var nature = {
          historical_snapshot: "历史快照",
          live_quote: "实时行情",
          reference_data: "参考数据",
          mixed: "混合时点",
          not_available: "数据不可用"
        }[item.data_nature] || item.data_nature || "";
        var status = { ok: "已返回", limited: "覆盖有限", no_data: "无数据", error: "查询错误" }[item.status] || item.status || "";
        row.textContent = [item.label || (item.skill + "/" + item.function), status, nature, dates,
          item.source ? "来源 " + item.source : "", coverage ? "覆盖 " + coverage : ""]
          .filter(Boolean).join(" · ");
        evidenceBox.appendChild(row);
        if (Array.isArray(item.limitations)) item.limitations.forEach(function (limitation) {
          var note = document.createElement("div");
          note.className = "lumo-agent-evidence-row";
          note.textContent = "说明：" + limitation;
          evidenceBox.appendChild(note);
        });
      });
      article.appendChild(evidenceBox);
    }

    messages.appendChild(article);
    scrollToBottom();
    return article;
  }

  function showWelcome() {
    var welcome = document.createElement("div");
    welcome.className = "lumo-agent-welcome";
    welcome.textContent = "桌宠停在可查询的菜单上时优先查询该菜单；拖到其他位置即可查询全部已接入数据集。";
    messages.appendChild(welcome);
  }

  function renderHistory() {
    messages.textContent = "";
    if (!history.length) return showWelcome();
    history.forEach(function (item) { appendMessage(item.role, item.content, item.evidence); });
  }

  function pageFilters(targetPage) {
    if (targetPage !== currentPage) return {};
    var allowed = { section: 1, date: 1, start: 1, end: 1, code: 1, stock: 1, board: 1, board_name: 1 };
    var filters = {};
    var params = new URLSearchParams(window.location.search);
    Object.keys(allowed).forEach(function (key) {
      var value = params.get(key);
      if (value) filters[key] = value;
      var field = document.querySelector('[name="' + key + '"]');
      if (!filters[key] && field && field.value) filters[key] = field.value;
    });
    var shortTermDate = document.getElementById("stDate");
    if (!filters.date && shortTermDate && shortTermDate.value) filters.date = shortTermDate.value;
    return filters;
  }

  function renderContext() {
    if (context.scope === "page") {
      contextLabel.textContent = "菜单优先 · " + context.title;
      contextBadge.classList.add("is-page");
      toggle.setAttribute("aria-label", "打开智能体桌宠，当前优先菜单：" + context.title);
      toggle.title = "当前优先：" + context.title + "；拖到其他位置切换全局模式";
    } else {
      contextLabel.textContent = "全局模式 · 全部已接入数据集";
      contextBadge.classList.remove("is-page");
      toggle.setAttribute("aria-label", "打开智能体桌宠，当前为全局模式");
      toggle.title = "全局模式：查询全部已接入数据集；拖动到可查询的侧栏菜单可优先查询该菜单";
    }
    menuLinks.forEach(function (link) {
      link.classList.toggle("agent-context-active", context.scope === "page" && link.dataset.agentMenu === context.page);
    });
  }

  function setContext(link) {
    var next = link ? {
      scope: "page",
      page: link.dataset.agentMenu || "features",
      title: link.dataset.agentTitle || link.getAttribute("title") || "当前菜单"
    } : { scope: "all", page: "features", title: "全部已接入数据集" };
    var nextKey = next.scope === "page" ? "page:" + next.page : "all";
    if (nextKey === contextKey) return;
    context = next;
    contextKey = nextKey;
    history = readHistory(contextKey);
    renderContext();
    renderHistory();
  }

  function menuUnderPet() {
    var rect = toggle.getBoundingClientRect();
    var x = rect.left + rect.width / 2;
    var y = rect.top + rect.height / 2;
    for (var i = 0; i < menuLinks.length; i += 1) {
      var menu = menuLinks[i];
      var bounds = menu.getBoundingClientRect();
      if (bounds.width > 0 && bounds.height > 0 && x >= bounds.left && x <= bounds.right && y >= bounds.top && y <= bounds.bottom) return menu;
    }
    return null;
  }

  function updateContextFromPosition() { setContext(menuUnderPet()); }

  function savePosition() {
    try {
      var rect = toggle.getBoundingClientRect();
      localStorage.setItem(positionKey, JSON.stringify({ left: rect.left, top: rect.top }));
    } catch (_error) {}
  }

  function placePet(left, top, persist) {
    var rect = toggle.getBoundingClientRect();
    var maxLeft = Math.max(8, window.innerWidth - rect.width - 8);
    var maxTop = Math.max(8, window.innerHeight - rect.height - 8);
    var nextLeft = Math.max(8, Math.min(Number(left) || 0, maxLeft));
    var nextTop = Math.max(8, Math.min(Number(top) || 0, maxTop));
    toggle.style.left = nextLeft + "px";
    toggle.style.top = nextTop + "px";
    toggle.style.right = "auto";
    toggle.style.bottom = "auto";
    if (persist) savePosition();
  }

  function restorePetPosition() {
    try {
      var saved = JSON.parse(localStorage.getItem(positionKey) || "null");
      if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) placePet(saved.left, saved.top, false);
    } catch (_error) {}
    updateContextFromPosition();
  }

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      positionPanel();
      input.focus();
    }
  }

  function positionPanel() {
    var pet = toggle.getBoundingClientRect();
    var panelRect = panel.getBoundingClientRect();
    var gap = 12;
    var left = pet.right + gap;
    if (left + panelRect.width > window.innerWidth - 8) left = pet.left - panelRect.width - gap;
    if (left < 8 || left + panelRect.width > window.innerWidth - 8) left = (window.innerWidth - panelRect.width) / 2;
    var top = pet.top + pet.height / 2 - panelRect.height / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - panelRect.width - 8));
    top = Math.max(8, Math.min(top, window.innerHeight - panelRect.height - 8));
    panel.style.left = left + "px";
    panel.style.top = top + "px";
  }

  toggle.addEventListener("pointerdown", function (event) {
    if (event.button !== undefined && event.button !== 0) return;
    var rect = toggle.getBoundingClientRect();
    drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      startLeft: rect.left,
      startTop: rect.top,
      moved: false
    };
    if (toggle.setPointerCapture) toggle.setPointerCapture(event.pointerId);
  });

  toggle.addEventListener("pointermove", function (event) {
    if (!drag || drag.pointerId !== event.pointerId) return;
    var deltaX = event.clientX - drag.startX;
    var deltaY = event.clientY - drag.startY;
    if (!drag.moved && Math.sqrt(deltaX * deltaX + deltaY * deltaY) > 5) {
      drag.moved = true;
      toggle.classList.add("is-dragging");
      toggle.setAttribute("aria-grabbed", "true");
    }
    if (!drag.moved) return;
    event.preventDefault();
    placePet(drag.startLeft + deltaX, drag.startTop + deltaY, false);
    updateContextFromPosition();
    if (!panel.hidden) positionPanel();
  });

  function finishDrag(event) {
    if (!drag || (event && drag.pointerId !== event.pointerId)) return;
    if (drag.moved) {
      suppressClick = !(event && event.type === "pointercancel");
      toggle.classList.remove("is-dragging");
      toggle.removeAttribute("aria-grabbed");
      savePosition();
      updateContextFromPosition();
      if (!panel.hidden) positionPanel();
    }
    drag = null;
  }

  toggle.addEventListener("pointerup", finishDrag);
  toggle.addEventListener("pointercancel", finishDrag);
  toggle.addEventListener("lostpointercapture", finishDrag);
  toggle.addEventListener("click", function (event) {
    if (suppressClick) {
      suppressClick = false;
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    setOpen(panel.hidden);
  });
  if (closeButton) closeButton.addEventListener("click", function () { setOpen(false); toggle.focus(); });
  if (clearButton) clearButton.addEventListener("click", function () {
    history = [];
    saveHistory(contextKey, history);
    renderHistory();
    input.focus();
  });

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    var question = input.value.trim();
    if (!question || submit.disabled) return;
    var requestKey = contextKey;
    var requestContext = { scope: context.scope, page: context.page };
    var priorHistory = history.slice(-8);
    appendMessage("user", question);
    history.push({ role: "user", content: question });
    saveHistory(contextKey, history);
    input.value = "";
    submit.disabled = true;
    submit.textContent = "查询中…";
    panel.setAttribute("aria-busy", "true");
    var loading = appendMessage("assistant", "正在规划只读查询并读取本地数据…");
    try {
      var response = await fetch("/api/agent/query", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question: question,
          scope: requestContext.scope,
          page: requestContext.scope === "page" ? requestContext.page : "features",
          filters: requestContext.scope === "page" ? pageFilters(requestContext.page) : {},
          history: priorHistory
        })
      });
      var payload = await response.json();
      if (loading.isConnected) loading.remove();
      if (!response.ok || !payload.success) throw new Error(payload.error || "查询失败，请稍后重试。");
      var answer = payload.answer || "查询完成。";
      var evidence = payload.evidence || [];
      var storedHistory = requestKey === contextKey ? history : readHistory(requestKey);
      storedHistory.push({ role: "assistant", content: answer, evidence: evidence });
      saveHistory(requestKey, storedHistory);
      if (requestKey === contextKey) {
        history = storedHistory;
        appendMessage("assistant", answer, evidence);
      }
    } catch (error) {
      if (loading.isConnected) loading.remove();
      var errorText = error && error.message ? error.message : "请求失败，请检查网络后重试。";
      var errorHistory = requestKey === contextKey ? history : readHistory(requestKey);
      errorHistory.push({ role: "assistant", content: errorText });
      saveHistory(requestKey, errorHistory);
      if (requestKey === contextKey) {
        history = errorHistory;
        appendMessage("assistant", errorText, [], true);
      }
    } finally {
      submit.disabled = false;
      submit.textContent = "查询";
      panel.removeAttribute("aria-busy");
      input.focus();
    }
  });

  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  window.addEventListener("resize", function () {
    var rect = toggle.getBoundingClientRect();
    placePet(rect.left, rect.top, true);
    updateContextFromPosition();
    if (!panel.hidden) positionPanel();
  });
  window.addEventListener("scroll", updateContextFromPosition, true);

  history = readHistory(contextKey);
  renderContext();
  renderHistory();
  restorePetPosition();
})();
