/* 个股工作台：分组导航与总览速读，复用原有分析与页签渲染。 */
(() => {
  "use strict";
  const groups = {
    overview: ["quick", "overview"],
    trend: ["market_cycle", "volume_price_game", "limit_up_screening", "quant_behavior"],
    capital: ["main_force_phase", "chip_structure", "main_force_deep", "capital_rankings", "chip_radar", "institutional_holdings"],
    fundamental: ["performance", "financials", "related_news"],
    research: ["probability", "risk_control", "quant_matrix", "panel", "ai_interpretation", "pattern_backtest"],
  };
  const remembered = new Map();
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
  const finite = value => value !== null && value !== undefined && value !== "" && Number.isFinite(Number(value));
  const validScore = item => item && finite(item.score) && !["unavailable", "missing"].includes(item.data_status) && !/未知|不足|暂无/.test(item.label || "");
  const groupFor = tab => Object.keys(groups).find(group => groups[group].includes(tab));
  const tabButton = tab => document.querySelector(`#stockSuiteTabs [data-suite-tab="${tab}"]`);

  function sync(tab = "quick") {
    const group = groupFor(tab);
    if (!group) return;
    remembered.set(group, tab);
    const bar = document.getElementById("stockSuiteTabs");
    if (!bar) return;
    document.querySelectorAll("#stockSuiteGroups button").forEach(button => {
      const active = button.dataset.suiteGroup === group;
      button.setAttribute("aria-pressed", String(active));
      if (active) bar.setAttribute("aria-label", `${button.textContent}分析页签`);
    });
    bar.querySelectorAll("[data-suite-tab]").forEach(button => {
      const key = button.dataset.suiteTab;
      const active = key === tab;
      button.hidden = groupFor(key) !== group;
      button.id = `stockSuiteTab-${key}`;
      button.setAttribute("role", "tab");
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      const pane = document.querySelector(`#stockSuitePanels [data-suite-pane="${key}"]`);
      if (pane) {
        if (!pane.id) pane.id = `stockSuitePane-${key}`;
        button.setAttribute("aria-controls", pane.id);
        pane.setAttribute("role", "tabpanel");
        pane.setAttribute("aria-labelledby", button.id);
        pane.tabIndex = 0;
      }
    });
  }

  function jump(tab, focus = false) {
    const button = tabButton(tab);
    if (!button || button.disabled) return;
    button.click();
    if (focus) button.focus();
  }

  function init() {
    const bar = document.getElementById("stockSuiteTabs");
    const nav = document.getElementById("stockSuiteGroups");
    const modal = document.getElementById("stockContextModal");
    if (!bar || !nav || !modal || bar.dataset.workspaceBound === "1") return;
    bar.dataset.workspaceBound = "1";
    // Capture also catches existing programmatic .click() jumps into hidden groups.
    bar.addEventListener("click", event => {
      const button = event.target.closest("[data-suite-tab]");
      if (button && !button.disabled) sync(button.dataset.suiteTab);
    }, true);
    nav.addEventListener("click", event => {
      const button = event.target.closest("[data-suite-group]");
      if (button) jump(remembered.get(button.dataset.suiteGroup) || groups[button.dataset.suiteGroup][0]);
    });
    bar.addEventListener("keydown", event => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      const buttons = [...bar.querySelectorAll("[data-suite-tab]")].filter(button => !button.hidden && !button.disabled);
      const index = buttons.indexOf(event.target);
      if (index < 0) return;
      event.preventDefault();
      const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
      buttons.forEach((button, i) => { button.tabIndex = i === next ? 0 : -1; });
      buttons[next].focus(); // Enter / Space activates; moving focus never starts analysis.
    });
    modal.addEventListener("click", event => {
      const button = event.target.closest("[data-suite-jump]");
      if (button) jump(button.dataset.suiteJump, true);
    });
    sync(bar.querySelector(".suite-tab.active")?.dataset.suiteTab || "quick");
  }

  function votes(section, values) {
    if (!section || ["unavailable", "missing"].includes(section.data_status) || !values) return null;
    const counts = [values.bull, values.bear, values.neutral];
    if (!counts.every(value => finite(value) && Number(value) >= 0) || counts.every(value => Number(value) === 0)) return null;
    return {bull: Number(values.bull), bear: Number(values.bear), neutral: Number(values.neutral), stale: section.data_status === "stale"};
  }

  function briefing(payload) {
    if (!payload || payload.success === false || !payload.overview) return "";
    const overview = payload.overview;
    const radar = overview.radar || {};
    const dimensions = ["market_cycle", "main_force_phase", "volume_price_game", "chip_structure", "performance", "control_degree", "quant_activity"];
    const covered = dimensions.filter(key => validScore(radar[key])).length;
    const quant = votes(payload.quant_matrix, payload.quant_matrix?.multi_period_resonance);
    const panel = votes(payload.panel, payload.panel?.consensus);
    const trend = suiteSummaryTechnicalTrend(overview, payload);
    const probability = overview.scenario_probability;
    const probabilities = [probability?.bullish, probability?.bearish, probability?.sideways];
    const hasProbability = probabilities.every(finite) && probabilities.some(value => Number(value) > 0);
    const usablePanel = payload.panel && !["unavailable", "missing"].includes(payload.panel.data_status) ? payload.panel.consensus : null;
    const hasEvidence = covered > 0 || validScore(usablePanel) || hasProbability || /多头|空头/.test(trend);
    // Reuse the existing verdict; this view introduces no new score or trading rule.
    const verdict = hasEvidence ? buildSummaryVerdict(overview, payload, usablePanel) : {tag: "资料不足，暂不研判", lean: "neutral"};
    const risks = [];
    for (const risk of payload.risk_control?.hidden_risks || []) {
      const text = typeof risk === "string" ? risk : risk?.text;
      if (text) risks.push({text, tab: "risk_control"});
    }
    for (const signal of payload.risk_control?.deep_signals || []) {
      if (["warn", "danger"].includes(signal.tone) && signal.text) risks.push({text: signal.text, tab: "risk_control"});
    }
    for (const signal of overview.key_signals || []) {
      if (["warn", "danger"].includes(signal.tone)) risks.push({text: `${signal.label || "风险信号"}：${signal.value || "待核对"}`, tab: "risk_control"});
    }
    const uniqueRisks = risks.filter((item, index) => risks.findIndex(other => other.text === item.text) === index);
    const evidence = [];
    for (const [label, count, tab] of [["量化模型", quant, "quant_matrix"], ["多空评审团", panel, "panel"]]) {
      if (count) evidence.push({text: `${label}${count.stale ? "（历史数据）" : ""}：多 ${count.bull} / 空 ${count.bear} / 观望 ${count.neutral}`, tab});
    }
    const counts = [quant, panel].filter(Boolean);
    const hasDivision = counts.some(count => count.bull > 0) && counts.some(count => count.bear > 0);
    const list = rows => `<ul>${rows.map(item => `<li><button type="button" data-suite-jump="${item.tab}">${esc(item.text)}<span aria-hidden="true"> →</span></button></li>`).join("")}</ul>`;
    const sourceTime = payload.generated_at ? String(payload.generated_at).replace("T", " ") : "未提供";
    const warningCount = Array.isArray(payload.warnings) ? payload.warnings.length : 0;
    return `<section class="suite-briefing" aria-label="综合总览速读">
      <div class="suite-briefing-heading"><h3>总览速读</h3><span>有效评分 ${covered} / ${dimensions.length} 维</span></div>
      <div class="suite-briefing-layout">
        <div class="suite-briefing-conclusion"><span class="suite-briefing-label">当前结论</span><h4 class="lean-${esc(verdict.lean)}">${esc(verdict.tag)}</h4>
          <p>${esc(trend ? `技术趋势：${trend}` : "技术趋势资料待补")}</p>
          <button type="button" class="suite-briefing-link" data-suite-jump="market_cycle">查看趋势依据 →</button>
        </div>
        <div class="suite-briefing-evidence"><div><h4>主要风险${uniqueRisks.length ? ` · ${uniqueRisks.length} 项` : ""}</h4>
          ${uniqueRisks.length ? list(uniqueRisks.slice(0, 3)) : '<p class="suite-briefing-note">当前未返回风险提示，不代表没有风险。</p>'}
          <button type="button" class="suite-briefing-link" data-suite-jump="risk_control">核对完整风控 →</button></div>
          <div><h4>信号分歧${hasDivision ? " · 存在多空意见" : ""}</h4>
          ${evidence.length ? list(evidence) : '<p class="suite-briefing-note">投票资料不足，暂无法判断分歧。</p>'}
          ${evidence.length && !hasDivision ? '<p class="suite-briefing-note">已返回的投票未同时出现多空意见，其他维度仍需核对。</p>' : ""}</div>
        </div>
      </div>
      <footer class="suite-briefing-footer"><span>本次汇总：${esc(sourceTime)} · 各模块数据日期以原始依据为准</span><span>规则汇总，仅供研究参考</span></footer>
      ${warningCount ? `<details class="suite-briefing-warnings"><summary>${warningCount} 项数据提示</summary><ul>${payload.warnings.map(warning => `<li>${esc(warning)}</li>`).join("")}</ul></details>` : ""}
    </section>`;
  }

  window.LumoStockWorkspace = {init, sync, briefing};
  init();
})();
