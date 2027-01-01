/* 两个入口共用的离线复核。信号和年度结果来自归档，切换方案不会更改组合配置。 */
(() => {
  "use strict";
  const panel = document.getElementById("cycleResearch");
  if (!panel) return;
  const find = key => panel.querySelector("[data-cycle-" + key + "]");
  const year = find("year"), plan = find("plan"), date = find("date"), style = find("style");
  const body = find("body"), previous = find("prev"), refresh = find("refresh"), status = find("status");
  const fill = find("fill"), link = find("link"), feedback = find("feedback");
  const pool = document.querySelector('#opportunityForm input[name="stock_codes"]');
  const regime = {risk_on:"强势", neutral:"中性", recovery:"修复", risk_off:"偏弱", halt:"暂停新增"};
  const points = value => value.toFixed(value !== 0 && Math.abs(value) < .01 ? 4 : 2);
  const pct = value => Number.isFinite(value) ? points(100 * value) + "%" : "—";
  const money = new Intl.NumberFormat("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
  let data, pending = false, codes = [];

  function difference(value, base) {
    if (!Number.isFinite(value) || !Number.isFinite(base)) return "—";
    const diff = (value - base) * 100;
    return (diff > 0 ? "+" : "") + points(diff) + " 个百分点";
  }

  function el(tag, text, className) {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function annual() {
    const table = find("annual");
    table.replaceChildren();
    const records = data.years.filter(item => item.year === year.value);
    records.sort((a, b) => Number(b.plan === "base") - Number(a.plan === "base"));
    const base = records[0].summary;
    const delta = find("delta");
    delta.hidden = plan.value === "base";
    for (const row of records) {
      const tr = table.insertRow();
      const s = row.summary;
      const caption = data.names[row.plan] + (row.plan === "base" ? "（基准）" : "");
      tr.insertCell().textContent = caption;
      if (row.plan === plan.value) {
        tr.style.background = "var(--surface-tint)";
        tr.style.fontWeight = "700";
        tr.setAttribute("aria-current", "true");
        const training = row.plan === "rolling" && row.train_end ? "训练截至 " + row.train_end : "";
        status.textContent = [row.year + " 年历史回测", row.source, row.params, training,
          "仅供事后复核，非实时信号或收益预测"].filter(Boolean).join(" · ");
        delta.textContent = [caption + " 相对基准", "胜率 " + difference(s.win_rate, base.win_rate),
          "收益率 " + difference(s.account_return, base.account_return)].join(" · ");
      }
      const end = Number.isFinite(s.end_value) ? money.format(s.end_value) : "—";
      for (const metric of [s.n, pct(s.win_rate), pct(s.account_return), pct(s.max_dd), end, pct(s.capital_utilization)]) {
        tr.insertCell().textContent = metric;
      }
    }
  }

  function candidates() {
    const list = find("list");
    list.replaceChildren();
    const all = data.plans[plan.value].candidates;
    const rows = all.filter(row => !style.value || row.style === style.value);
    if (!rows.length) {
      list.textContent = "本方案在该信号日没有候选，可切换方案或查看上一个有信号的日期。";
      return;
    }
    const wrap = el("div", "", "table-wrap");
    const table = el("table", "", "comparison-table");
    table.setAttribute("aria-label", "信号日候选排名");
    const head = table.createTHead().insertRow();
    for (const label of ["组合排名 · 股票", "策略内排名", "相对评分", "排序依据"]) {
      head.append(el("th", label));
    }
    const tbody = table.createTBody();
    for (const item of rows) {
      const tr = tbody.insertRow();
      const stock = tr.insertCell();
      stock.append(el("b", item.rank + ". " + item.name),
        el("div", item.code + " " + (item.industry || ""), "panel-meta"));
      const branch = tr.insertCell();
      branch.append(el("span", item.style), el("div", "第 " + item.style_rank + " 名", "panel-meta"));
      const score = tr.insertCell();
      score.append(el("div", Number.isFinite(item.score) ? item.score.toFixed(2) : "沿用原榜"));
      if (item.rank <= 5) score.append(el("span", "观察池", "pill"));
      const why = tr.insertCell();
      why.style.cssText = "text-align:left;white-space:normal;min-width:12em;line-height:1.65;overflow-wrap:anywhere";
      why.textContent = item.reason || "—";
    }
    wrap.append(table);
    list.append(wrap);
  }

  function render() {
    annual();
    const active = data.plans[plan.value];
    const items = active.candidates;
    const groups = [...new Set(items.map(row => row.style))];
    style.replaceChildren(new Option("全部策略 · " + items.length + " 只", ""),
      ...groups.map(group => new Option(group + " · " + items.filter(c => c.style === group).length + " 只", group)));
    const earlier = data.previous[plan.value];
    previous.disabled = !earlier;
    previous.title = earlier || "没有更早的候选名单";
    const coverage = Number.isFinite(data.universe) ? "有效股票池 " + data.universe + " 只" : "";
    find("market").textContent = [data.day + " 收盘", data.source, "市场状态 " + (regime[data.regime] || "未记录"),
      coverage, data.names[plan.value]].filter(Boolean).join(" · ");
    find("rules").textContent = active.params;
    codes = [...new Set(items.slice(0, 5).map(c => c.code).filter(c => /^[0-9]{6}$/.test(c)))];
    if (link) {
      const args = new URLSearchParams({date:data.day, plan:plan.value});
      link.href = "/desktop/workbench#cycleResearch?" + args;
      feedback.textContent = "跳转后可手动追加观察池，不会修改当前组合。";
    }
    if (fill) {
      fill.disabled = !pool || !codes.length;
      feedback.textContent = "按组合总排名追加，保留原代码。需手动启动机会挖掘。";
    }
    candidates();
  }

  async function load(day = "", requested = plan.value || "rolling") {
    if (pending) return;
    pending = true;
    data = null;
    codes = [];
    body.hidden = year.disabled = plan.disabled = refresh.disabled = true;
    status.textContent = "读取本地研究归档…";
    try {
      const url = "/api/portfolio/cycles" + (day ? "?date=" + encodeURIComponent(day) : "");
      const response = await fetch(url, {cache:"no-store"});
      const result = await response.json();
      if (!response.ok || !result.available) {
        status.textContent = result.message || "暂无跨周期组合研究归档。";
        return;
      }
      data = result;
      const years = [...new Set(data.dates.map(d => d.slice(0, 4)))];
      year.replaceChildren(...years.map(y => new Option(y + " 年", y)));
      year.value = data.day.slice(0, 4);
      plan.replaceChildren(...Object.entries(data.names).map(([k, v]) => new Option(v, k)));
      plan.value = Object.hasOwn(data.names, requested) ? requested : "rolling";
      date.replaceChildren(...data.dates.filter(d => d.startsWith(year.value)).map(d => new Option(d, d)));
      date.value = data.day;
      render();
      body.hidden = year.disabled = plan.disabled = false;
    } catch {
      data = null;
      status.textContent = "归档读取失败，请重新读取。";
    } finally {
      pending = refresh.disabled = false;
    }
  }

  refresh.addEventListener("click", () => load());
  year.addEventListener("change", () => load(data.dates.find(d => d.startsWith(year.value))));
  date.addEventListener("change", () => load(date.value));
  previous.addEventListener("click", () => load(data.previous[plan.value]));
  plan.addEventListener("change", render);
  style.addEventListener("change", candidates);
  fill?.addEventListener("click", () => {
    if (!data || !pool || fill.disabled) return;
    const existing = new Set(pool.value.match(/[0-9]+/g) || []);
    const added = codes.filter(code => !existing.has(code));
    if (!added.length) {
      feedback.textContent = "观察池代码均已存在，没有重复添加。";
      return;
    }
    const separator = pool.value.trim() && !/[,，;；、]\s*$/.test(pool.value) ? "," : "";
    pool.value += separator + added.join(",");
    pool.dispatchEvent(new Event("input", {bubbles:true}));
    feedback.textContent = data.day + " 观察池已追加 " + added.join("、") + "，未提交。";
  });
  panel.addEventListener("toggle", () => {
    find("caption").textContent = panel.open ? "历史研究 · 收起 ▴" : "历史研究 · 展开复核 ▾";
    if (panel.open && !data) load();
  });
  if (pool && location.hash.startsWith("#cycleResearch?")) {
    const args = new URLSearchParams(location.hash.split("?")[1]);
    panel.open = true;
    load(args.get("date") || "", args.get("plan")).then(() => panel.scrollIntoView({block:"start"}));
  }
})();
