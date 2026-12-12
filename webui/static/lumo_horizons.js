/* 读取一次挖掘冻结的分期结果。查看观察榜不会创建操作计划或下单。 */
(() => {
  "use strict";
  const root = document.getElementById("opportunityHorizons");
  if (!root) return;
  const body = root.querySelector("[data-hz-body]");
  const refresh = root.querySelector("[data-hz-refresh]");
  const esc = value => String(value ?? "—").replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const pct = value => Number.isFinite(value) ? value.toFixed(2) + "%" : "—";
  let data, horizon = 5, preview = false, pending = false, reload = false;
  function render() {
    const m = data.market;
    const current = data.periods.find(p => p.horizon === horizon);
    const forward = current.forward;
    const stats = p => p ? `胜率 ${pct(p.win)} · 平均净收益 ${pct(p.net)} · 最差一成 ${pct(p.tail)} · ${p.samples} 条` : "数据不足";
    const picks = preview ? current.preview : current.picks;
    const blocked = data.stale ? "历史记录，仅供复核" : m.restriction;
    const regime = {risk_on:"趋势向上",neutral:"中性",caution:"谨慎",risk_off:"风险收缩"};
    body.innerHTML = `
      <div class="hz-meta">${esc(data.report_date)} 扫描 · ${data.archived ? "当次快照" : "旧榜离线复算"} · 估值数据截至 ${esc(data.as_of)}
        <br>风格 ${regime[m.regime] || "待确认"} · ${esc(m.stage || "体检待补齐")} · 七维压力 ${esc(m.pressure)}${m.pressure_as_of ? "（"+esc(m.pressure_as_of)+"）" : ""} · 上涨占比 ${pct(m.breadth)}
        · <b>${esc(blocked || "个股仍需通过条件操作计划")}</b></div>
      <div class="hz-periods">${data.periods.map(p => {
        const metrics = p.active ? p.candidate : p.baseline;
        return `<button type="button" data-hz-day="${p.horizon}" aria-pressed="${p.horizon === horizon}">
          <b>${p.horizon} 日 · ${p.active ? "动态排序" : "保留原榜"}</b>
          <strong>${pct(metrics?.win)} <small>验证胜率</small></strong>
          <span>净收益 ${pct(metrics?.net)}</span></button>`;
      }).join("")}</div>
      <div class="hz-detail">
        <b>${esc(current.profile[0])} ${current.profile[1] ? "权重 "+current.profile[1]+"%" : ""}</b> · ${esc(current.reason)}
        <br>原榜　 ${stats(current.baseline)}<br>候选　 ${stats(current.candidate)}
      </div>
      <details><summary>发布后跟踪 · ${forward?.days || 0} 个完整入场日${forward?.missing ? " · "+forward.missing+" 日待补价" : ""}</summary>
        <div class="hz-meta">${forward?.selected ? `当期名单　 ${stats(forward.selected)}<br>同期原榜　 ${stats(forward.baseline)}
        <br>其中 ${forward.dynamic_days} 日采用动态排序。` : forward?.missing ? "部分名单或价格路径不完整，暂停汇总。" : "尚无走完持有期的已存档名单。"}
        只跟踪当时保存的观察榜，包含保留原榜的日期。按收盘模拟估值，不代表实际成交。</div>
      </details>
      <details><summary>验证口径与数据覆盖</summary>
        <div class="hz-meta">训练 ${current.training_days} 日（至少 12 日） · 后段验证 ${current.validation_days} / ${current.required_validation_days} 日 · 有效历史 ${current.mature_days} 日
        <br>训练最后估值日 ${esc(current.training_end)} · 验证报告起点 ${esc(current.validation_start)} · 最后估值日 ${esc(current.validation_end)} · 净收益差的 95% 区间下限 ${current.lower == null ? "—" : current.lower.toFixed(2)+" 个百分点"}
        <br>仅比较同来源、同评分版本和配置的市场扫描。每个入场日取最后一次，次日收盘起算，再持有 ${horizon} 个交易日。每笔扣 ${pct(data.cost)} 假设成本，净收益大于零算赢。与开盘入场回测口径不同。
        <br>先留足 5 个交易日计算波动，再在前 30 只中比较六类因子与两档权重。训练和验证均要求净收益与胜率改善，验证净收益与差值下限须为正，最差一成不能恶化。重复滚动验证的结果仅供研究。</div>
      </details>
      <div class="hz-line"><b>${preview ? "仅供对比的候选名单" : current.active ? "动态观察榜" : "原榜观察名单"}</b>
      ${!current.active && current.preview.length ? `<button type="button" class="button secondary compact" data-hz-preview>${preview ? "返回原榜" : "对比候选名单"}</button>` : ""}
      ${!preview && data.archived && !blocked && picks.length ? '<button type="button" class="button secondary compact" data-hz-review>复核入场条件</button>' : ""}
      <small>点击个股查看风控与失效条件</small></div>
      <div data-hz-conditions hidden></div>
      <div class="hz-picks">${picks.map((p,i) => `<button type="button" data-hz-code="${esc(p.code)}">
        <b>${i+1}. ${esc(p.name)}</b><span>${esc(p.code)} · ${p.score.toFixed(2)} 分</span>
        <small>原榜第 ${esc(p.rank)} 名 · ${p.base.toFixed(2)} 分</small>
        ${p.risk.length ? `<small>${esc(p.risk[0])}</small>` : ""}</button>`).join("") || "暂无有效候选"}</div>`;
  }
  async function review(button) {
    const target = body.querySelector("[data-hz-conditions]");
    target.hidden = false;
    button.disabled = true;
    target.textContent = "按观察榜顺序核算板块、个股触发条件与模拟账户额度…";
    try {
      const response = await fetchJson("/api/trading-plans?scope=opportunities&horizon=" + horizon +
        "&run_id=" + encodeURIComponent(data.run_id));
      if (!target.isConnected) return;
      const eligible = response.items.filter(p => ["entry","add"].includes(p.status) && p.new_position_pct > 0);
      target.innerHTML = `<b>满足新增条件 ${eligible.length} / ${response.items.length}</b> · ${esc(response.market.restriction || "本次名单共用模拟账户额度，各周期额度不可叠加")}
        ${response.items.map(p => `<div>${esc(p.name || p.code)} · ${esc(p.status_label)} · ${esc(p.blockers[0] ||
          (p.new_position_pct > 0 ? "本次可用上限 "+pct(p.new_position_pct) : "等待价格条件"))}</div>`).join("")}`;
    } catch (error) {
      target.textContent = "复核失败，请读取最新结果。" + error.message;
    } finally {
      button.disabled = false;
    }
  }
  async function load() {
    if (pending) { reload = true; return; }
    pending = true;
    refresh.disabled = true;
    try {
      const result = await fetchJson("/api/opportunity/horizons");
      if (!result?.available) {
        body.textContent = result?.message || "暂无全市场挖掘记录";
        return;
      }
      data = result;
      preview = false;
      render();
    } catch (error) {
      body.textContent = "分周期结果读取失败，请重试。" + error.message;
    } finally {
      pending = false;
      refresh.disabled = false;
      if (reload) { reload = false; load(); }
    }
  }
  refresh.addEventListener("click", load);
  body.addEventListener("click", event => {
    const b = event.target.closest("button");
    if (!b) return;
    if (b.hasAttribute("data-hz-review")) return review(b);
    if (b.dataset.hzCode) {
      openStockContext({stock_code:b.dataset.hzCode});
      return;
    }
    if (b.dataset.hzDay) {
      horizon = Number(b.dataset.hzDay);
      preview = false;
    } else if (b.hasAttribute("data-hz-preview")) preview = !preview;
    render();
    body.querySelector(b.dataset.hzDay ? '[data-hz-day="'+horizon+'"]' : '[data-hz-preview]')?.focus({preventScroll:true});
  });
  const meta = document.getElementById("opportunityMeta");
  if (meta) {
    let previous = meta.textContent;
    new MutationObserver(() => {
      if (previous !== meta.textContent) { previous = meta.textContent; load(); }
    }).observe(meta, {childList:true,subtree:true,characterData:true});
  }
  load();
})();
