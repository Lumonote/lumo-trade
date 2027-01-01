/* 历史强势反转名单。只在用户明确点击时追加表单内容，不触发挖掘或交易。 */
(() => {
  "use strict";
  const panel = document.getElementById("opportunityReversal");
  if (!panel) return;
  const find = name => panel.querySelector("[data-rv-" + name + "]");
  const date = find("date"), refresh = find("refresh"), previous = find("previous"), content = find("content");
  const state = find("state"), feedback = find("feedback"), fill = find("fill");
  const pool = document.querySelector('#opportunityForm input[name="stock_codes"]');
  const periods = panel.querySelectorAll("[data-rv-period]");
  const views = panel.querySelectorAll("[data-rv-view]");
  const regimes = {risk_on: "强势", neutral: "中性", risk_off: "偏弱", recovery: "修复", halt: "暂停"};
  let record, pending = false, period = 6, view = "selected", codes = [];

  function element(tag, text, style) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (style) node.className = style;
    return node;
  }

  function pressed(button, active) {
    button.classList.toggle("secondary", !active);
    button.setAttribute("aria-pressed", String(active));
  }

  function showRows(rows, emptyText) {
    const list = find("list");
    list.replaceChildren();
    if (!rows.length) {
      list.textContent = emptyText;
      return;
    }
    const observe = view === "feedback";
    const wrap = element("div", null, "table-wrap");
    const table = element("table", null, "comparison-table");
    table.setAttribute("aria-label", observe ? "120 日实验观察名单" : view === "original" ? "强势反转原榜" : "强势反转筛选结果");
    const header = table.createTHead().insertRow();
    const labels = observe ? ["股票 · 原排名", "观察状态", "主力净流入"] :
      ["股票 · 原排名", "状态", "质量分", "主力净流入", "筛选依据"];
    for (const text of labels) {
      header.append(element("th", text));
    }
    const body = table.createTBody();
    for (const item of rows) {
      const tr = body.insertRow();
      const title = tr.insertCell();
      title.append(element("b", item.name + " · " + item.original_rank),
        element("div", item.code + " " + (item.industry || ""), "panel-meta"));
      if (observe) {
        tr.insertCell().append(element("span", "原榜观察", "pill"));
      } else {
        tr.insertCell().append(element("span", item.status, item.status === "入选" ? "pill ok" : "pill warn"));
        const score = tr.insertCell();
        score.append(element("b", item.quality + " / 4"));
        if (Number.isFinite(item.peer_rank)) {
          score.append(element("div", "同行分位 " + (100 * item.peer_rank).toFixed(1) + "%", "panel-meta"));
        }
      }
      const flow = tr.insertCell();
      flow.append(element("span", Number.isFinite(item.flow) ? item.flow.toFixed(2) + " 万元" : "—"),
        element("div", "连续 " + item.streak + " 日", "panel-meta"));
      if (observe) continue;
      const why = tr.insertCell();
      why.style.cssText = "text-align:left;white-space:normal;min-width:12em;line-height:1.65;overflow-wrap:anywhere";
      why.textContent = item.reasons.join(" · ") || "—";
    }
    wrap.append(table);
    list.append(wrap);
  }

  function render() {
    if (!record) return;
    const plan = record.plans.find(p => p.period === period);
    const observe = view === "feedback";
    const original = [...plan.candidates].sort((a, b) => a.original_rank - b.original_rank);
    const available = Number.isFinite(plan.feedback_return) && typeof plan.feedback_ok === "boolean";
    const passed = available && plan.feedback_ok && plan.feedback_return > 0 && record.regime !== "halt";
    const selected = observe ? (passed ? original : []) : plan.candidates.filter(c => c.status === "入选");
    const rows = view === "original" ? original : selected;
    codes = [...new Set(selected.slice(0, 5).map(c => c.code).filter(c => /^[0-9]{6}$/.test(c)))];
    for (const button of periods) pressed(button, Number(button.dataset.rvPeriod) === period);
    for (const button of views) {
      const mode = button.dataset.rvView;
      pressed(button, view === mode);
      if (mode === "selected") button.textContent = "筛选结果 " + plan.qualified + " 只";
      if (mode === "original") button.textContent = "原榜 " + plan.n + " 只";
    }
    const earlier = (observe ? record.previous_feedback : record.previous)?.[period];
    previous.disabled = !earlier;
    previous.dataset.date = earlier || "";
    previous.textContent = observe ? "上一个观察日" : "上一个入选日";
    previous.title = earlier || "没有更早的对应名单";
    const meta = [record.day + " 历史名单", record.source, "持有 " + period + " 个交易日"];
    find("quality").hidden = observe;
    let empty = "该日原榜没有信号，可切换其他日期。";
    if (observe) {
      const change = available ? (100 * plan.feedback_return).toFixed(2) + "%" : "数据不足";
      const decision = !available ? "缺少完整记录" : record.regime === "halt" ? "原策略暂停新增" :
        plan.feedback_return <= 0 ? "净值涨幅未转正" : !passed ? "原策略未允许新增" : "通过观察条件";
      meta.push("120 日观察（实验）", "原策略含费净值涨幅 " + change, decision);
      find("rules").textContent = "截至名单日，独立原策略近 120 个交易日含费净值涨幅为正且允许新增时，按原榜顺序观察。不采用额外市场过滤、质量筛选或提前退出。";
      if (!passed) empty = "当日无观察名单。" + (!available ? "请检查历史窗口或重新生成归档。" : "");
    } else {
      const level = ["暂停新增", "仅温和档通过", "温和与严格档均通过"][record.level];
      meta.push(regimes[record.regime] || "市场状态待确认", level, plan.market_ok ? "本期通过市场条件" : "本期未通过市场条件");
      find("rules").textContent = plan.params + " · 训练截至 " + (plan.train_end || "未记录");
      if (original.length) empty = plan.market_ok ? "没有候选通过质量和资金条件，可切换到原榜逐项复核。" :
        "当日市场条件未通过，本期不产生入选名单。";
    }
    state.textContent = meta.join(" · ");
    fill.disabled = !pool || !codes.length || !(observe ? passed : plan.market_ok);
    fill.textContent = (observe ? "追加观察股至指定股票池" : "追加至指定股票池") + (codes.length ? "（" + codes.length + " 只）" : "");
    feedback.textContent = (observe ? "实验观察仅追加原榜前 5 只" : "只追加所选日期和周期的入选前 5 只") +
      "，保留原有代码。需手动启动机会挖掘。";
    showRows(rows, empty);
    content.hidden = false;
  }

  async function load(day = "") {
    if (pending) return;
    pending = true;
    record = null;
    codes = [];
    content.hidden = date.disabled = refresh.disabled = previous.disabled = fill.disabled = true;
    state.textContent = "正在读取本地历史名单…";
    try {
      const response = await fetch("/api/opportunity/reversal" + (day ? "?date=" + encodeURIComponent(day) : ""),
        {cache: "no-store"});
      const data = await response.json();
      if (!response.ok || !data.available) {
        state.textContent = data.message || "暂无可读取的历史名单。";
        return;
      }
      date.replaceChildren(...data.dates.map(d => new Option(d, d)));
      date.value = data.day;
      record = data;
      if (view !== "feedback") view = data.plans.find(p => p.period === period).qualified ? "selected" : "original";
      render();
    } catch {
      record = null;
      state.textContent = "历史名单读取失败，请重新读取归档。";
    } finally {
      pending = refresh.disabled = false;
      date.disabled = !date.value;
    }
  }

  panel.addEventListener("toggle", () => {
    find("title").textContent = panel.open ? "历史研究 · 收起 ▴" : "历史研究 · 展开复核 ▾";
    if (panel.open && !record) load();
  });
  date.addEventListener("change", () => load(date.value));
  refresh.addEventListener("click", () => load());
  previous.addEventListener("click", () => load(previous.dataset.date));
  for (const button of periods) button.addEventListener("click", () => {
    period = Number(button.dataset.rvPeriod);
    if (record) render();
    else for (const b of periods) pressed(b, b === button);
  });
  for (const button of views) button.addEventListener("click", () => {
    view = button.dataset.rvView;
    render();
  });
  fill.addEventListener("click", () => {
    if (!pool || !record || fill.disabled) return;
    const existing = new Set(pool.value.match(/[0-9]+/g) || []);
    const additions = codes.filter(c => !existing.has(c));
    if (additions.length) {
      const separator = pool.value.trim() && !/[,，;；、]\s*$/.test(pool.value) ? "," : "";
      pool.value += separator + additions.join(",");
      pool.dispatchEvent(new Event("input", {bubbles: true}));
    }
    const label = view === "feedback" ? "实验观察" : "入选";
    feedback.textContent = additions.length ?
      "已将 " + record.day + " " + label + "名单中的 " + additions.join("、") + " 追加至上方指定股票池，尚未提交。" :
      label + "代码已在指定股票池中，没有重复添加。";
  });
})();
