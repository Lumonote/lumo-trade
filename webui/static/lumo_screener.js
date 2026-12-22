/* 条件选股页增强(2026-10-23)
 *
 * 1) 高级条件折叠:默认收起,状态记 localStorage;形态标签(chips)常驻页面顶部。
 * 2) 形态标签:24 个预设,默认多选取并集,可切换交集;只显示关联参数,留空走服务端默认。
 *    牛股挖掘(2026-11-11):底部埋伏 稳健/均衡/进攻 三档,点选即筛选(多选取并集),色点为波动风险档;
 *    点选时排序自动切到「逆势承接分位」。口径在服务端 analysis/bull_stock_factors.py,
 *    标题与命中数由 /api/screener/meta 下发。
 * 3) 结果列表:扩展列(MA20偏离/5·20·60日涨幅/量能倍数/单日量倍/量能环比/峰倍比/换手/5日均额/
 *    20日涨停/距线/触线)+ 本地排序 + 代码名称搜索 + 分页 + 导出 CSV + 双击进个股分析。
 *
 * 该脚本在 lumo_desktop_app.js 之后同步加载:压缩包内已有的选股 IIFE 会先绑定事件,
 * 这里用 cloneNode 换掉三个节点接管交互,避免一次点击触发两次请求。
 */
(function () {
  'use strict';
  if (!['screener', 'portfolio'].includes(document.body.dataset.page)) return;

  var $ = function (id) { return document.getElementById(id); };
  if (!$('scrRunBtn') || typeof window.fetchJson !== 'function') return;

  var ADV_KEY = 'lumo.screener.advOpen';
  var state = { payload: null, page: 1, pageSize: 50, sortKey: '', sortDir: -1, query: '', limit: 2000,
    running: false, rerun: false };
  var PRESET_TEXT = {};
  var BULL_TEXT = {};
  var RISK_TEXT = { low: '低', mid: '中', high: '高' };
  var DIM_TEXT = { market: '行情', bull: '牛股挖掘', flow: '主力资金', radar: '盘口异动', accum: '吸筹',
    dragon: '龙虎榜', opportunity: '机会评分', tech: '技术形态', quant: '量化模型', kline: '日K条件' };

  // ---------- 接管旧事件(避免双绑定) ----------
  ['scrRunBtn', 'scrResetBtn', 'scrResultTable'].forEach(function (id) {
    var el = $(id);
    if (el && el.parentNode) el.parentNode.replaceChild(el.cloneNode(true), el);
  });

  // ---------- 小工具 ----------
  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function nv(id) {
    var el = $(id);
    if (!el) return null;
    var raw = el.value;
    if (raw === null || String(raw).trim() === '') return null;
    var n = Number(raw);
    return Number.isFinite(n) ? n : null;
  }
  function checked(id) { var el = $(id); return !!(el && el.checked); }
  function selVal(id) { var el = $(id); return el ? el.value : ''; }
  function putNum(obj, key, id) { var v = nv(id); if (v !== null) obj[key] = v; }
  function isNum(v) { return typeof v === 'number' && Number.isFinite(v); }
  function toast(msg) { if (typeof window.showToast === 'function') window.showToast(msg); }

  function fmtNum(v, d) {
    return isNum(v) ? Number(v).toFixed(d == null ? 2 : d) : '--';
  }
  function fmtPct(v) {
    if (!isNum(v)) return '--';
    return '<span class="' + (v >= 0 ? 'up' : 'down') + '">' +
      (v > 0 ? '+' : '') + Number(v).toFixed(2) + '%</span>';
  }
  function fmtX(v) { return isNum(v) ? Number(v).toFixed(2) + 'x' : '--'; }
  function fmtInt(v) { return isNum(v) ? String(Math.round(v)) : '--'; }
  function fmtMoney(v) {
    if (!isNum(v)) return '--';
    return Math.abs(v) >= 1e4 ? (v / 1e4).toFixed(2) + '亿' : Math.round(v) + '万';
  }

  // ---------- 折叠 ----------
  function setAdv(open) {
    var adv = $('scrAdv');
    var btn = $('scrToggleAdv');
    if (!adv || !btn) return;
    adv.hidden = !open;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    btn.textContent = open ? '收起高级条件 ▴' : '展开高级条件 ▾';
    try { localStorage.setItem(ADV_KEY, open ? '1' : '0'); } catch (err) { /* 隐私模式忽略 */ }
  }
  function initAdv() {
    var open = false;
    try { open = localStorage.getItem(ADV_KEY) === '1'; } catch (err) { open = false; }
    setAdv(open);
    var btn = $('scrToggleAdv');
    if (btn) btn.addEventListener('click', function () { setAdv(!!$('scrAdv') && $('scrAdv').hidden); });
  }

  // ---------- 形态标签 ----------
  function initChips() {
    var chips = document.querySelectorAll('.scr-chip');
    Array.prototype.forEach.call(chips, function (chip) {
      PRESET_TEXT[chip.dataset.preset] = chip.textContent.trim();
      chip.setAttribute('aria-pressed', chip.classList.contains('active') ? 'true' : 'false');
      chip.addEventListener('click', function () {
        chip.classList.toggle('active');
        chip.setAttribute('aria-pressed', chip.classList.contains('active') ? 'true' : 'false');
        updateAppliedHint();
      });
    });
    var clear = $('scrPresetClear');
    if (clear) clear.addEventListener('click', function () {
      Array.prototype.forEach.call(document.querySelectorAll('.scr-chip.active'), function (c) {
        c.classList.remove('active');
        c.setAttribute('aria-pressed', 'false');
      });
      updateAppliedHint();
    });
  }
  // ---------- 牛股挖掘(点选即筛选) ----------
  function initBull() {
    Array.prototype.forEach.call(document.querySelectorAll('.scr-bull-chip'), function (chip) {
      BULL_TEXT[chip.dataset.bull] = chip.textContent.trim();
      chip.setAttribute('aria-pressed', 'false');
      chip.addEventListener('click', function () {
        chip.classList.toggle('active');
        chip.setAttribute('aria-pressed', chip.classList.contains('active') ? 'true' : 'false');
        syncBullSort();
        updateAppliedHint();
        return run();
      });
    });
  }
  // 牛股挖掘的结果按承接分位看才有意义:排序还停在默认项时跟着切过去,全部取消后切回;用户自己选过的不动
  function syncBullSort() {
    var sort = $('scrSort');
    if (!sort) return;
    var on = activeBull().length > 0;
    if (on && sort.value === 'main_net_wan') sort.value = 'ambush_score';
    else if (!on && sort.value === 'ambush_score') sort.value = 'main_net_wan';
  }
  function activeBull() {
    return Array.prototype.slice.call(document.querySelectorAll('.scr-bull-chip.active'))
      .map(function (c) { return c.dataset.bull; });
  }
  function clearBull() {
    Array.prototype.forEach.call(document.querySelectorAll('.scr-bull-chip.active'), function (c) {
      c.classList.remove('active');
      c.setAttribute('aria-pressed', 'false');
    });
  }
  function applyBullMeta(bull) {
    var byKey = {};
    ((bull && bull.strategies) || []).forEach(function (item) { byKey[item.key] = item; });
    var counts = (bull && bull.counts) || null;
    Array.prototype.forEach.call(document.querySelectorAll('.scr-bull-chip'), function (chip) {
      var item = byKey[chip.dataset.bull];
      if (!item) return;
      var count = counts && isNum(counts[item.key]) ? counts[item.key] : null;
      chip.title = item.summary + '（波动风险：' + (RISK_TEXT[item.risk] || '中') + '）' +
        (count === null ? '' : ' · ' + bull.date + ' 命中 ' + count + ' 只');
      if (count === null) delete chip.dataset.count; else chip.dataset.count = String(count);
    });
  }

  function activeLabels() {
    return Array.prototype.slice.call(document.querySelectorAll('.scr-chip.active'))
      .map(function (c) { return c.dataset.preset; });
  }
  function updateAppliedHint() {
    var keys = activeLabels();
    Array.prototype.forEach.call(document.querySelectorAll('[data-scr-presets]'), function (label) {
      var owners = label.dataset.scrPresets.split(' ');
      label.hidden = !keys.some(function (key) { return owners.indexOf(key) >= 0; });
      var input = label.querySelector('input');
      if (input) input.disabled = label.hidden;
    });
    var box = $('scrApplied');
    if (!box) return;
    var labels = keys.map(function (k) { return PRESET_TEXT[k] || k; });
    var bits = [];
    var bull = activeBull().map(function (k) { return BULL_TEXT[k] || k; });
    if (bull.length) bits.push('牛股挖掘: ' + bull.join(' / '));
    if (labels.length) bits.push('形态: ' + labels.join(selVal('scrPresetMode') === 'all' ? ' + ' : ' / ') +
      (selVal('scrPresetMode') === 'all' ? '（全部满足）' : '（满足任一）'));
    var cond = buildPayload();
    Object.keys(DIM_TEXT).forEach(function (dim) {
      if (cond[dim] && dim !== 'bull') bits.push(DIM_TEXT[dim] + ' ' + Object.keys(cond[dim]).length + ' 项');
    });
    box.textContent = bits.length ? bits.join(' · ') : '未启用筛选条件';
  }

  // ---------- 条件组装 ----------
  function buildPayload() {
    var cond = {};
    var mkt = {};
    putNum(mkt, 'pct_min', 'scrPctMin');
    putNum(mkt, 'pct_max', 'scrPctMax');
    putNum(mkt, 'price_min', 'scrPriceMin');
    putNum(mkt, 'price_max', 'scrPriceMax');
    putNum(mkt, 'turnover_min', 'scrTurnoverMin');
    if (checked('scrExcludeST')) mkt.exclude_st = true;
    if (checked('scrExcludeLimitUp')) mkt.exclude_limit_up = true;
    var boards = Array.prototype.slice.call(document.querySelectorAll('.scr-board:checked'))
      .map(function (el) { return el.value; });
    if (boards.length) mkt.boards = boards;
    if (Object.keys(mkt).length) cond.market = mkt;

    var bull = activeBull();
    if (bull.length) cond.bull = { strategies: bull };

    var flow = {};
    putNum(flow, 'main_net_min', 'scrMainNetMin');
    putNum(flow, 'net_rate_min', 'scrNetRateMin');
    putNum(flow, 'streak_days', 'scrStreakDays');
    if (Object.keys(flow).length) cond.flow = flow;

    var radar = {};
    putNum(radar, 'activity_min', 'scrActivityMin');
    putNum(radar, 'changes_min', 'scrChangesMin');
    var direction = selVal('scrDirection');
    if (direction) radar.direction = direction;
    if (Object.keys(radar).length) cond.radar = radar;

    var accumOn = selVal('scrAccumEnable');
    var accumScore = nv('scrAccumScoreMin');
    if (accumOn || accumScore !== null) {
      cond.accum = { window: Number(selVal('scrAccumWindow') || 40) };
      if (accumOn) cond.accum.qualified_only = true;
      if (accumScore !== null) cond.accum.score_min = accumScore;
    }

    var dragonDays = selVal('scrDragonDays');
    var dragonNet = nv('scrDragonNetMin');
    var dragonSeat = checked('scrDragonQuantSeat');
    if (dragonDays || dragonNet !== null || dragonSeat) {
      cond.dragon = { days: Number(dragonDays || 5) };
      if (dragonNet !== null) cond.dragon.net_min_wan = dragonNet;
      if (dragonSeat) cond.dragon.quant_seat = true;
    }

    var oppScore = nv('scrOppScoreMin');
    if (oppScore !== null) cond.opportunity = { score_min: oppScore };

    var tech = {};
    if (checked('scrTechMa20')) tech.above_ma20 = true;
    if (checked('scrTechMaBull')) tech.ma_bull = true;
    if (checked('scrTechNewHigh')) tech.new_high_20 = true;
    if (checked('scrTechMacdGolden')) tech.macd_golden = true;
    if (checked('scrTechKdjGolden')) tech.kdj_golden = true;
    putNum(tech, 'rsi_min', 'scrTechRsiMin');
    putNum(tech, 'rsi_max', 'scrTechRsiMax');
    putNum(tech, 'vol_ratio_min', 'scrTechVolRatio');
    if (Object.keys(tech).length) cond.tech = tech;

    var quant = {};
    putNum(quant, 'buy_min', 'scrQuantBuyMin');
    putNum(quant, 'sell_max', 'scrQuantSellMax');
    if (Object.keys(quant).length) cond.quant = quant;

    var labels = activeLabels();
    if (labels.length) {
      var preset = { labels: labels, mode: selVal('scrPresetMode') || 'any' };
      Array.prototype.forEach.call(document.querySelectorAll('[data-scr-param]'), function (input) {
        if (input.disabled) return;
        var value = nv(input.id);
        if (value === null) return;
        var key = input.dataset.scrParam;
        if (key === 'high_n') {
          if (labels.indexOf('new_high_n') >= 0) preset.high_n = value;
          if (labels.indexOf('new_low_n') >= 0) preset.low_n = value;
        } else {
          preset[key] = value;
        }
      });
      cond.preset = preset;
    }

    cond.sort = selVal('scrSort') || 'main_net_wan';
    cond.limit = state.limit;   // 默认 2000,前端分页;0 = 全量(响应体可能很大)
    var refresh = $('scrRefresh');
    if (refresh && refresh.checked) cond.refresh_features = true;
    return cond;
  }

  // ---------- 列定义 ----------
  var COLUMNS = [
    { key: 'code', label: '代码', cls: 'scr-col-code', sort: true },
    { key: 'name', label: '名称', cls: 'scr-col-name', sort: true },
    { key: 'price', label: '现价', fmt: function (v) { return fmtNum(v, 2); }, num: true },
    { key: 'change_pct', label: '今日%', fmt: fmtPct, num: true },
    { key: 'ma20_dev', label: 'MA20偏离%', fmt: fmtPct, num: true },
    { key: 'ret5', label: '5日%', fmt: fmtPct, num: true },
    { key: 'ret20', label: '20日%', fmt: fmtPct, num: true },
    { key: 'ret60', label: '60日%', fmt: fmtPct, num: true },
    { key: 'vol_energy', label: '5/60日量倍', fmt: fmtX, num: true },
    { key: 'vol_ratio', label: '日K量倍', fmt: fmtX, num: true },
    { key: 'vol_step', label: '量能环比', fmt: fmtX, num: true },
    { key: 'vol_peak_ratio', label: '峰倍比', fmt: fmtX, num: true },
    { key: 'turnover', label: '换手%', fmt: function (v) { return fmtNum(v, 1); }, num: true },
    { key: 'amount_ma5_yi', label: '5日均额(亿)', fmt: function (v) { return fmtNum(v, 2); }, num: true },
    { key: 'limit_up_20', label: '20日涨停', fmt: fmtInt, num: true },
    { key: 'dist_pct', label: '距线%', fmt: fmtPct, num: true },
    { key: 'touch_pct', label: '触线%', fmt: fmtPct, num: true },
    { key: 'main_net_wan', label: '主力净流入', fmt: fmtMoney, num: true },
    { key: 'hits', label: '命中条件', cls: 'screener-hits', sort: true },
    { key: '__ops', label: '操作', cls: 'capital-actions-col' }
  ];
  // 仅启用牛股挖掘时追加(资金流面板口径,截至最近收盘日),插在 60日% 之后
  var BULL_COLUMNS = [
    { key: 'ambush_score', label: '承接分位', fmt: fmtInt, num: true, csv: '逆势承接分位(档内,0-100)' },
    { key: 'pos60', label: '60日位置%', fmt: fmtInt, num: true, csv: '60日区间位置%' },
    { key: 'dip60', label: '跌日主力%', fmt: function (v) { return fmtNum(v, 1); }, num: true, csv: '下跌日主力净占比%(60日)' },
    { key: 'elasticity', label: '日波动%', fmt: function (v) { return fmtNum(v, 2); }, num: true, csv: '日波动%(60日)' }
  ];
  function bullApplied() {
    return !!state.payload && (state.payload.applied || []).indexOf('bull') >= 0;
  }
  function columns() {
    if (state.payload && state.payload.researchColumns) {
      var extra = bullApplied() ? BULL_COLUMNS : [];
      return COLUMNS.slice(0, 4).concat(state.payload.researchColumns, extra, COLUMNS.slice(4));
    }
    if (!bullApplied()) return COLUMNS;
    var at = COLUMNS.findIndex(function (col) { return col.key === 'ret60'; }) + 1;
    return COLUMNS.slice(0, at).concat(BULL_COLUMNS, COLUMNS.slice(at));
  }

  function cellHtml(col, row) {
    if (col.key === '__ops') {
      return '<span class="row-cell-actions">' +
        '<button class="button secondary compact" type="button" data-scr-add="' + esc(row.code) +
        '" data-scr-name="' + esc(row.name || '') + '">加自选</button>' +
        '<button class="button compact" type="button" data-scr-ana="' + esc(row.code) +
        '" data-scr-name="' + esc(row.name || '') + '">个股分析</button></span>';
    }
    if (col.key === 'hits') {
      var tags = (row.hits || []).map(function (h) {
        return '<span class="quant-type-tag">' + esc(h) + '</span>';
      }).join('');
      return tags || '--';
    }
    if (col.key === 'code') {
      var extra = row.line_ref ? '<small>·' + esc(row.line_ref) + '</small>' : '';
      return '<b>' + esc(row.code) + '</b>' + extra;
    }
    var raw = row[col.key];
    return col.fmt ? col.fmt(raw) : esc(raw == null || raw === '' ? '--' : raw);
  }

  var textOrder = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
  function isTextColumn(key) {
    return key === 'code' || key === 'name';
  }
  function sortValue(row, key) {
    var value = row[key];
    if (isTextColumn(key)) return value == null ? null : String(value).trim() || null;
    if (key === 'hits') return Array.isArray(value) ? value.length : null;
    return isNum(value) ? value : null;
  }
  function nextDirection(key) {
    if (state.sortKey === key) return -state.sortDir;
    return isTextColumn(key) ? 1 : -1;
  }

  function rowsForView() {
    var rows = ((state.payload || {}).stocks || []).slice();
    var q = state.query.trim().toLowerCase();
    if (q) {
      rows = rows.filter(function (r) {
        return String(r.code || '').toLowerCase().indexOf(q) >= 0 ||
          String(r.name || '').toLowerCase().indexOf(q) >= 0;
      });
    }
    if (state.sortKey) {
      var key = state.sortKey;
      var dir = state.sortDir;
      rows.sort(function (a, b) {
        var va = sortValue(a, key);
        var vb = sortValue(b, key);
        // 升降序都把缺值放在末尾。同值保留服务端返回的先后顺序。
        if (va === null || vb === null) return (va === null) - (vb === null);
        return (isTextColumn(key) ? textOrder.compare(va, vb) : va - vb) * dir;
      });
    }
    return rows;
  }

  function headHtml() {
    return '<thead><tr><th scope="col" class="scr-col-idx">#</th>' + columns().map(function (col) {
      var cls = col.cls || '';
      var attrs = '';
      var label = esc(col.label);
      if (col.num || col.sort) {
        var active = state.sortKey === col.key;
        var dir = active ? state.sortDir : 0;
        cls += ' sortable-col';
        attrs = ' data-scr-sort="' + col.key + '"';
        attrs += ' aria-sort="' + (dir === 1 ? 'ascending' : dir === -1 ? 'descending' : 'none') + '"';
        if (active) {
          cls += ' sorted';
          attrs += ' data-dir="' + dir + '"';
        }
        var title = '按' + label + (col.key === 'hits' ? '数量' : '') +
          (nextDirection(col.key) === 1 ? '升序' : '降序') + '排列';
        label = '<button type="button" class="scr-sort-btn" title="' + title + '">' + label +
          '<span aria-hidden="true">' + (dir === 1 ? '↑' : dir === -1 ? '↓' : '↕') + '</span></button>';
      }
      if (col.num) cls += ' scr-num';
      return '<th scope="col" class="' + cls + '"' + attrs + '>' + label + '</th>';
    }).join('') + '</tr></thead>';
  }

  function pagerHtml(page, pages, total) {
    if (pages <= 1) return '';
    return '<div class="quant-pager">' +
      '<button class="button secondary compact" type="button" data-scr-page="1"' + (page <= 1 ? ' disabled' : '') + '>首页</button>' +
      '<button class="button secondary compact" type="button" data-scr-page="' + (page - 1) + '"' + (page <= 1 ? ' disabled' : '') + '>上一页</button>' +
      '<span class="quant-pager-info">第 ' + page + ' / ' + pages + ' 页 · 共 ' + total + ' 只</span>' +
      '<button class="button secondary compact" type="button" data-scr-page="' + (page + 1) + '"' + (page >= pages ? ' disabled' : '') + '>下一页</button>' +
      '<button class="button secondary compact" type="button" data-scr-page="' + pages + '"' + (page >= pages ? ' disabled' : '') + '>末页</button>' +
      '</div>';
  }

  function render() {
    var wrap = $('scrResultTable');
    var meta = $('scrResultMeta');
    var notes = $('scrNotes');
    var payload = state.payload;
    if (!wrap || !payload) return;

    var rows = rowsForView();
    var pages = Math.max(1, Math.ceil(rows.length / state.pageSize));
    state.page = Math.min(Math.max(1, state.page), pages);
    var start = (state.page - 1) * state.pageSize;
    var slice = rows.slice(start, start + state.pageSize);

    if (meta) {
      var bits = ['基座 ' + (payload.base_count || 0) + ' 只', '命中 ' + (payload.total_matched || 0) + ' 只'];
      if (payload.returned && payload.returned < payload.total_matched) {
        bits.push('返回前 ' + payload.returned + ' 只');
      }
      if (state.query) bits.push('筛选后 ' + rows.length + ' 只');
      if (state.sortKey && rows.length && sortValue(rows[0], state.sortKey) === null) {
        bits.push('排序列暂无有效数据');
      }
      var t = payload.timings || {};
      if (t.total_ms) bits.push((t.total_ms / 1000).toFixed(1) + 's');
      if (t.kline_cache_hits) bits.push('日K缓存命中 ' + t.kline_cache_hits);
      if (t.kline_evaluated !== undefined) bits.push('日K已评估 ' + t.kline_evaluated + ' 只');
      if (payload.partial) bits.push('部分候选已评估');
      bits.push(String(payload.updated_at || '').replace('T', ' '));
      meta.textContent = bits.join(' · ');
    }
    if (notes) {
      notes.innerHTML = (payload.notes || []).map(function (n) {
        return '<p class="muted screener-note">· ' + esc(n) + '</p>';
      }).join('');
      var steps = (payload.funnel || []).filter(function (step) { return step.before > 0; });
      if (steps.length) notes.innerHTML += '<p class="muted screener-note">筛选过程: ' + steps.map(function (step) {
        return esc(DIM_TEXT[step.dimension] || step.dimension) + ' ' + step.before + ' → ' + step.after + ' 只' +
          (step.missing ? '（' + step.missing + ' 只缺数据）' : '');
      }).join(' · ') + '</p>';
    }

    if (!rows.length) {
      var empty = '无命中股票，可调整条件或切换形态标签的多选方式。';
      var exhausted = (payload.funnel || []).find(function (step) { return step.before > 0 && step.after === 0; });
      if (state.query) {
        empty = '没有匹配「' + esc(state.query) + '」的股票。';
      } else if (payload.partial) {
        empty = '已评估的部分候选中无命中，其余候选尚未评估。请先收窄行情或资金条件，再进行日K筛选。';
      } else if (exhausted && exhausted.missing === exhausted.before) {
        empty = esc(DIM_TEXT[exhausted.dimension] || exhausted.dimension) + '数据不足，无法验证该组条件。可补齐数据后重试。';
      } else if (exhausted) {
        empty = esc(DIM_TEXT[exhausted.dimension] || exhausted.dimension) + '条件将 ' + exhausted.before + ' 只候选筛为 0 只，可调整该组条件。';
      }
      wrap.innerHTML = '<p class="muted">' + empty + '</p>';
      return;
    }

    var cols = columns();
    var body = slice.map(function (row, i) {
      return '<tr data-scr-row="' + esc(row.code) + '" data-scr-name="' + esc(row.name || '') + '">' +
        '<td class="scr-col-idx">' + (start + i + 1) + '</td>' +
        cols.map(function (col) {
          return '<td class="' + (col.cls || '') + (col.num ? ' scr-num' : '') + '">' + cellHtml(col, row) + '</td>';
        }).join('') + '</tr>';
    }).join('');

    wrap.innerHTML = '<table class="capital-data-table scr-result-table">' + headHtml() +
      '<tbody>' + body + '</tbody></table>' + pagerHtml(state.page, pages, rows.length) +
      '<p class="muted screener-note">' + esc(payload.disclaimer || '') + '</p>';
  }

  function renderError(msg) {
    var wrap = $('scrResultTable');
    if (wrap) wrap.innerHTML = '<p class="muted">' + esc(msg) + '</p>';
  }

  // ---------- 运行 ----------
  function validateInputs() {
    var inputs = Array.prototype.slice.call(document.querySelectorAll('.screener-layout input[type="number"]'));
    inputs.forEach(function (el) { el.setCustomValidity(''); });
    [['scrPctMin', 'scrPctMax', '涨跌幅'], ['scrPriceMin', 'scrPriceMax', '现价'],
      ['scrTechRsiMin', 'scrTechRsiMax', 'RSI']].forEach(function (pair) {
      var lo = nv(pair[0]);
      var hi = nv(pair[1]);
      if (lo !== null && hi !== null && lo > hi) $(pair[0]).setCustomValidity(pair[2] + '下限不能大于上限');
    });
    for (var i = 0; i < inputs.length; i += 1) {
      var el = inputs[i];
      if (!el.disabled && !el.checkValidity()) {
        if (el.closest('#scrAdv')) setAdv(true);
        el.reportValidity();
        renderError(el.validationMessage || '请检查条件参数');
        return false;
      }
    }
    return true;
  }

  async function run() {
    if ($('scrResearch')) {
      if (window.lumoResearchRun) return window.lumoResearchRun();
      return renderError('正在准备投资组合，请稍后重试。');
    }
    // 牛股挖掘点选会连续触发:上一轮还没回来就只记一笔,结束后按最新条件补跑一次
    if (state.running) { state.rerun = true; return; }
    if (!validateInputs()) return;
    state.running = true;
    var btn = $('scrRunBtn');
    if (btn) { btn.disabled = true; btn.textContent = '选股中…'; }
    state.payload = null;
    if ($('scrNotes')) $('scrNotes').textContent = '';
    if ($('scrResultMeta')) $('scrResultMeta').textContent = '选股中…';
    renderLoading();
    try {
      var payload = await window.fetchJson('/api/screener/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload()),
        // 服务端有 45s 时间预算,这里留 10s 余量:超时优先给出明确提示,
        // 而不是让 WKWebView 的网络层自己掐断(那种只会抛一句 Load failed)。
        timeout: 55000
      });
      if (!payload || payload.ok === false) {
        state.payload = null;
        renderError('选股失败: ' + ((payload && payload.error) || '未知错误'));
        return;
      }
      state.payload = payload;
      state.page = 1;
      state.sortKey = selVal('scrSort') || 'main_net_wan';
      state.sortDir = -1;
      render();
      var secs = payload.timings && payload.timings.total_ms
        ? (payload.timings.total_ms / 1000).toFixed(1) + 's' : '';
      toast('选股完成:命中 ' + (payload.total_matched || 0) + ' 只' + (secs ? '(' + secs + ')' : ''));
    } catch (err) {
      var msg = String(err && err.message ? err.message : err);
      if (/Load failed|Failed to fetch|NetworkError|network conne/i.test(msg)) {
        msg = '与本地分析服务的连接中断（多为筛选耗时过长被系统掐断）。已评估的股票已写入本地缓存，'
          + '直接再点一次「开始选股」通常会快很多；也可以先用资金/行情条件收窄候选。';
      }
      renderError('选股失败: ' + msg);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '开始选股'; }
      state.running = false;
      if (state.rerun) { state.rerun = false; await run(); }
    }
  }

  function renderLoading() {
    var wrap = $('scrResultTable');
    if (wrap) {
      wrap.innerHTML = '<p class="muted">正在按条件筛选(形态标签需逐股日K,首次较慢；同一天再选会命本地缓存)…</p>';
    }
  }

  // ---------- 重置 ----------
  var RESET_INPUTS = ['scrPctMin', 'scrPctMax', 'scrPriceMin', 'scrPriceMax', 'scrTurnoverMin',
    'scrMainNetMin', 'scrNetRateMin', 'scrStreakDays', 'scrActivityMin', 'scrChangesMin',
    'scrAccumScoreMin', 'scrDragonNetMin', 'scrOppScoreMin', 'scrTechVolRatio',
    'scrTechRsiMin', 'scrTechRsiMax', 'scrQuantBuyMin', 'scrQuantSellMax', 'scrSearch'];
  var RESET_CHECKS = ['scrExcludeLimitUp', 'scrDragonQuantSeat', 'scrTechMa20', 'scrTechMaBull',
    'scrTechNewHigh', 'scrTechMacdGolden', 'scrTechKdjGolden', 'scrRefresh'];
  var RESET_SELECTS = ['scrDirection', 'scrAccumEnable', 'scrDragonDays'];
  function resetAll() {
    RESET_INPUTS.forEach(function (id) { var el = $(id); if (el) el.value = ''; });
    RESET_CHECKS.forEach(function (id) { var el = $(id); if (el) el.checked = false; });
    Array.prototype.forEach.call(document.querySelectorAll('.scr-board'), function (el) { el.checked = false; });
    RESET_SELECTS.forEach(function (id) { var el = $(id); if (el) el.value = ''; });
    Array.prototype.forEach.call(document.querySelectorAll('[data-scr-param]'), function (el) {
      el.value = '';
      el.setCustomValidity('');
    });
    if ($('scrPresetMode')) $('scrPresetMode').value = 'any';
    if ($('scrAccumWindow')) $('scrAccumWindow').value = '40';
    var st = $('scrExcludeST');
    if (st) st.checked = true;
    var sort = $('scrSort');
    if (sort) sort.value = 'main_net_wan';
    Array.prototype.forEach.call(document.querySelectorAll('.scr-chip.active'), function (c) {
      c.classList.remove('active');
      c.setAttribute('aria-pressed', 'false');
    });
    clearBull();
    state.query = '';
    state.sortKey = '';
    updateAppliedHint();
  }

  // ---------- 导出 CSV ----------
  function exportCsv() {
    var rows = rowsForView();
    if (!rows.length) { toast('没有可导出的数据'); return; }
    var header = ['代码', '名称', '现价', '今日%', 'MA20偏离%', '5日%', '20日%', '60日%',
      '5/60日量倍', '日K量倍', '量能环比', '峰倍比', '换手%', '5日均额(亿)', '20日涨停',
      '距线%', '触线%', '主力净流入(万)'];
    var extra = bullApplied() ? BULL_COLUMNS : [];
    header = header.concat(extra.map(function (col) { return col.csv; }), ['命中条件']);
    var lines = [header.join(',')];
    rows.forEach(function (r) {
      var cells = [r.code, r.name || '', r.price, r.change_pct, r.ma20_dev, r.ret5, r.ret20,
        r.ret60, r.vol_energy, r.vol_ratio, r.vol_step, r.vol_peak_ratio, r.turnover,
        r.amount_ma5_yi, r.limit_up_20, r.dist_pct, r.touch_pct, r.main_net_wan]
        .concat(extra.map(function (col) { return r[col.key]; }));
      var text = cells.map(function (v) {
        if (v === null || v === undefined || v === '') return '';
        return String(v).replace(/"/g, '""');
      }).map(function (v) { return /[",\n]/.test(v) ? '"' + v + '"' : v; });
      text.push('"' + (r.hits || []).join(' ') + '"');
      lines.push(text.join(','));
    });
    var blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    var d = new Date();
    var stamp = d.getFullYear() + String(d.getMonth() + 1).padStart(2, '0') +
      String(d.getDate()).padStart(2, '0') + '_' + String(d.getHours()).padStart(2, '0') +
      String(d.getMinutes()).padStart(2, '0');
    a.href = url;
    a.download = '选股结果_' + stamp + '.csv';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  // ---------- 事件 ----------
  function bind() {
    Array.prototype.forEach.call(document.querySelectorAll('#scrAdv input, #scrAdv select, [data-scr-param], #scrPresetMode'), function (el) {
      el.addEventListener('input', updateAppliedHint);
      el.addEventListener('change', updateAppliedHint);
    });
    var runBtn = $('scrRunBtn');
    if (runBtn) runBtn.addEventListener('click', run);
    ['scrToPortfolio', 'scrToFollow'].forEach(function (id) {
      var transfer = $(id);
      if (!transfer) return;
      transfer.addEventListener('click', function () {
        if (!validateInputs()) return;
        var conditions = buildPayload();
        var sort = conditions.sort;
        delete conditions.sort;
        delete conditions.limit;
        delete conditions.refresh_features;
        try {
          if (id === 'scrToFollow') {
            var keys = Object.keys(conditions.market || {}).filter(function (key) {
              return key !== 'exclude_st' && key !== 'exclude_limit_up';
            });
            if (!keys.length && !Object.keys(conditions).some(function (key) { return key !== 'market'; })) {
              toast('请设置选股条件，仅排除 ST 或涨停股不能自动跟单。');
              return;
            }
            sessionStorage.setItem('lumo.autoFollow.fromScreener', JSON.stringify({ conditions: conditions, sort: sort }));
            window.location.assign('/desktop/settings?from=screener#autoFollowForm');
          } else {
            sessionStorage.setItem('lumo.portfolio.fromScreener', JSON.stringify(conditions));
            window.location.assign('/desktop/portfolio?from=screener');
          }
        } catch (err) {
          renderError('无法暂存当前条件，请检查本地存储权限。');
        }
      });
    });
    var resetBtn = $('scrResetBtn');
    if (resetBtn) resetBtn.addEventListener('click', function () {
      resetAll();
      if (!$('scrResearch')) {
        state.page = 1;
        render();
      }
    });
    var exportBtn = $('scrExportCsv');
    if (exportBtn) exportBtn.addEventListener('click', exportCsv);

    var pageSize = $('scrPageSize');
    if (pageSize) pageSize.addEventListener('change', function () {
      state.pageSize = Number(pageSize.value) || 50;
      state.page = 1;
      render();
    });
    var search = $('scrSearch');
    if (search) search.addEventListener('input', function () {
      state.query = search.value || '';
      state.page = 1;
      render();
    });

    var table = $('scrResultTable');
    if (table) {
      function sortResults(key, direction) {
        state.sortKey = key;
        state.sortDir = direction;
        state.page = 1;
        render();
        table.scrollTop = 0;
      }
      var sort = $('scrSort');
      if (sort && !$('scrResearch')) sort.addEventListener('change', function () {
        if (state.payload) sortResults(sort.value, -1);
      });
      table.addEventListener('click', async function (ev) {
        var pageBtn = ev.target.closest ? ev.target.closest('[data-scr-page]') : null;
        if (pageBtn && !pageBtn.disabled) {
          state.page = Number(pageBtn.dataset.scrPage) || 1;
          render();
          return;
        }
        var sortTh = ev.target.closest ? ev.target.closest('[data-scr-sort]') : null;
        if (sortTh) {
          var key = sortTh.dataset.scrSort;
          sortResults(key, nextDirection(key));
          // 重绘会替换原按钮，保留键盘焦点以便连续切换方向。
          var button = table.querySelector('th.sorted .scr-sort-btn');
          if (button) button.focus({ preventScroll: true });
          return;
        }
        var addBtn = ev.target.closest ? ev.target.closest('[data-scr-add]') : null;
        if (addBtn) {
          try {
            await window.fetchJson('/api/watchlist/add', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ code: addBtn.dataset.scrAdd, name: addBtn.dataset.scrName || '' })
            });
            toast('已加入自选: ' + addBtn.dataset.scrAdd);
          } catch (err) {
            toast('加自选失败: ' + (err && err.message ? err.message : err));
          }
          return;
        }
        var anaBtn = ev.target.closest ? ev.target.closest('[data-scr-ana]') : null;
        if (anaBtn && typeof window.openStockContext === 'function') {
          window.openStockContext({
            stock_code: anaBtn.dataset.scrAna,
            stock_name: anaBtn.dataset.scrName || ''
          });
        }
      });

      table.addEventListener('dblclick', function (ev) {
        var tr = ev.target.closest ? ev.target.closest('[data-scr-row]') : null;
        if (!tr || !tr.dataset.scrRow) return;
        if (typeof window.openStockContext === 'function') {
          window.openStockContext({ stock_code: tr.dataset.scrRow, stock_name: tr.dataset.scrName || '' });
        }
      });
    }
  }

  initAdv();
  initChips();
  initBull();
  bind();
  updateAppliedHint();
  if ($('scrResearch')) {
    // 增强模块沿用原控件的参数组装、校验、结果表格和自选操作。
    window.lumoScreenerControls = {
      buildPayload: buildPayload, reset: resetAll, hint: updateAppliedHint, validate: validateInputs,
      esc: esc, render: render, error: renderError,
      clear: function (message) {
        state.payload = null;
        $('scrResultMeta').textContent = '--';
        $('scrNotes').textContent = '';
        $('scrResultTable').textContent = message;
      },
      show: function (payload) {
        state.payload = payload;
        state.page = 1;
        state.sortKey = '';
        render();
      }
    };
  }
  // 稍等压缩包内那条 meta 请求先落地,再覆盖成带缓存规模的版本
  setTimeout(loadMeta, 600);

  // 覆盖压缩包内旧的 meta 文案:额外展示本地日K/形态缓存规模与有效期,
  // 让「第二次选股为什么变快」对用户可见。
  var bullMetaTries = 0;
  async function loadMeta() {
    var box = $('scrMetaLine');
    if (!box || typeof window.fetchJson !== 'function') return;
    try {
      var data = await window.fetchJson('/api/screener/meta');
      var bull = (data && data.bull) || {};
      applyBullMeta(bull);
      // 牛股面板在后端后台预热(首次要读 61 日全市场行):没算完就隔几秒再问,拿到命中数为止
      if ((bull.strategies || []).length && !bull.date && !bull.reason && bullMetaTries < 6) {
        bullMetaTries += 1;
        setTimeout(loadMeta, 3000);
      }
      var dims = (data && data.dims) || {};
      var defaults = (data && data.presets && data.presets.defaults) || {};
      Array.prototype.forEach.call(document.querySelectorAll('[data-scr-param]'), function (input) {
        var key = input.dataset.scrParam;
        if (defaults[key] !== undefined) input.placeholder = key === 'amount_min' && defaults[key] === 0
          ? '不限' : '默认 ' + defaults[key];
      });
      var bits = [];
      if (dims.flow) bits.push('资金流 ' + (dims.flow.date || '无') + '(' + (dims.flow.rows || 0) + '只)');
      if (dims.radar) bits.push('量化雷达 ' + (dims.radar.date || '无') + '(' + (dims.radar.rows || 0) + ')');
      if (dims.dragon) bits.push('龙虎榜 ' + (dims.dragon.date || '无'));
      if (dims.opportunity) bits.push('机会分 ' + (dims.opportunity.date || '无') + '(' + (dims.opportunity.rows || 0) + '只)');
      if (bull.date) bits.push('牛股挖掘 ' + bull.date);
      var cache = (data && data.cache) || {};
      if (cache.feature) {
        var ttlMin = Math.max(1, Math.round((cache.ttl_seconds || 0) / 60));
        bits.push('日K缓存 ' + cache.feature + ' 只(有效 ' + ttlMin + ' 分钟)');
      }
      box.textContent = '本地数据面: ' + bits.join(' · ');
    } catch (err) {
      box.textContent = '数据面读取失败';
    }
  }
})();
