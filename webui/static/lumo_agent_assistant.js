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
  var scopeSelect = document.getElementById("lumoAgentScope");
  if (!toggle || !panel || !form || !input || !messages) return;

  var currentPage = document.body.dataset.page || "features";
  var modelEnabled = !document.currentScript || document.currentScript.dataset.modelEnabled !== "0";
  var following = true;
  var shortcuts = document.getElementById("lumoAgentShortcuts");
  var context = { scope: "all", page: "features", title: "全部已接入数据集", area: "" };
  var contextKey = "all";
  var history = [];
  var positionKey = "lumo-agent-pet-position";
  var drag = null;
  var suppressClick = false;
  var menuLinks = Array.prototype.slice.call(document.querySelectorAll("[data-agent-menu]"));
  var shortTermAreas = [
    [".st-sector-panel", "sector_radar", "板块异动雷达"],
    [".st-emotion", "emotion", "当日封板情绪"],
    [".st-stock-panel", "stock_alerts", "个股异动"],
    [".st-scene-panel", "relation_scene", "短线关联态势"],
    [".st-buy-panel", "big_buys", "大单买入监控"],
    [".st-heat-panel", "hot_stocks", "股票热度排行"],
    [".st-rapid-panel", "popularity_rises", "人气快速攀升"],
    [".st-sell-panel", "big_sells", "大笔卖出监控"],
    [".st-matrix-panel", "signal_matrix", "板块信号矩阵"],
    [".st-news-panel", "news", "市场快讯流"]
  ];
  shortTermAreas.forEach(function (definition) {
    var element = document.querySelector(definition[0]);
    if (!element) return;
    element.dataset.agentArea = definition[1];
    element.dataset.agentAreaTitle = definition[2];
  });
  Array.prototype.forEach.call(document.querySelectorAll(".st-limit-panel"), function (element, index) {
    element.dataset.agentArea = index === 0 ? "limit_up" : "limit_down";
    element.dataset.agentAreaTitle = index === 0 ? "当日涨停股票" : "当日跌停股票";
  });
  var contextZones = Array.prototype.slice.call(document.querySelectorAll("[data-agent-area]"));
  var shortTermDrawer = document.getElementById("stDrawer");
  if (shortTermDrawer) contextZones.push(shortTermDrawer);

  function populateScopeOptions() {
    if (!scopeSelect) return;
    var selectedValue = scopeSelect.value;
    var pageOptions = new Map();
    menuLinks.forEach(function (menu) {
      var page = menu.dataset.agentMenu;
      if (page && !pageOptions.has(page)) {
        pageOptions.set(page, menu.dataset.agentTitle || menu.textContent.trim() || page);
      }
    });
    if (!pageOptions.has(currentPage)) {
      var currentPageTitle = currentPage === "short_term" ? "短线作战大屏" : currentPage;
      pageOptions.set(currentPage, currentPageTitle);
    }
    scopeSelect.textContent = "";
    var autoOption = document.createElement("option");
    autoOption.value = "auto";
    autoOption.textContent = "跟随页面 · " + context.title;
    scopeSelect.appendChild(autoOption);
    var allOption = document.createElement("option");
    allOption.value = "all";
    allOption.textContent = "全部已接入数据集";
    scopeSelect.appendChild(allOption);
    pageOptions.forEach(function (title, page) {
      var option = document.createElement("option");
      option.value = "page:" + page;
      option.textContent = title;
      scopeSelect.appendChild(option);
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-agent-area]"), function (zone) {
      var page = zone.dataset.agentPage || currentPage;
      if (page !== currentPage || !zone.dataset.agentArea) return;
      var value = "area:" + page + ":" + zone.dataset.agentArea;
      if (Array.prototype.some.call(scopeSelect.options, function (option) { return option.value === value; })) return;
      var option = document.createElement("option");
      option.value = value;
      option.textContent = zone.dataset.agentAreaTitle || "当前模块";
      scopeSelect.appendChild(option);
    });
    if (context.scope === "page" && context.area) {
      var currentAreaValue = "area:" + context.page + ":" + context.area;
      if (!Array.prototype.some.call(scopeSelect.options, function (option) { return option.value === currentAreaValue; })) {
        var currentAreaOption = document.createElement("option");
        currentAreaOption.value = currentAreaValue;
        currentAreaOption.textContent = context.title;
        scopeSelect.appendChild(currentAreaOption);
      }
    }
    if (Array.prototype.some.call(scopeSelect.options, function (option) { return option.value === selectedValue; })) {
      scopeSelect.value = selectedValue;
    }
  }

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
        if (!item || (item.role !== "user" && item.role !== "assistant") || typeof item.content !== "string") {
          return false;
        }
        if (item.role === "user") return true;
        return !/(内部推演|推理过程|思维链|reasoning_content|chain\.of\.thought|status\s+error|data\s+null|\bnull\b|\b(?:amount|open|high|low|close|volume|vol|error|status|coverage)\b|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b|```)/i.test(item.content);
      }).map(function (item) {
        return { role: item.role, content: item.content, evidence: Array.isArray(item.evidence) ? item.evidence.slice(0, 3) : [] };
      }).slice(-24) : [];
    } catch (_error) { return []; }
  }

  function saveHistory(key, items) {
    try { sessionStorage.setItem(historyStorageKey(key), JSON.stringify(items.slice(-24))); } catch (_error) {}
  }

  function collectPageDisplay() {
    if (context.page !== currentPage) return "";
    var source = document.querySelector(".content") || document.querySelector("main");
    var modal = activeModalContext();
    if (context.area === "stock_context" || context.area === "stock_kline") {
      if (!modal || modal.area !== context.area || modal.code !== context.entity) return "";
      source = modal.element;
      if (modal.area === "stock_context") {
        source = Array.from(source.querySelectorAll("[data-suite-pane]")).find(function (pane) {
          return pane.dataset.suitePane === modal.section && !pane.classList.contains("hidden");
        });
      }
    } else if (["settings", "stock_journal", "paper_trading", "reports", "about"].includes(currentPage)) {
      return "";
    } else if (context.area) {
      source = contextZones.find(function (zone) {
        return zone.dataset.agentArea === context.area && zone.getClientRects().length;
      });
      if (shortTermDrawer && shortTermDrawer.open && shortTermDrawer.dataset.agentArea === context.area) source = shortTermDrawer;
    }
    if (!source || !source.getClientRects().length) return "";
    var copy = source.cloneNode(true);
    var originalElements = [source].concat(Array.prototype.slice.call(source.querySelectorAll("*")));
    var copiedElements = [copy].concat(Array.prototype.slice.call(copy.querySelectorAll("*")));
    originalElements.forEach(function (element, index) {
      var style = window.getComputedStyle(element);
      if (element.hidden || element.getAttribute("aria-hidden") === "true" ||
          style.display === "none" || style.visibility === "hidden") {
        copiedElements[index].remove();
      }
    });
    copy.querySelectorAll(
      ".topbar, nav, button, input, select, textarea, script, style, form, [contenteditable], .modal-backdrop, " +
      ".lumo-agent-panel, [hidden], [aria-hidden='true']"
    ).forEach(function (element) { element.remove(); });
    copy.querySelectorAll("p, div, li, tr, h2, h3, h4").forEach(function (node) { node.append("\n"); });
    copy.querySelectorAll("td, th, span").forEach(function (node) { node.append(" "); });
    return String(copy.innerText || copy.textContent || "")
      .replace(/[\t\u00a0 ]+/g, " ")
      .replace(/\n{3,}/g, "\n\n")
      .trim()
      .slice(0, 6000);
  }

  function formatCoverage(coverage) {
    if (!coverage || typeof coverage !== "object") return "";
    var labels = {
      rows: "记录数", tables: "数据表数", sections_with_data: "有数据模块",
      sections_total: "模块总数", available: "可用", total: "总数", fresh: "较新",
      stale: "过期", missing: "缺失", stocks: "股票数", days: "交易日数",
      amount_days: "成交额覆盖日数", pct_count: "涨跌幅覆盖数", flow_count: "资金流覆盖数"
    };
    return Object.keys(coverage).map(function (key) {
      var value = coverage[key];
      if (value === null || value === "" || typeof value === "object") return "";
      return (labels[key] || "覆盖项") + " " + String(value);
    }).filter(Boolean).join("、");
  }

  function sourceLabel(source) {
    return ({
      "market_daily": "指数日线历史快照",
      "moneyflow_dc(top_n=0)": "全市场涨跌幅历史快照",
      "moneyflow_dc": "个股资金流历史快照",
      "daily_basic": "估值与换手率历史快照",
      "ohlcv(1d,qfq)": "个股前复权日线历史快照",
      "financial_statement": "本地财报缓存",
      "dragon_tiger_inst": "龙虎榜机构席位历史记录",
      "ohlcv,daily_basic,moneyflow_dc,dragon_tiger_inst": "个股多来源历史事实",
      "hsgt_individual": "沪深港通持股历史快照",
      "top10_floatholders": "十大流通股东报告期数据",
      "stk_holdernumber": "股东户数报告期数据",
      "jgdy_detail": "机构调研历史记录",
      "fund_hold_detail": "基金持仓报告期数据",
      "inventory": "本地数据状态汇总",
      "sync_log": "数据源同步记录",
      "kv_cache,sentiment_cache": "本地缓存更新时间"
    })[source] || (source ? "本地业务数据" : "");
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
          var label = {date: "数据日期", quarter: "报告期"}[key] || "数据日期";
          return label + " " + String(item.as_of[key]);
        }).join(" · ") : "";
        var coverage = formatCoverage(item.coverage);
        var nature = {
          historical_snapshot: "历史快照",
          live_quote: "实时行情",
          reference_data: "参考数据",
          mixed: "混合时点",
          not_available: "数据不可用"
        }[item.data_nature] || "";
        var status = { ok: "已返回", limited: "覆盖有限", no_data: "无数据", error: "查询错误" }[item.status] || "";
        row.textContent = [item.label || "本地业务数据", status, nature, dates,
          item.source_label || sourceLabel(item.source), coverage]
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
    var local = context.page === "paper_trading" && !context.area;
    welcome.appendChild(document.createTextNode(local
      ? "可直接读取本地模拟盘，查询跟单、持仓、委托和成交。"
      : modelEnabled ? "当前查询「" + context.title + "」，可以直接提问或打开相关功能。"
        : "本地模式可打开页面、切换分析页签和查看模拟盘。更多问答可在后台配置中启用模型。"));
    var question = local ? "为什么自动跟单还没买入？"
      : !modelEnabled ? "打开模拟盘"
      : context.scope === "all" ? "最近各数据集的数据更新到哪天，来源是什么？"
      : ["settings", "reports", "stock_journal"].includes(context.page) && !context.area
        ? "查询「" + context.title + "」相关数据的最新日期和来源。"
        : "结合当前页面，解读「" + context.title + "」的关键数据和风险。";
    var suggestion = document.createElement("button");
    suggestion.id = "lumoAgentSuggestion";
    suggestion.type = "button";
    suggestion.className = "lumo-agent-suggestion";
    suggestion.textContent = question;
    suggestion.addEventListener("click", function () {
      input.value = question;
      input.focus();
    });
    welcome.appendChild(suggestion);
    messages.appendChild(welcome);
  }

  function renderHistory() {
    messages.textContent = "";
    if (!history.length) return showWelcome();
    history.forEach(function (item) { appendMessage(item.role, item.content, item.evidence); });
  }

  function activeModalContext() {
    var stockModal = document.getElementById("stockContextModal");
    var klineModal = document.getElementById("klineModal");
    var activeModal = stockModal && !stockModal.hidden ? stockModal : klineModal && !klineModal.hidden ? klineModal : null;
    if (!activeModal) return null;
    var areaElement = activeModal.querySelector("[data-agent-area]") || activeModal;
    var modalTitle = activeModal.querySelector("#stockContextMeta, #klineModalTitle");
    var text = modalTitle ? modalTitle.textContent || "" : "";
    var codeMatch = text.match(/(?:^|\D)(\d{6})(?!\d)/);
    var code = activeModal.dataset.agentCode || (codeMatch ? codeMatch[1] : "");
    var activeTab = stockModal && !stockModal.hidden
      ? stockModal.querySelector("[data-suite-tab][aria-selected='true']")
      : null;
    var area = areaElement.dataset.agentArea || (activeModal === stockModal ? "stock_context" : "stock_kline");
    var baseTitle = areaElement.dataset.agentAreaTitle || "个股上下文";
    var moduleTitle = [code, activeTab && activeTab.textContent.trim()]
      .filter(Boolean).join(" · ");
    return {
      code: code,
      stock: activeModal.dataset.agentStock || code,
      section: activeTab ? activeTab.dataset.suiteTab || "" : "",
      area: area,
      areaTitle: moduleTitle ? baseTitle + " · " + moduleTitle : baseTitle,
      element: areaElement
    };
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
      if (field && field.getClientRects().length && field.value) filters[key] = field.value;
    });
    var section = document.querySelector("[data-cap-tab]:not(.secondary), [data-fut-var]:not(.secondary), [data-pattern-tab].active");
    if (section) filters.section = section.dataset.capTab || section.dataset.futVar || section.dataset.patternTab;
    [["capitalDate", "date"], ["capitalStartDate", "start"], ["capitalEndDate", "end"],
      ["quantDateInput", "date"], ["futuresDate", "date"]].forEach(function (pair) {
      var field = document.getElementById(pair[0]);
      if (field && field.value && field.getClientRects().length) filters[pair[1]] = field.value;
    });
    var shortTermDate = document.getElementById("stDate");
    if (!filters.date && shortTermDate && shortTermDate.value) filters.date = shortTermDate.value;
    var modal = activeModalContext();
    if (modal && context.area === modal.area) {
      filters = {};
      if (modal.code) filters.code = modal.code;
      if (modal.stock) filters.stock = modal.stock;
      if (modal.section) filters.section = modal.section;
    }
    if (shortTermDrawer && shortTermDrawer.open && context.area === shortTermDrawer.dataset.agentArea) {
      if (shortTermDrawer.dataset.agentDate) filters.date = shortTermDrawer.dataset.agentDate;
      if (shortTermDrawer.dataset.agentCode) filters.code = shortTermDrawer.dataset.agentCode;
      if (shortTermDrawer.dataset.agentStock) filters.stock = shortTermDrawer.dataset.agentStock;
      if (shortTermDrawer.dataset.agentBoard) filters.board = shortTermDrawer.dataset.agentBoard;
      if (shortTermDrawer.dataset.agentBoardName) filters.board_name = shortTermDrawer.dataset.agentBoardName;
    }
    return filters;
  }

  function renderContext() {
    if (context.scope === "page") {
      toggle.setAttribute("aria-label", "打开智能体桌宠，当前优先菜单：" + context.title);
      toggle.title = "当前查询范围：" + context.title;
      input.placeholder = "例如：查询「" + context.title + "」的最新日期和来源";
    } else {
      toggle.setAttribute("aria-label", "打开智能体桌宠，当前为全局模式");
      toggle.title = "全局模式：查询全部已接入数据集";
      input.placeholder = "例如：600519 最近的日线和资金流情况？";
    }
    if (scopeSelect) scopeSelect.value = following ? "auto" : context.scope === "page"
      ? (context.area ? "area:" + context.page + ":" + context.area : "page:" + context.page)
      : "all";
    if (scopeSelect) scopeSelect.options[0].textContent = following ? "跟随页面 · " + context.title : "跟随页面";
    if (context.page === "paper_trading" && !context.area) input.placeholder = "例如：为什么自动跟单还没买入？";
    else if (!modelEnabled) input.placeholder = "例如：打开模拟盘，或打开 600519 个股分析";
    renderShortcuts();
    menuLinks.forEach(function (link) {
      link.classList.toggle("agent-context-active", !following && context.scope === "page" && link.dataset.agentMenu === context.page);
    });
    contextZones.forEach(function (zone) {
      zone.classList.toggle("agent-context-active", !following && context.scope === "page" && !!context.area && zone.dataset.agentArea === context.area);
    });
  }

  function setContext(target) {
    var targetData = target && target.dataset || {};
    var isZone = !!targetData.agentArea;
    var next = target ? {
      scope: "page",
      page: isZone ? (targetData.agentPage || currentPage) : (targetData.agentMenu || "features"),
      title: isZone
        ? (targetData.agentAreaTitle || "当前模块")
        : (targetData.agentTitle || (target.getAttribute && target.getAttribute("title")) || "当前菜单"),
      area: isZone ? (targetData.agentArea || "") : ""
    } : { scope: "all", page: "features", title: "全部已接入数据集", area: "" };
    var modalContext = activeModalContext();
    if (isZone && modalContext && target === modalContext.element) {
      next.area = modalContext.area;
      next.title = modalContext.areaTitle;
    }
    if (modalContext && next.area === modalContext.area) {
      next.title = modalContext.areaTitle;
      next.entity = modalContext.code;
      if (next.area === "stock_context") next.section = modalContext.section;
    }
    if (next.scope === "page" && isZone && target === shortTermDrawer) {
      next.section = target.dataset.agentCode || target.dataset.agentBoard || "";
    }
    var nextKey = next.scope === "page"
      ? "page:" + next.page + (next.area ? ":" + next.area : "") + (next.section ? ":" + next.section : "") + (next.entity ? ":" + next.entity : "")
      : "all";
    var keyChanged = nextKey !== contextKey;
    context = next;
    if (keyChanged) {
      contextKey = nextKey;
      history = readHistory(contextKey);
    }
    renderContext();
    if (keyChanged) renderHistory();
  }

  function selectScope() {
    if (!scopeSelect) return;
    following = scopeSelect.value === "auto";
    if (following) return updateScopeOptions();
    if (scopeSelect.value === "all") {
      setContext(null);
      return;
    }
    if (scopeSelect.value.indexOf("area:") === 0) {
      var areaSelection = scopeSelect.value.slice("area:".length);
      var separator = areaSelection.indexOf(":");
      var selectedPage = areaSelection.slice(0, separator);
      var selectedArea = areaSelection.slice(separator + 1);
      var areaTarget = Array.prototype.find.call(document.querySelectorAll("[data-agent-area]"), function (zone) {
        return (zone.dataset.agentPage || currentPage) === selectedPage && zone.dataset.agentArea === selectedArea;
      });
      if (areaTarget) {
        setContext(areaTarget);
        return;
      }
      var areaOption = scopeSelect.options[scopeSelect.selectedIndex];
      setContext({ dataset: { agentPage: selectedPage, agentArea: selectedArea, agentAreaTitle: areaOption ? areaOption.textContent : selectedArea } });
      return;
    }
    var page = scopeSelect.value.slice("page:".length);
    var menu = menuLinks.find(function (item) { return item.dataset.agentMenu === page; });
    if (menu) {
      setContext(menu);
      return;
    }
    var option = scopeSelect.options[scopeSelect.selectedIndex];
    setContext({ dataset: { agentMenu: page, agentTitle: option ? option.textContent : page } });
  }

  function updateScopeOptions() {
    populateScopeOptions();
    var modal = activeModalContext();
    if (following) {
      var menu = menuLinks.find(function (item) { return item.dataset.agentMenu === currentPage; });
      var title = currentPage === "short_term" ? "短线作战大屏" : (document.querySelector(".topbar h1")?.textContent || currentPage);
      var drawer = shortTermDrawer && shortTermDrawer.open && shortTermDrawer.dataset.agentArea ? shortTermDrawer : null;
      setContext(modal?.element || drawer || menu || {dataset:{agentMenu:currentPage, agentTitle:title}});
    } else if (modal && context.area === modal.area) {
      setContext(modal.element);
    } else if (["stock_context", "stock_kline"].includes(context.area) && context.entity) {
      selectScope();
    } else {
      renderContext();
    }
  }

  // 只响应用户明确输入的导航命令。模型输出不触发任何页面动作。
  function navigate(label) {
    var target = menuLinks.find(function (item) {
      return item.dataset.agentTitle === label || item.textContent.trim() === label;
    });
    if (target && activeModalContext()?.area !== "stock_context") {
      target.click();
      return true;
    }
    if (label === "跟单设置" && currentPage !== "short_term") {
      location.assign("/desktop/settings#autoFollowForm");
      return true;
    }
    var area = {持仓:"paperPositions", 委托:"paperOrders", 成交:"paperTrades", 跟单记录:"paperFollowDetails"}[label];
    if (area && currentPage === "paper_trading" && !activeModalContext()) {
      var section = document.getElementById(area);
      if (!section) return false;
      if (area === "paperFollowDetails") section.open = true;
      section.closest(".panel").scrollIntoView({block:"center"});
      setOpen(false);
      return true;
    }
    var modal = activeModalContext();
    if (modal && modal.area === "stock_context") {
      var tab = Array.from(modal.element.querySelectorAll("[data-suite-tab]")).find(function (item) {
        return !item.disabled && item.textContent.trim() === label;
      });
      if (tab) {
        tab.click();
        return true;
      }
    }
    if (target) {
      target.click();
      return true;
    }
    var match = label.match(/^(?:个股分析\s*)?(\d{6})(?:\s*个股分析)?$/);
    if (match && typeof window.openStockContext === "function") {
      window.openStockContext({stock_code:match[1]});
      return true;
    }
    return false;
  }

  function renderShortcuts() {
    if (!shortcuts) return;
    var modal = activeModalContext();
    var labels = modal?.area === "stock_context"
      ? ["综合总览", "操盘风控", "资金榜单", "财务三大表"]
      : modal?.code ? [modal.code + " 个股分析"]
      : currentPage === "paper_trading" ? ["持仓", "委托", "成交", "跟单设置"]
      : ["模拟盘", "自选", "条件选股"].filter(function (title) {
        return menuLinks.some(function (link) { return link.dataset.agentTitle === title && link.dataset.agentMenu !== currentPage; });
      });
    shortcuts.replaceChildren();
    labels.forEach(function (label) {
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      button.addEventListener("click", function () { navigate(label); });
      shortcuts.appendChild(button);
    });
  }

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
    if (!panel.hidden) positionPanel();
  });

  function finishDrag(event) {
    if (!drag || (event && drag.pointerId !== event.pointerId)) return;
    if (drag.moved) {
      suppressClick = !(event && event.type === "pointercancel");
      toggle.classList.remove("is-dragging");
      toggle.removeAttribute("aria-grabbed");
      savePosition();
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
  if (scopeSelect) scopeSelect.addEventListener("change", selectScope);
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
    var command = question.match(/^(?:请|帮我)?(?:打开|切到|切换到|跳转到|前往)\s*(.+?)[。！!]?$/);
    if (command && navigate(command[1])) {
      input.value = "";
      return;
    }
    var requestKey = contextKey;
    var requestContext = {
      scope: context.scope,
      page: context.page,
      area: context.scope === "page" ? context.area : ""
    };
    var priorHistory = context.page === "paper_trading" && !context.area ? [] : history.slice(-8);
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
          area: requestContext.area,
          filters: requestContext.scope === "page" ? pageFilters(requestContext.page) : {},
          display: requestContext.scope === "page" ? collectPageDisplay() : "",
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
    if (!panel.hidden) positionPanel();
  });

  ["stockContextModal", "klineModal"].forEach(function (id) {
    var modal = document.getElementById(id);
    if (modal) new MutationObserver(updateScopeOptions).observe(modal, {
      attributes: true,
      attributeFilter: ["hidden", "data-agent-code", "data-agent-stock"]
    });
  });
  if (shortTermDrawer) {
    new MutationObserver(updateScopeOptions).observe(shortTermDrawer, {
      attributes: true,
      attributeFilter: ["open", "data-agent-area", "data-agent-area-title", "data-agent-code", "data-agent-stock", "data-agent-board", "data-agent-board-name", "data-agent-date"]
    });
  }
  var stockContextModal = document.getElementById("stockContextModal");
  if (stockContextModal) new MutationObserver(updateScopeOptions).observe(stockContextModal, {
    subtree: true,
    attributes: true,
    attributeFilter: ["aria-selected"]
  });

  updateScopeOptions();
  restorePetPosition();
})();
