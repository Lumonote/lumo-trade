/* 跟单记录只读刷新，主动撮合与生成复盘分开。 */
(() => {
  "use strict";
  const button = document.getElementById("paperMatchBtn");
  if (!button) return;
  const stages = {
    pending: "待买入", holding: "已买入", closing: "待卖出", closed: "已平仓",
    cancelled: "已撤单", rejected: "已拒单", missing: "委托缺失"
  };
  let revision = 0;
  function render({config, last_report: report, last_screens: screens, counts, entries}) {
    const price = config.price_type === "close" ? "收盘" : "开盘";
    $("#paperFollowMeta").textContent = config.enabled
      ? `已开启 · ${autoFollowSources(config)} · 单票上限 ${paperMoney(config.per_stock_amount)} · ${config.portfolio_enabled?"组合按计划执行，其他来源":"默认"}次日${price}买入，持有 ${config.hold_days} 个交易日`
      : "已关闭 · 不再新增买单";
    const summary = [];
    if (config.opportunity_enabled !== false) {
      if (report) summary.push(`${report.date} 机会榜 ${report.total} 只，达标 ${report.qualified} 只，新增 ${report.placed} 笔，跳过 ${report.skipped} 笔` +
        (report.message ? "，" + report.message : ""));
      else if (config.enabled) summary.push("尚无今日机会榜，等待机会挖掘完成");
    }
    for (const [source, label] of [["portfolio", "投资组合"], ["screener", "条件选股"]]) {
      if (!config[source + "_enabled"]) continue;
      const scan = screens?.[source];
      if (scan) {
        summary.push(`${scan.date} ${scan.label || label} 命中 ${scan.total} 只，新增 ${scan.placed} 笔，跳过 ${scan.skipped} 笔` +
          (scan.message ? "，" + scan.message : ""));
      } else if (config.enabled) {
        summary.push(`${label}等待工作日 15:30 后的当日收盘数据`);
      }
    }
    if (!config.enabled) summary.push("已有委托和持仓继续管理");
    for (const [key, label] of Object.entries(stages)) {
      if (counts[key]) summary.push(label + " " + counts[key]);
    }
    $("#paperFollowSummary").textContent = summary.join(" · ");
    $("#paperFollowDetails").hidden = !entries.length;
    $("#paperFollowList").innerHTML = entries.map(entry => {
      const info = [entry.report_date, entry.source_label || "机会榜"];
      if (entry.score != null) info.push(num(entry.score) + " 分");
      if (entry.execution) {
        const ex = entry.execution;
        info.push(ex.leg_name + (ex.version ? " v" + ex.version : ""),
          `预算 ${paperMoney(entry.amount)} · ${entry.price_type==="open"?"开盘":"收盘"}买入 · ${entry.hold_days}日`);
        if (entry.exit_reason) info.push(entry.exit_reason + (entry.exit_price_type==="open"?"开盘卖出":"收盘卖出"));
      }
      if (entry.reason) info.push(entry.reason);
      if (entry.buy_fill_date) info.push(`${entry.buy_fill_date} 买入 ${entry.filled_qty} 股`);
      if (entry.sell_fill_date) info.push(entry.sell_fill_date + " 卖出");
      if (entry.note) info.push(entry.note);
      return `<div class="item">
        <div class="item-top"><button type="button" class="button secondary compact" data-follow-code="${html(entry.code)}" data-follow-name="${html(entry.name)}">${html(entry.name)} ${html(entry.code)}</button>
          <span class="pill">${stages[entry.status] || "状态待确认"}</span></div>
        <p class="item-meta">${html(info.join(" · "))}</p></div>`;
    }).join("");
  }
  async function refresh() {
    const request = ++revision;
    try {
      const result = await fetchJson("/api/paper/auto-follow");
      if (request === revision) render(result);
    } catch (error) {
      if (request === revision) $("#paperFollowMeta").textContent = "跟单状态读取失败：" + error.message;
    }
  }
  document.getElementById("paperFollowList").addEventListener("click", event => {
    const target = event.target.closest("[data-follow-code]");
    if (target) openStockContext({stock_code: target.dataset.followCode, stock_name: target.dataset.followName});
  });
  button.addEventListener("click", async () => {
    button.disabled = true;
    button.textContent = "检查中…";
    try {
      const result = await fetchJson("/api/paper/match", {method:"POST", timeout:300000});
      const detail = result.warning || result.screens?.message;
      showToast(`新增 ${result.placed} 笔 · 成交 ${result.filled_count} 笔 · 待撮合 ${result.still_pending} 笔 · 拒单 ${result.rejected_count} 笔` +
        (detail ? " · " + detail : ""));
      await loadPaperTrading();
    } catch (error) {
      $("#paperFollowSummary").textContent = "检查或刷新失败：" + error.message;
    } finally {
      button.disabled = false;
      button.textContent = "检查并撮合";
    }
  });
  window.LumoPaperFollow = {refresh};
  setInterval(() => {
    if (!document.hidden && !button.disabled && !document.querySelector(".modal-backdrop:not([hidden])")) {
      loadPaperTrading().catch(error => { $("#refreshMeta").textContent = "刷新失败：" + error.message; });
    }
  }, 60000);
})();
