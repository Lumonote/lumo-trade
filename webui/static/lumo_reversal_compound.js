/* 独立归档、只读对照，切换期间不触发回测或表单操作。 */
(() => {
  "use strict";
  const panel = document.getElementById("reversalCompound");
  if (!panel) return;
  const find = key => panel.querySelector("[data-compound-" + key + "]");
  const period = find("period"), refresh = find("refresh"), status = find("status");
  const body = find("body"), results = find("results"), params = find("params");
  const modes = {
    carry: ["2023–2026 逐季滚动", "2023 年按原方案起步，2024–2025 年逐季更新，2026 年沿用 2025 年末锁定的参数，权益跨年承接。"],
    continuous: ["2023–2026 固定参数回放", "四年沿用 2025 年末锁定的参数，权益跨年承接。2023–2025 年包含事后选参，结果仅供回看。"],
    test: ["2026 独立留出", "使用 2025 年末锁定的参数，独立账户从 10 万元起算，不承接开发期资金。"]
  };
  const money = new Intl.NumberFormat("zh-CN", {minimumFractionDigits:2, maximumFractionDigits:2});
  const points = value => value.toFixed(value !== 0 && Math.abs(value) < .01 ? 4 : 2);
  const pct = value => Number.isFinite(value) ? points(value * 100) + "%" : "—";
  let data;

  function addRow(target, cells) {
    const row = target.insertRow();
    for (const text of cells) row.insertCell().textContent = text;
    return row;
  }

  function performanceRow(target, label, name, row) {
    return addRow(target, [label, name, money.format(row.start_value), money.format(row.end_value),
      pct(row.account_return), row.n, pct(row.win_rate), pct(row.max_dd)]);
  }

  function rotationReview(review) {
    const section = document.createElement("section");
    section.dataset.compoundRotation = "";
    section.className = "grid";
    section.style.cssText = "grid-template-columns:minmax(0,1fr);gap:8px;border-top:1px solid var(--line);padding-top:12px";
    const title = document.createElement("h3");
    title.className = "panel-title";
    title.textContent = "全市场滚动选股 · 仅供研究，未启用";
    const note = document.createElement("div");
    note.className = "panel-meta";
    note.style.overflowWrap = "anywhere";
    note.textContent = "2026 年锁定配置 · " + review.selected + "。项目此前已查看过 2026 年数据，独立账户仅指资金从 10 万元重新起算。";
    if (review.market) {
      note.append(document.createElement("br"),
        "大盘过滤（事后）在查看 2026 年结果后追加测试。沪深 300 跌破 60 日均线时暂停新开仓，规则未启用。");
    }
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    const table = document.createElement("table");
    table.className = "comparison-table";
    table.setAttribute("aria-label", "全市场滚动选股历史对照");
    table.append(results.closest("table").tHead.cloneNode(true));
    const rows = table.createTBody();
    for (const [mode, label] of Object.entries({carry:"2023–2026 滚动", test:"2026 独立"})) {
      performanceRow(rows, label, "原方案", review[mode].base);
      performanceRow(rows, label, "全市场选股", review[mode].opt);
      if (review.market) performanceRow(rows, label, "大盘过滤（事后）", review.market[mode]);
    }
    wrap.append(table);
    section.append(title, note, wrap);
    body.after(section);
  }

  function compare(label, base, opt, summary = false) {
    for (const [key, row] of Object.entries({base, opt})) {
      const name = key === "base" ? "原方案" : period.value === "carry" ? "逐季滚动" : "优化方案";
      const tr = performanceRow(results, label, name, row);
      if (summary) {
        tr.style.background = "var(--surface-tint)";
        tr.style.fontWeight = "700";
      }
    }
  }

  function render() {
    const rolling = period.value === "carry";
    const continuous = period.value !== "test";
    const {base, opt} = data[period.value];
    status.textContent = "2023–2025 开发期 · 2026 历史留出 · " + modes[period.value][1];
    results.replaceChildren();
    compare(continuous ? "四年累计" : "2026 独立", base.summary, opt.summary, true);
    if (continuous) {
      base.annual.forEach((row, i) => {
        const stage = rolling ? (row.year === "2023" ? " 起步" : " 逐季") : " 开发";
        compare(row.year + (row.year === "2026" ? " 留出" : stage), row, opt.annual[i]);
      });
    }
    const amount = opt.summary.end_value - base.summary.end_value;
    const diff = 100 * (opt.summary.account_return - base.summary.account_return);
    find("delta").textContent = (rolling ? "逐季滚动" : "优化方案") + "相对原方案 · 期末权益 " + (amount > 0 ? "+" : "")
      + money.format(amount) + " 元 · 复合收益率 " + (diff > 0 ? "+" : "") + points(diff) + " 个百分点";
    params.replaceChildren();
    for (const [key, name] of Object.entries({base:"原方案", opt:rolling ? "2026 锁定参数" : "优化方案"})) {
      const plan = data[key];
      addRow(params, [name, plan.period + " 日", plan.window + " 日", ...plan.weights.map(w => w + "%")]);
    }
  }

  async function load() {
    if (refresh.disabled) return;
    data = null;
    find("rotation")?.remove();
    period.replaceChildren();
    refresh.disabled = period.disabled = body.hidden = true;
    status.textContent = "读取滚动复利归档…";
    try {
      const response = await fetch("/api/portfolio/reversal-compound", {cache:"no-store"});
      const result = await response.json();
      if (response.ok && result.rotation) rotationReview(result.rotation);
      if (!response.ok || !result.available) {
        status.textContent = result.message || "暂无滚动复利归档。";
        return;
      }
      data = result;
      for (const [key, [label]] of Object.entries(modes)) {
        if (data[key]) period.add(new Option(label, key));
      }
      render();
      body.hidden = period.disabled = false;
    } catch {
      data = null;
      status.textContent = "滚动复利归档读取失败，请重新读取。";
    } finally {
      refresh.disabled = false;
    }
  }

  refresh.addEventListener("click", load);
  period.addEventListener("change", render);
  panel.addEventListener("toggle", () => {
    find("caption").textContent = panel.open ? "历史对照 · 收起 ▴" : "历史对照 · 展开复核 ▾";
    if (panel.open && !data) load();
  });

  // 同级独立入口，静态骨架不插入归档文本。所有动态值仅按纯文本展示。
  function setupDailyReview(anchor, leader = false) {
    const title = leader ? "龙头与趋势" : "市场环境选股";
    const prefix = leader ? "leader" : "regime";
    const endpoint = leader ? "/api/portfolio/leader-trend" : "/api/portfolio/regime-rotation";
    const root = document.createElement("details");
    root.id = leader ? "leaderTrend" : "regimeRotation";
    root.className = "panel";
    root.style.cssText = "scroll-margin-top:110px;min-width:0";
    root.innerHTML = `
      <summary class="panel-header" style="cursor:pointer;flex-wrap:wrap">
        <span class="panel-title">${title}</span>
        <span class="panel-meta" data-${prefix}-caption>历史模拟 · 展开复核 ▾</span>
      </summary>
      <div class="panel-body grid" style="grid-template-columns:minmax(0,1fr);gap:10px;overflow-wrap:anywhere">
        <div class="actions" style="margin-top:0">
          ${leader ? `<select class="canvas-date-select" style="width:auto;max-width:100%" aria-label="龙头与趋势研究版本" data-leader-version>
            <option value="default">首轮模拟 · 四项组合</option>
            <option value="profit10">探索 · 盈利超过10%延持</option>
            <option value="rank_only" selected>龙头＋行业重排 · 收益对照</option>
            <option value="weak">弱市防守 · 对比龙头行业重排</option>
            <option value="rebound">弱势反弹与分市场模型</option>
            <option value="payoff">盈亏比与动态预算</option>
          </select>` : ""}
          <select class="canvas-date-select" style="width:auto" aria-label="${title}归档日" data-${prefix}-date disabled></select>
          <button type="button" class="button secondary compact" data-${prefix}-prev disabled>上一日</button>
          <button type="button" class="button secondary compact" data-${prefix}-next disabled>下一日</button>
          <button type="button" class="button secondary compact" data-${prefix}-refresh>读取最新归档</button>
          ${leader ? `<button type="button" class="button secondary compact" data-${prefix}-buy disabled>上次拟买</button>
          <button type="button" class="button secondary compact" data-${prefix}-event disabled>上次持仓决策</button>` : ""}
        </div>
        <div class="panel-meta" role="status" data-${prefix}-status></div>
        <div class="grid" style="grid-template-columns:minmax(0,1fr);gap:10px" data-${prefix}-body hidden>
          <div class="grid" style="grid-template-columns:minmax(0,1fr);gap:10px" data-${prefix}-daily>
          <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,144px),1fr));gap:8px" data-${prefix}-state></div>
          <div class="panel-meta" data-${prefix}-policy></div>
          ${leader ? `
          <div class="panel-meta" data-leader-weak-note hidden>沪深 300 收盘低于自身 60 日均线时记为弱势。原名次取自龙头＋行业重排版，5 日和 20 日超额均相对沪深 300。到期、亏损退出和主动降仓的卖出计划均安排在下个交易日收盘执行，遇停牌或跌停顺延。</div>
          <div class="panel-meta" data-leader-rebound-note hidden>
            <span data-leader-model-status></span> 反弹仍属弱势。仓位上限只限制新买。提前退出要求个股风险分与含费净亏损同时达到阈值，并有有效报价。原名次来自龙头＋行业重排版，超额收益相对沪深 300。
            <details>
              <summary style="cursor:pointer">反弹条件与分市场模型 ▾</summary>
              沪深 300 低于 60 日均线时，统计四项条件。指数当天上涨、上涨家数占比至少 55%、大单及特大单净流入占成交额的比例较前日改善、跌停家数较前日减少或为零。指数必须上涨，且至少满足三项才判为反弹。能否新买再按当日配置判断。
              每个市场阶段独立训练岭回归模型。模型分位表示预测收益在当日候选中的相对排名。模型分位和个股独立风险分均按 100 分制显示，不代表上涨概率。
            </details>
          </div>
          <div class="panel-meta" data-leader-payoff-note hidden>
            动态预算只限制新买，已有持仓到期后计划卖出。下表的胜率与盈亏比为当日模型估计。通过筛选仍可能没有拟买预算。
            <details>
              <summary style="cursor:pointer">反弹延续与盈亏估计口径 ▾</summary>
              信号日后第 1 个交易日记作入场日。反弹延续要求之后 5 日中至少 3 日沪深 300 收盘高于入场日，且最后一天也高于入场日。
              行业扩散度为等权上涨的申万二级行业占比，仅计可交易非 ST 成员不少于 5 家的行业。
              二次确认要求指数站上 5 日均线、近 3 日至少 2 日收涨，当日至少半数行业上涨。
              个股模型按 0.3% 估算交易成本。盈亏比为预估平均盈利除以平均亏损幅度，净期望为胜率乘平均盈利减去亏损概率乘平均亏损幅度。最大不利幅度按入场后 5 日收盘估计。
              指数日波动率和账户回撤取最近 20 个交易日。单股风险预算按 5 日波动估算。
              原名次来自龙头＋行业重排版。模型未就绪时保留原排名。
            </details>
          </div>
          <div class="panel-title" data-${prefix}-decision></div>
          <div class="grid" style="grid-template-columns:minmax(0,1fr);gap:6px" data-${prefix}-events></div>
          <details class="panel-meta" data-leader-legacy-note>
            <summary style="cursor:pointer">候选重排与评分口径 ▾</summary>
            在基准前 12 名内按当日配置排序，保留原名次。龙头分取 5 日及 20 日收益、成交额、净流入率和距 20 日收盘高点的相对位置在同行中的平均分位。
            行业持续性分综合同行强度、上涨广度、资金及近 20 日跑赢市场的频率。强势天数指同行连续跑赢市场的天数，最多 20 日。同行指标剔除该股。
            两项评分均按 100 分制显示，同行不足 10 只时向 50 分调整。评分不代表上涨概率。
          </details>` : `
          <div class="grid" style="grid-template-columns:repeat(auto-fit,minmax(min(100%,126px),1fr));gap:8px" data-${prefix}-indicators></div>
          <div class="panel-meta" data-${prefix}-leaders></div>
          <details class="panel-meta">
            <summary style="cursor:pointer">指标与调仓规则 ▾</summary>
            成交额倍数比较非 ST 股票当日总成交额与此前 20 个交易日均额。资金净流入占比为大单及特大单净流入合计除以有资金数据的股票成交额。行业集中度为净流入前五的申万二级行业占全部正净流入行业的比例。
            目标仓位降至 30% 及以下时，若持仓超出目标，模拟账户在下一交易日安排减仓，遇停牌或跌停顺延。
          </details>`}
          <div class="panel-title" data-${prefix}-budget></div>
          <div class="table-wrap" data-${prefix}-list>
            <table class="comparison-table" aria-label="${title}排名与模拟预算">
              <thead><tr><th>排名 · 代码</th><th style="white-space:normal" data-${prefix}-score>${leader ? "龙头分 / 行业持续性分" : "行业"}</th><th>拟买预算（元）</th></tr></thead>
              <tbody data-${prefix}-candidates></tbody>
            </table>
          </div>
          <div class="panel-meta"><span data-${prefix}-account></span>预算在信号日收盘后确定，模拟成交受可用资金、持仓和交易限制影响。</div>
          </div>
          <div class="actions" style="margin-top:4px">
            <span class="panel-title">历史账户对比</span>
            <select class="canvas-date-select" aria-label="${title}对比区间" style="width:auto" data-${prefix}-period></select>
          </div>
          <div class="table-wrap">
            <table class="comparison-table" aria-label="${title}历史账户对照">
              <thead><tr><th>指标</th><th style="white-space:normal" data-${prefix}-base>机器学习＋<wbr>大盘过滤</th><th style="white-space:normal" data-${prefix}-plan>${leader ? "龙头与趋势" : "环境选股"}</th></tr></thead>
              <tbody data-${prefix}-results></tbody>
            </table>
          </div>
          ${leader ? `<div class="panel-meta" data-leader-attribution hidden>弱势日复利按前一交易日收盘状态归因。仅将前收盘处于弱势的交易日账户收益连乘，计入费用和空仓日。</div>` : ""}
          <div class="panel-meta" data-${prefix}-selected></div>
          <div class="panel-meta">滚动账户跨年承接权益，各年按本年期初计算。项目此前已查看过 2026 年行情，独立账户仅指资金从 10 万元重新起算。</div>
        </div>
      </div>`;
    anchor.after(root);
    const get = key => root.querySelector("[data-" + prefix + "-" + key + "]");
    const date = get("date"), prev = get("prev"), next = get("next"), latest = get("refresh");
    const range = get("period"), output = get("body"), message = get("status");
    const version = get("version");
    let snapshot;

    function metrics(container, entries, highlight = false) {
      container.replaceChildren();
      for (const [label, value] of entries) {
        const cell = document.createElement("div");
        if (highlight) cell.style.cssText = "padding:10px;border-radius:8px;background:var(--surface-tint)";
        const key = document.createElement("div"), amount = document.createElement("strong");
        key.className = "panel-meta";
        key.textContent = label;
        amount.style.fontSize = highlight ? "15px" : "13px";
        amount.textContent = value;
        cell.append(key, amount);
        container.append(cell);
      }
    }

    function history() {
      const table = get("results");
      table.replaceChildren();
      const value = range.value;
      const pair = ["base", "opt"].map(key => snapshot[value]?.[key].summary
        ?? snapshot.carry[key].annual.find(row => row.year === value));
      for (const [key, title, format] of [
        ["account_return", "收益率", pct], ["win_rate", "胜率", pct], ["max_dd", "最大回撤", pct],
        ["n", "平仓数", String], ["start_value", "期初（元）", money.format], ["end_value", "期末（元）", money.format]
      ]) addRow(table, [title, ...pair.map(row => format(row[key]))]);
      const weak = snapshot.weak?.[value];
      if (leader) get("attribution").hidden = !weak;
      if (weak) addRow(table, ["弱势日复利", pct(weak.base), pct(weak.opt)]);
    }

    const number = value => Number.isFinite(value) ? money.format(value) : "—";
    const score = value => (100 * value).toFixed(1);

    function regimeIndicators(day) {
      metrics(get("state"), [["市场环境", day.state], ["对应策略", day.style],
        ["目标仓位上限", day.target + "%"], ["收盘实际仓位", pct(day.exposure)],
        ["计划持有期", day.period ? day.period + " 个交易日" : "—"]], true);
      metrics(get("indicators"), [["沪深 300", number(day.index)], ["60 日均线", number(day.ma60)],
        ["上涨占比", pct(day.breadth)], ["涨停 / 跌停", (day.limit_up ?? "—") + " / " + (day.limit_down ?? "—")],
        ["成交额 / 20 日均额", day.turnover == null ? "—" : number(day.turnover) + " 倍"],
        ["资金净流入占比", pct(day.flow)], ["行业集中度", pct(day.concentration)]]);
      get("leaders").textContent = "净流入领先行业 · " + (day.leaders.join("、") || "—");
    }

    function leaderDecisions(day) {
      const rebound = day.version === "rebound";
      const payoff = day.version === "payoff";
      const weak = day.version === "weak" || rebound || payoff;
      get("weak-note").hidden = day.version !== "weak";
      get("rebound-note").hidden = !rebound;
      get("payoff-note").hidden = !payoff;
      get("legacy-note").hidden = payoff;
      get("score").textContent = payoff ? "预估胜率 / 盈亏比" : rebound ? "模型分位 / 风险分" : "龙头分 / 行业持续性分";
      get("base").textContent = weak ? "龙头＋行业重排" : "机器学习＋大盘过滤";
      get("plan").textContent = payoff ? "盈亏比与动态预算" : rebound ? "弱势反弹与分市场模型" : weak ? "弱市防守"
        : day.version === "rank_only" ? "龙头＋行业重排" : "龙头与趋势";
      const entries = [["新买状态", day.paused ? "暂停新买" : "允许新买"],
        ["收盘实际仓位", pct(day.exposure)], ["基础持有期", day.period + " 个交易日"],
        ["沪深 300", number(day.index)], ["60 日均线", number(day.ma60)]];
      if (payoff) {
        const {recovery, budget} = day;
        entries.unshift(["当日市场阶段", day.phase], ["反弹条件满足数", day.rebound + " / 4"],
          ["预估反弹延续概率", recovery.ready ? pct(recovery.prob) : "模型未就绪"],
          ["行业扩散度", pct(recovery.diffusion)], ["二次确认", recovery.confirm ? "已确认" : "未确认"],
          ["新买仓位上限", day.target + "%"], ["单股仓位上限", points(budget.stock) + "%"],
          ["单股风险预算", points(budget.risk) + "%"], ["指数日波动率", pct(day.volatility)],
          ["20 日账户回撤", pct(budget.dd)], ["回撤缩减预算", budget.cut ? "已触发" : "未触发"],
          ["当日收盘状态", day.state], ["前收盘归因", day.prior_state || "—"]);
      } else if (rebound) {
        get("model-status").textContent = day.model_ready
          ? "当日分市场模型已就绪。" : "当日分市场模型未就绪，沿用龙头＋行业重排版原排名。";
        entries.unshift(["当日市场阶段", day.phase], ["反弹条件满足数", day.rebound + " / 4"],
          ["当日收盘状态", day.state], ["前收盘归因", day.prior_state || "—"],
          ["新买仓位上限", day.target + "%"], ["个股风险阈值", day.risk_limit ? score(day.risk_limit) + " 分" : "关闭"],
          ["配套净亏损阈值", day.risk_limit && day.stop ? pct(day.stop) : "关闭"]);
      } else if (weak) entries.unshift(["当日收盘状态", day.state], ["前收盘归因", day.prior_state || "—"],
        ["目标仓位上限", day.target + "%"], ["亏损退出阈值", day.stop ? pct(day.stop) : "关闭"]);
      metrics(get("state"), entries, true);
      for (const key of ["buy", "event"]) {
        const button = get(key), earlier = day["previous_" + key];
        button.disabled = !earlier;
        button.title = earlier || "没有更早记录";
        button.onclick = earlier ? () => readDay(earlier) : null;
      }
      const events = get("events");
      events.replaceChildren();
      const held = day.events.filter(item => item.action === "延持").length;
      get("decision").textContent = day.events.length
        ? "当日持仓决策 · 延持 " + held + " 只 · 计划卖出 " + (day.events.length - held) + " 只"
        : "当日无延持或计划卖出记录";
      if (weak) get("decision").textContent = day.events.length
        ? "下个交易日收盘计划卖出 " + day.events.length + " 只" : "当日无计划卖出记录";
      for (const item of day.events) {
        const line = document.createElement("div");
        const action = document.createElement("strong");
        action.textContent = (item.action === "卖出" ? "计划卖出 " : "延持 ") + item.code;
        line.append(action, " · " + item.reason);
        events.append(line);
      }
    }

    function payoffCells(row, item) {
      const {payoff} = item;
      const detail = (cell, ...values) => {
        const line = document.createElement("div");
        line.className = "panel-meta";
        line.style.cssText = "display:flex;flex-wrap:wrap;justify-content:flex-end;column-gap:9px";
        for (const text of values) {
          const part = document.createElement("span");
          part.textContent = text;
          line.append(part);
        }
        cell.append(line);
      };
      detail(row.cells[2], item.eligible ? "通过筛选" : "未通过筛选");
      row.cells[1].textContent = payoff.ready ? pct(payoff.win) + " / " + points(payoff.ratio) + " 倍" : "模型未就绪";
      if (payoff.ready) {
        detail(row.cells[1], "平均盈利 " + pct(payoff.gain), "平均亏损 " + pct(payoff.loss));
        detail(row.cells[1], "净期望 " + pct(payoff.edge), "最大不利 " + pct(payoff.mae));
      }
    }

    function display(day) {
      const payoff = day.version === "payoff";
      const independent = payoff && range.value === "test";
      const summaryOnly = independent && !day.independent;
      get("daily").hidden = summaryOnly;
      if (leader) {
        for (const control of [date, prev, next, get("buy"), get("event")]) control.hidden = summaryOnly;
      }
      if (independent && day.independent) {
        const {amounts} = day.independent;
        day = {...day, ...day.independent, dates: day.independent_dates,
          candidates: day.candidates.map(item => ({...item, amount: amounts[item.code] ?? 0}))};
      }
      const dates = day.dates;
      date.replaceChildren(...dates.map(d => new Option(d, d)));
      date.value = day.day;
      prev.disabled = day.day === dates.at(-1);
      next.disabled = day.day === dates[0];
      message.textContent = day.day + (leader ? " 收盘 · 历史决策模拟" : " 收盘 · 历史模拟") + "，未启用，不触发跟单";
      const account = independent ? "2026 年独立账户" : "四年滚动账户";
      if (payoff) message.textContent = account + " · " + (summaryOnly
        ? "无独立逐日记录，仅展示历史模拟汇总，未启用，不触发跟单" : message.textContent);
      get("account").textContent = payoff ? "持仓决策和拟买预算来自" + account + "，计划卖出不代表已成交。"
        : leader ? "持仓决策、排名和预算均来自四年滚动模拟账户，不随下方区间切换。计划卖出不代表已成交。"
        : "排名和预算来自四年滚动模拟账户。";
      if (leader && day.version !== "default") {
        message.textContent += "。此版本在查看 2026 年结果后追加探索。";
        if (day.version === "rank_only") message.textContent += "仅调整排序，不延持，也不按跟踪回撤提前卖出。";
      }
      get("policy").hidden = !day.policy;
      get("policy").textContent = "当日配置 · " + day.policy;
      if (leader) leaderDecisions(day);
      else regimeIndicators(day);
      const rows = get("candidates");
      rows.replaceChildren();
      const buys = day.candidates.filter(item => item.amount > 0);
      const total = buys.reduce((sum, item) => sum + item.amount, 0);
      const plan = day.paused ? "暂停新买" : buys.length + " 只拟买";
      get("budget").textContent = "下一交易日拟买预算 · " + money.format(total) + " 元 · "
        + (day.candidates.length ? plan + " / " + day.candidates.length + " 只候选" : "当日无候选");
      get("list").hidden = !day.candidates.length;
      day.candidates.forEach((item, index) => {
        const row = addRow(rows, [(index + 1) + ". " + item.code, item.industry || "—",
          item.amount > 0 ? money.format(item.amount) : "未计划买入"]);
        row.cells[1].style.whiteSpace = "normal";
        if (leader) {
          const original = document.createElement("div"), streak = document.createElement("div");
          original.className = streak.className = "panel-meta";
          original.style.whiteSpace = "normal";
          original.textContent = "原第 " + item.original + " 名 · " + (item.industry || "—");
          streak.textContent = "强势 " + item.streak + " 天";
          row.cells[0].append(original);
          if (payoff) return payoffCells(row, item);
          row.cells[1].textContent = score(item.leader) + " / " + score(item.persistence);
          if (day.version === "rebound") {
            const detail = document.createElement("div");
            detail.className = "panel-meta";
            detail.textContent = "龙头 " + score(item.leader) + " · 持续 " + score(item.persistence);
            row.cells[1].textContent = (day.model_ready ? score(item.model) : "—") + " / " + score(item.risk);
            row.cells[1].append(detail);
          }
          row.cells[1].append(streak);
          if (day.version === "weak" || day.version === "rebound") {
            for (const span of [5, 20]) {
              const line = document.createElement("div");
              const excess = item["excess" + span];
              line.className = "panel-meta";
              line.textContent = span + " 日超额 " + (excess > 0 ? "+" : "") + pct(excess);
              row.cells[2].append(line);
            }
          }
        }
      });
      get("selected").textContent = "2026 年锁定参数 · " + day.selected;
      const oldRange = range.value;
      range.replaceChildren(new Option("四年滚动", "carry"), new Option("2026 年独立", "test"),
        ...day.carry.base.annual.map(r => new Option(r.year + " 年 · 滚动账户", r.year)));
      range.value = oldRange || "carry";
      history();
    }

    async function readDay(day = "", switching = false) {
      if (latest.disabled) return;
      snapshot = null;
      prev.disabled = next.disabled = latest.disabled = date.disabled = output.hidden = true;
      if (leader) version.disabled = get("buy").disabled = get("event").disabled = true;
      message.textContent = "读取历史模拟归档…";
      try {
        const query = new URLSearchParams();
        if (leader) query.set("version", version.value);
        if (day && !(version?.value === "payoff" && range.value === "test" && !day.startsWith("2026-"))) {
          query.set("date", day);
        }
        const request = () => fetch(endpoint + (query.toString() ? "?" + query : ""), {cache:"no-store"});
        let response = await request();
        if (switching && day && response.status === 400) {
          query.delete("date");
          response = await request();
        }
        let result = await response.json();
        if (leader && !switching && !day && !date.options.length && version.value === "rank_only"
            && response.ok && !result.available) {
          version.value = "default";
          query.set("version", version.value);
          response = await request();
          result = await response.json();
        }
        if (!response.ok || !result.available) {
          message.textContent = result.message || "暂无" + title + "模拟归档。";
          return;
        }
        snapshot = result;
        display(snapshot);
        if (switching && day && result.day !== day) message.textContent += " 该版本缺少所选日期，已显示最新归档。";
        output.hidden = date.disabled = false;
      } catch {
        snapshot = null;
        message.textContent = title + "模拟归档读取失败，请重新读取。";
      } finally {
        latest.disabled = false;
        if (leader) version.disabled = false;
      }
    }

    root.addEventListener("toggle", () => {
      get("caption").textContent = root.open ? "历史模拟 · 收起 ▴" : "历史模拟 · 展开复核 ▾";
      if (root.open && !snapshot) readDay();
    });
    date.addEventListener("change", () => readDay(date.value));
    prev.addEventListener("click", () => readDay(date.options[date.selectedIndex + 1].value));
    next.addEventListener("click", () => readDay(date.options[date.selectedIndex - 1].value));
    latest.addEventListener("click", () => readDay());
    range.addEventListener("change", () => {
      if (snapshot.version !== "payoff") return history();
      if (range.value === "test" && !snapshot.independent && snapshot.independent_dates.length) {
        return readDay(snapshot.independent_dates[0]);
      }
      display(snapshot);
    });
    if (leader) {
      version.addEventListener("change", () => readDay(date.value, true));
    }
    return root;
  }
  const regime = setupDailyReview(panel);
  setupDailyReview(regime, true);
})();
