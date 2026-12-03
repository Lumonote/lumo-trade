(() => {
  'use strict';
  const root = document.getElementById('stockJournalRoot');
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const API = '/api/stock-journal';
  const STORAGE = 'lumo.stock-journal.draft.v1';
  const REVIEW_STORAGE = 'lumo.stock-journal.review-drafts.v1';
  const body = $('sjBody');
  const fields = ['sjTitle', 'sjBody', 'sjJournalDate', 'sjKind', 'sjReviewOn', 'sjThesis', 'sjEvidence', 'sjCounterevidence', 'sjPlan', 'sjConfidence'];
  const filterIds = ['sjSearch', 'sjStockFilter', 'sjSectorFilter'];
  const kindLabels = { observation: '观察', research: '公司研究', decision: '投资决策', review: '交易复盘' };
  const templates = {
    observation: { kind: 'observation', text: '今天观察到什么：\n\n我现在的判断：\n\n值得继续验证的问题：\n' },
    research: { kind: 'research', text: '公司为什么能够增长：\n\n关键经营证据与估值依据：\n\n竞争优势与主要风险：\n\n什么变化会让我重新评估：\n' },
    difference: { kind: 'decision', text: '市场普遍相信什么：\n\n我的不同判断：\n\n支持预期差的证据：\n\n乐观 / 中性 / 悲观情景：\n\n证伪条件与下一步行动：\n' },
    review: { kind: 'review', text: '当初的判断与计划：\n\n实际发生了什么：\n\n判断、执行、信息与运气各起了什么作用：\n\n下一次保留或修改哪条规则：\n' },
  };
  const uid = () => (globalThis.crypto?.randomUUID?.() || 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const n = Math.floor(Math.random() * 16); return (c === 'x' ? n : ((n & 3) | 8)).toString(16);
  }));
  function todayDate() {
    const parts = Object.fromEntries(new Intl.DateTimeFormat('en', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date()).map((part) => [part.type, part.value]));
    return `${parts.year}-${parts.month}-${parts.day}`;
  }
  const blank = (date = todayDate()) => ({ id: uid(), title: '', body: '', journal_date: date, kind: 'observation', review_on: '', decision: {}, links: [] });
  let draft = blank();
  let current = null;
  let saving = false;
  let composing = false;
  let persistTimer;
  let searchTimer;
  let mentionTimer;
  let mention = null;
  let optionIndex = 0;
  let options = [];
  let mentionSeq = 0;
  let detailSeq = 0;
  let listSeq = 0;
  let listOffset = 0;
  let stockAbort;
  let listAbort;
  let reviewId = uid();
  let reviewDrafts = {};
  let selectedDay = todayDate();
  let calendarMonth = selectedDay.slice(0, 7);
  let calendarDays = new Map();
  let calendarReady = false;
  let calendarSeq = 0;
  let calendarAbort;
  const composingFilters = new Set();
  const searchCache = new Map();
  const pending = new Map();

  function node(tag, className, text) {
    const n = document.createElement(tag);
    if (className) n.className = className;
    if (text !== undefined) n.textContent = String(text);
    return n;
  }
  function notice(text, error = false) {
    const n = $('sjNotice'); n.textContent = text; n.hidden = !text; n.classList.toggle('sj-error', error);
  }
  function display(value) {
    if (value === null || value === undefined || value === '') return '未知';
    if (typeof value === 'number') return Number.isFinite(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits: 4 }) : '未知';
    if (Array.isArray(value)) return value.map(display).join(' / ') || '未知';
    if (typeof value === 'object') return Object.entries(value).map(([k, v]) => `${k}: ${display(v)}`).join(' · ');
    return String(value);
  }
  function money(value) {
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '未知';
    return Number(value).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  function percent(value) {
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '未知';
    return `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(2)}%`;
  }
  function stamp(value) {
    if (!value) return '时点未知';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false });
  }
  async function request(path, opts = {}) {
    const { signal, ...other } = opts;
    const controller = new AbortController();
    const abort = () => controller.abort();
    if (signal?.aborted) controller.abort();
    else signal?.addEventListener('abort', abort, { once: true });
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; abort(); }, 45000);
    try {
      const response = await fetch(API + path, { ...other, signal: controller.signal, headers: { 'Content-Type': 'application/json', ...other.headers } });
      const result = await response.json();
      if (!response.ok || result.error || result.success === false) {
        const error = new Error(result.error || '请求失败，请稍后重试'); error.status = response.status; throw error;
      }
      return result;
    } catch (error) {
      if (timedOut) { const timeoutError = new Error('请求超时，请稍后重试'); timeoutError.name = 'TimeoutError'; throw timeoutError; }
      throw error;
    } finally {
      clearTimeout(timeout); signal?.removeEventListener('abort', abort);
    }
  }
  const post = (path, data) => request(path, { method: 'POST', body: JSON.stringify(data) });

  function civilDate(year, month, day) {
    const result = new Date(0); result.setUTCFullYear(year, month, day); result.setUTCHours(12, 0, 0, 0); return result;
  }
  function civilKey(date) {
    return `${String(date.getUTCFullYear()).padStart(4, '0')}-${String(date.getUTCMonth() + 1).padStart(2, '0')}-${String(date.getUTCDate()).padStart(2, '0')}`;
  }
  function dayLabel(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value || '')) return '全部日期';
    const [year, month, day] = value.split('-').map(Number);
    return `${year}年${month}月${day}日`;
  }
  function hasDraft() { return Boolean(draft.title.trim() || draft.body.trim() || draft.links.length || Object.values(draft.decision).some(Boolean)); }
  function updateDateNotice() {
    const date = $('sjJournalDate').value;
    const note = $('sjDateNotice');
    note.hidden = !date || date === todayDate();
    note.textContent = date < todayDate() ? '这是一篇补记。记录日期用于归档；关联行情仍按实际获取时点保存，不会回填成过去的价格。' : '这是一篇未来计划。记录日期用于归档；关联行情仍是实际获取时的数据，不代表未来行情。';
  }
  function updateDayHeading() {
    $('sjSelectedDay').textContent = selectedDay ? dayLabel(selectedDay) : '全部日期';
    const item = calendarDays.get(selectedDay);
    $('sjDayDescription').textContent = selectedDay ? (calendarReady && selectedDay.startsWith(calendarMonth) ? `${item?.count || 0} 篇记录` : '当日记录') : '按时间查看所有记录';
    $('sjWriteDay').textContent = selectedDay ? '为这一天写记录' : '写今日日记';
    $('sjSearch').placeholder = selectedDay ? '当日关键词：正文、股票、板块…' : '全部关键词：正文、股票、板块…';
    updateFilterScope();
  }
  function hasFilters() { return filterIds.some((id) => $(id).value.trim()); }
  function updateFilterScope() {
    $('sjFilterScope').textContent = `${selectedDay ? `仅查 ${selectedDay}` : '搜索全部日期'}${hasFilters() ? ' · 叠加搜索条件' : ''}`;
    $('sjClearFilters').hidden = !hasFilters();
    $('sjFilterHelp').textContent = `名称支持部分匹配，空格分隔的关键词同时匹配。股票与板块依据已保存快照；月历数量始终统计全部日记。${selectedDay ? '切换日期保留筛选，跨日查找请点「查看全部记录」。' : ''}`;
  }
  function invalidateList() {
    clearTimeout(searchTimer); ++listSeq; listAbort?.abort(); listOffset = 0;
    $('sjLoadMore').disabled = true; $('sjCount').textContent = '正在搜索…';
    updateFilterScope();
  }
  function queueFilterSearch() {
    ++detailSeq; invalidateList();
    if (!composingFilters.size) searchTimer = setTimeout(loadList, 180);
  }
  function showAllDays() {
    if (saving || $('sjReviewSave').disabled) return;
    ++detailSeq; selectedDay = ''; renderCalendar(); invalidateList(); loadList();
  }
  function setView(view) {
    $('sjCalendar').hidden = view === 'writing';
    $('sjCalendarView').setAttribute('aria-pressed', String(view !== 'writing'));
    $('sjWritingView').setAttribute('aria-pressed', String(view === 'writing'));
    root.dataset.journalView = view;
  }
  function renderCalendar() {
    const [year, month] = calendarMonth.split('-').map(Number);
    $('sjMonthLabel').textContent = `${year}年 ${month}月`;
    $('sjMonthPicker').value = calendarMonth;
    const first = civilDate(year, month - 1, 1);
    const offset = (first.getUTCDay() + 6) % 7;
    const grid = $('sjCalendarGrid'); grid.replaceChildren();
    const today = todayDate();
    for (let index = 0; index < 42; index += 1) {
      const date = civilDate(year, month - 1, 1 - offset + index);
      const key = civilKey(date);
      const inMonth = key.startsWith(calendarMonth);
      const item = inMonth ? calendarDays.get(key) : null;
      const button = node('button', `sj-calendar-day${inMonth ? '' : ' sj-outside'}${key === today ? ' sj-is-today' : ''}`);
      button.type = 'button'; button.dataset.date = key; button.disabled = saving || $('sjReviewSave').disabled;
      button.setAttribute('aria-pressed', String(key === selectedDay));
      button.setAttribute('aria-label', `${dayLabel(key)}${key === today ? '，今天' : ''}${inMonth && calendarReady ? `，${item?.count || 0}篇记录` : ''}`);
      const top = node('span', 'sj-calendar-date-line');
      top.append(node('span', 'sj-calendar-date', date.getUTCDate()));
      if (item?.count) top.append(node('span', 'sj-calendar-count', `${item.count} 篇`));
      else if (key === today) top.append(node('span', 'sj-calendar-count', '今天'));
      button.append(top);
      if (item?.entries?.length) {
        const titles = node('span', 'sj-calendar-titles');
        item.entries.slice(0, 3).forEach((entry) => titles.append(node('span', 'sj-calendar-entry', entry.title || kindLabels[entry.kind] || '投资记录')));
        button.append(titles);
        if (item.count > 3) button.append(node('span', 'sj-calendar-more', `另有 ${item.count - 3} 篇`));
      } else if (inMonth) button.append(node('span', 'sj-calendar-add', '＋ 记录这一天'));
      button.addEventListener('click', () => selectDay(key));
      grid.append(button);
    }
    updateDayHeading();
  }
  async function loadCalendar() {
    const seq = ++calendarSeq;
    calendarAbort?.abort(); calendarAbort = new AbortController();
    calendarReady = false; calendarDays = new Map(); renderCalendar();
    $('sjMonthSummary').textContent = '正在读取本月记录…';
    try {
      const result = await request(`/calendar?month=${encodeURIComponent(calendarMonth)}`, { signal: calendarAbort.signal });
      if (seq !== calendarSeq) return;
      calendarDays = new Map((result.days || []).map((day) => [day.date, day])); calendarReady = true;
      const total = [...calendarDays.values()].reduce((sum, day) => sum + Number(day.count || 0), 0);
      $('sjMonthSummary').textContent = total ? `${calendarDays.size} 个记录日 · ${total} 篇日记` : '这个月尚无记录，点击任意日期开始。';
      renderCalendar();
    } catch (error) {
      if (seq !== calendarSeq || error.name === 'AbortError') return;
      $('sjMonthSummary').textContent = '月历记录读取失败，可切换月份重试；仍可选择日期写作。';
    }
  }
  function changeMonth(delta) {
    const [year, month] = calendarMonth.split('-').map(Number);
    const next = civilDate(year, month - 1 + delta, 1);
    if (next.getUTCFullYear() < 1 || next.getUTCFullYear() > 9999) return;
    calendarMonth = civilKey(next).slice(0, 7); loadCalendar();
  }
  function alignEmptyDraft(date) {
    if (!hasDraft()) draft.journal_date = date;
    else if (draft.journal_date !== date) notice(`正在保留 ${dayLabel(draft.journal_date)} 的未保存草稿，日期和内容均未改变。可先保存草稿，再为选中日期新建；也可在编辑器中明确修改记录日期。`);
  }
  function writeSelectedDay() {
    if (saving || $('sjReviewSave').disabled) return;
    persist(); alignEmptyDraft(selectedDay || todayDate()); showDraft(); setView('writing'); persist();
    $('sjWorkspace').scrollIntoView({ block: 'start' }); body.focus({ preventScroll: true });
  }
  function selectDay(date) {
    if (saving || $('sjReviewSave').disabled) return;
    persist(); persistReview(); ++detailSeq;
    selectedDay = date;
    composingFilters.clear(); invalidateList();
    if (date.slice(0, 7) !== calendarMonth) { calendarMonth = date.slice(0, 7); loadCalendar(); }
    else renderCalendar();
    loadList(false, true);
    $('sjWorkspace').scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  function readEditor() {
    if (current) return;
    draft.title = $('sjTitle').value;
    draft.body = body.value;
    draft.journal_date = $('sjJournalDate').value || todayDate();
    draft.kind = $('sjKind').value;
    draft.review_on = $('sjReviewOn').value;
    draft.decision = { thesis: $('sjThesis').value, evidence: $('sjEvidence').value, counterevidence: $('sjCounterevidence').value, plan: $('sjPlan').value, confidence: $('sjConfidence').value };
  }
  function persist() {
    clearTimeout(persistTimer);
    readEditor();
    try {
      localStorage.setItem(STORAGE, JSON.stringify(draft));
      if (!current && !saving) $('sjSaveState').textContent = '草稿已保存在此设备';
      return true;
    } catch (_) {
      if (!current) $('sjSaveState').textContent = '本地草稿不可用，请及时保存日记';
      return false;
    }
  }
  function changed() {
    if (current || saving) return;
    ++detailSeq;
    readEditor();
    updateDateNotice();
    $('sjWordCount').textContent = `${body.value.length.toLocaleString('zh-CN')} 字`;
    $('sjSaveState').textContent = '正在保存本地草稿…';
    clearTimeout(persistTimer); persistTimer = setTimeout(persist, 250);
  }
  function fillForm(entry, readonly) {
    const d = entry.decision || {};
    const values = { sjTitle: entry.title, sjBody: entry.body, sjJournalDate: entry.journal_date || todayDate(), sjKind: entry.kind || 'observation', sjReviewOn: entry.review_on, sjThesis: d.thesis, sjEvidence: d.evidence, sjCounterevidence: d.counterevidence, sjPlan: d.plan, sjConfidence: d.confidence };
    for (const id of fields) {
      const field = $(id); field.value = values[id] || '';
      if (field.tagName === 'SELECT') field.disabled = readonly;
      else field.readOnly = readonly;
    }
    $('sjMode').textContent = readonly ? `${kindLabels[entry.kind] || '记录'} · ${stamp(entry.created_at)}` : '新记录';
    $('sjSaveState').textContent = readonly ? '原始记录已固定' : '草稿仅保存在此设备';
    $('sjWordCount').textContent = `${body.value.length.toLocaleString('zh-CN')} 字`;
    $('sjTemplateBar').hidden = readonly;
    $('sjMentionButton').hidden = readonly;
    $('sjSave').hidden = readonly;
    $('sjExport').hidden = !readonly;
    $('sjReviews').hidden = !readonly;
    $('sjSaveHint').textContent = readonly ? '原始判断与当时快照保留，新的认识可在下方追加。' : '保存后保留原始判断；新的认识通过复盘追加。';
    $('sjDecisionFields').open = readonly && Object.values(d).some(Boolean);
    updateDateNotice();
    hideMention();
  }
  function showDraft() {
    if (saving || $('sjReviewSave').disabled) return;
    persistReview();
    ++detailSeq;
    current = null;
    fillForm(draft, false);
    renderSnapshots();
    markActive();
    $('sjTitle').focus({ preventScroll: true });
  }
  function markActive() {
    for (const item of $('sjEntries').querySelectorAll('[data-entry-id]')) item.setAttribute('aria-current', String(item.dataset.entryId === current?.id));
  }
  async function loadList(append = false, openSelected = false) {
    append = append === true;
    const seq = ++listSeq;
    listAbort?.abort(); listAbort = new AbortController();
    const offset = append ? listOffset : 0;
    const navigationSeq = detailSeq;
    $('sjLoadMore').disabled = true;
    const query = new URLSearchParams({ q: $('sjSearch').value.trim(), stock: $('sjStockFilter').value.trim(), sector: $('sjSectorFilter').value.trim(), day: selectedDay, limit: '50', offset: String(offset) });
    try {
      const data = await request(`/entries?${query}`, { signal: listAbort.signal });
      if (seq !== listSeq) return;
      const entries = data.entries || [];
      $('sjCount').textContent = `${data.total ?? entries.length} 篇`;
      listOffset = offset + entries.length;
      $('sjLoadMore').hidden = !data.has_more;
      const container = $('sjEntries'); if (!append) container.replaceChildren();
      const filtered = Boolean(query.get('q') || query.get('stock') || query.get('sector'));
      if (!entries.length && !append) {
        container.append(node('p', 'sj-empty', filtered ? (selectedDay ? '这一天没有匹配的记录。可保留筛选并搜索全部日期。' : '没有匹配的记录。试试更短的股票名、代码或板块名。') : '第一篇日记，从一个值得验证的判断开始。'));
        if (filtered && selectedDay) {
          const expand = node('button', 'sj-text-button sj-filter-expand', '按当前条件搜索全部日期'); expand.type = 'button'; expand.addEventListener('click', showAllDays); container.append(expand);
        }
      }
      entries.forEach((entry) => {
        const button = node('button', 'sj-entry'); button.type = 'button'; button.dataset.entryId = entry.id;
        button.append(node('strong', '', entry.title || '未命名记录'), node('p', '', entry.body || entry.excerpt || ''), node('small', '', `${entry.journal_date ? dayLabel(entry.journal_date) : stamp(entry.created_at)} · ${kindLabels[entry.kind] || '记录'}`));
        button.addEventListener('click', () => openEntry(entry.id)); container.append(button);
      });
      markActive();
      $('sjDayDescription').textContent = `${data.total ?? entries.length} 篇${filtered ? '匹配' : ''}记录`;
      if (openSelected && navigationSeq === detailSeq && !saving && !$('sjReviewSave').disabled) {
        if (entries.length) openEntry(entries[0].id);
        else { alignEmptyDraft(selectedDay || todayDate()); showDraft(); persist(); }
      }
    } catch (err) {
      if (seq !== listSeq || err.name === 'AbortError') return;
      if (append) notice('更多日记读取失败，请重试。', true);
      else {
        $('sjEntries').replaceChildren(node('p', 'sj-empty', '日记读取失败。可继续写草稿，或点击下方重新读取。'));
        $('sjCount').textContent = '读取失败'; $('sjLoadMore').hidden = true;
      }
    } finally { if (seq === listSeq) $('sjLoadMore').disabled = false; }
  }
  async function openEntry(id) {
    if (saving || $('sjReviewSave').disabled) return;
    persist(); persistReview(); hideMention();
    const seq = ++detailSeq;
    try {
      const data = await request(`/entries/${encodeURIComponent(id)}`);
      if (seq !== detailSeq) return;
      current = data.entry; fillForm(current, true); renderSnapshots(); renderReviews(); markActive(); notice('');
      const reviewDraft = reviewDrafts[id] || {};
      $('sjReviewBody').value = reviewDraft.body || ''; $('sjReviewProcess').value = reviewDraft.process || ''; $('sjReviewOutcome').value = reviewDraft.outcome || ''; reviewId = reviewDraft.id || uid();
    } catch (err) { if (seq === detailSeq) notice(`读取失败：${err.message}`, true); }
  }

  function grid(entries) {
    const dl = node('dl', 'sj-data-grid');
    for (const [label, value] of entries) dl.append(node('dt', '', label), node('dd', '', display(value)));
    return dl;
  }
  function detail(title, child) {
    const element = node('details'); element.append(node('summary', '', title), child); return element;
  }
  function dataMeta(asOf, source) { return node('p', 'sj-data-meta', `${asOf || '时点未知'} · ${source || '来源未知'}`); }
  function renderSnapshot(snapshot, link) {
    const card = node('section', 'sj-snapshot');
    const head = node('div', 'sj-snapshot-head');
    const title = node('h4', '', snapshot?.name || link.name || link.code); title.append(node('small', '', snapshot?.code || link.code)); head.append(title);
    if (!current) {
      const remove = node('button', 'sj-remove', '×'); remove.type = 'button'; remove.title = '移除关联快照（保留正文）'; remove.setAttribute('aria-label', `移除 ${link.name || link.code} 的关联快照`);
      remove.disabled = saving;
      remove.addEventListener('click', () => { draft.links = draft.links.filter((item) => item.key !== link.key); persist(); renderSnapshots(); }); head.append(remove);
    }
    card.append(head);
    if (!snapshot) {
      card.append(node('p', 'sj-loading', link.status === 'pending' ? '正在保存当时的行情与指标快照…' : (link.error || '快照尚未取得，请重新获取。')));
      if (link.status !== 'pending' && !current) {
        const retry = node('button', 'sj-text-button', '重新获取快照'); retry.type = 'button'; retry.disabled = saving; retry.addEventListener('click', () => fetchSnapshot(link)); card.append(retry);
      }
      return card;
    }
    const quote = snapshot.quote || {};
    const price = node('div', 'sj-quote'); const change = node('span', Number(quote.change_pct) > 0 ? 'sj-up' : Number(quote.change_pct) < 0 ? 'sj-down' : '', percent(quote.change_pct));
    price.append(node('strong', '', money(quote.price)), change); card.append(price);
    card.append(node('p', 'sj-data-meta', quote.kind === 'daily_close' ? '历史日线收盘价 · 非记录时实时价' : quote.kind === 'cached_quote' ? '本地缓存报价 · 以行情时点为准' : quote.kind === 'unavailable' ? '价格暂不可得' : '记录时取得的报价'));
    card.append(dataMeta(quote.as_of, quote.source), node('p', 'sj-data-meta', `快照保存于 ${stamp(snapshot.captured_at)}`));
    const sector = snapshot.sector || {};
    card.append(node('span', 'sj-sector-label', `所属板块 · ${sector.name || '未知'}`));
    const market = snapshot.market || {};
    const marketContent = node('div');
    if (market.indices?.length) market.indices.forEach((index) => {
      marketContent.append(grid([[index.name || index.code || '指数', money(index.value)], ['涨跌幅', percent(index.change_pct)]]), dataMeta(index.as_of, index.source));
    }); else marketContent.append(node('p', 'sj-data-meta', '大盘指数数据未知'));
    if (market.breadth) {
      marketContent.append(grid([['上涨 / 下跌 / 平盘', `${display(market.breadth.up)} / ${display(market.breadth.down)} / ${display(market.breadth.flat)}`], ['统计股票数', market.breadth.total]]), dataMeta(market.breadth.as_of, market.breadth.source));
    }
    card.append(detail('大盘环境', marketContent));
    const sectors = node('div');
    if (sector.change_pct !== undefined || sector.member_count !== undefined) {
      sectors.append(grid([['行业等权涨跌幅', percent(sector.change_pct)], ['行业上涨比例', sector.breadth == null ? null : percent(Number(sector.breadth) * 100)], ['统计成分股', sector.member_count]]));
      if (sector.provisional) sectors.append(node('p', 'sj-warning', '行业表现含未完成统计。'));
    }
    (sector.boards || []).forEach((board) => {
      if (typeof board === 'string') sectors.append(node('p', 'sj-data-meta', board));
      else sectors.append(grid([[board.name || '板块', percent(board.change_pct)]]), dataMeta(board.as_of, board.source));
    });
    if (!sector.boards?.length) sectors.append(node('p', 'sj-data-meta', '板块表现数据未知'));
    sectors.append(dataMeta(sector.as_of, sector.source)); card.append(detail('行业与概念板块', sectors));
    const technical = snapshot.technical || {};
    const technicalContent = node('div');
    const indicatorLabels = { RSI14: 'RSI (14)', MACD_DIF: 'MACD · DIF', MACD_DEA: 'MACD · DEA', MACD_HIST: 'MACD · 柱', KDJ_K: 'KDJ · K', KDJ_D: 'KDJ · D', KDJ_J: 'KDJ · J', ATR14: 'ATR (14)', BOLL_UPPER: 'BOLL · 上轨', BOLL_MIDDLE: 'BOLL · 中轨', BOLL_LOWER: 'BOLL · 下轨' };
    const indicators = Object.entries(technical.indicators || {});
    if (indicators.length) technicalContent.append(grid(indicators.map(([key, value]) => [indicatorLabels[key] || key, value])));
    else technicalContent.append(node('p', 'sj-data-meta', '技术指标数据不足'));
    technicalContent.append(grid([['周期 / 复权', `${technical.period === '1d' ? '日线' : display(technical.period)} / ${display(technical.adjustment)}`], ['样本 K 线数', technical.bars_count]]), dataMeta(technical.as_of, technical.source));
    if (technical.parameters) technicalContent.append(detail('计算参数', grid(Object.entries(technical.parameters))));
    card.append(detail('技术指标与计算口径', technicalContent));
    const dailyBar = quote.daily_bar || {};
    const dailyMetrics = quote.daily_metrics || {};
    const unit = (value) => value && value !== 'unknown' ? value : '单位未知';
    if (quote.daily_bar) {
      const bars = node('div');
      bars.append(grid([['开盘 / 收盘', `${money(dailyBar.open)} / ${money(dailyBar.close)}`], ['最高 / 最低', `${money(dailyBar.high)} / ${money(dailyBar.low)}`], [`成交量（${unit(dailyBar.volume_unit)}）`, dailyBar.volume], [`成交额（${unit(dailyBar.amount_unit)}）`, dailyBar.amount], ['复权口径', dailyBar.adjustment]]), dataMeta(dailyBar.date, dailyBar.source));
      card.append(detail('最近日线量价', bars));
    }
    if (quote.daily_metrics) {
      const metrics = node('div');
      metrics.append(grid([['换手率', percent(dailyMetrics.turnover)], ['量比', dailyMetrics.volume_ratio], ['振幅', percent(dailyMetrics.amplitude)], [`主力净流入（${unit(dailyMetrics.main_net_inflow_unit)}）`, dailyMetrics.main_net_inflow]]), dataMeta(dailyMetrics.as_of, dailyMetrics.source));
      card.append(detail('成交与资金指标', metrics));
    }
    (snapshot.warnings || []).forEach((warning) => card.append(node('p', 'sj-warning', typeof warning === 'string' ? warning : display(warning))));
    return card;
  }
  function renderSnapshots() {
    const container = $('sjSnapshots'); container.replaceChildren();
    const links = current ? (current.snapshots || []).map((snapshot) => ({ snapshot, code: snapshot.code })) : draft.links;
    $('sjSnapshotCount').textContent = `${links.length} 只股票`;
    if (!links.length) {
      const empty = node('div', 'sj-context-empty');
      empty.append(node('span', 'sj-at-symbol', '@'), node('h4', '', current ? '这篇日记没有关联快照' : '让股票带上上下文'), node('p', '', current ? '正文保留了当时的判断。' : '在正文输入 @，选择股票后，价格、板块、大盘和技术指标会出现在这里。'), node('span', '', '名称 / 代码 · 键盘即可完成')); container.append(empty);
    } else links.forEach((link) => container.append(renderSnapshot(link.snapshot, link)));
  }
  function fetchSnapshot(link) {
    link.status = 'pending'; link.error = ''; renderSnapshots();
    const task = post('/snapshots', { code: link.code, name: link.name }).then((data) => {
      if (!data.snapshot?.id) throw new Error('未返回可保存的快照');
      link.snapshot = data.snapshot; link.status = 'ready';
    }).catch((err) => {
      link.status = 'error'; link.error = err.name === 'AbortError' ? '快照获取超时，草稿已保留。' : `快照未取得：${err.message}`;
    }).finally(() => { pending.delete(link.key); persist(); renderSnapshots(); });
    pending.set(link.key, task); return task;
  }

  function mentionAtCursor() {
    if (current || saving || composing || body.selectionStart !== body.selectionEnd) return null;
    const before = body.value.slice(0, body.selectionStart);
    const match = before.match(/@([^\s@()（）]{0,24})$/u);
    return match ? { start: before.length - match[0].length, end: before.length, query: match[1] } : null;
  }
  function hideMention() {
    clearTimeout(mentionTimer); ++mentionSeq; stockAbort?.abort(); mention = null;
    $('sjMention').hidden = true; body.setAttribute('aria-expanded', 'false'); body.removeAttribute('aria-activedescendant');
  }
  function positionMention() {
    const style = getComputedStyle(body);
    const mirror = node('div');
    Object.assign(mirror.style, { position: 'absolute', visibility: 'hidden', top: '0', left: '0', width: `${body.clientWidth}px`, whiteSpace: 'pre-wrap', overflowWrap: 'break-word', boxSizing: 'border-box' });
    for (const prop of ['fontFamily', 'fontSize', 'fontWeight', 'lineHeight', 'letterSpacing', 'paddingTop', 'paddingLeft', 'paddingRight', 'paddingBottom']) mirror.style[prop] = style[prop];
    mirror.textContent = body.value.slice(0, body.selectionStart); const marker = node('span', '', '|'); mirror.append(marker); document.body.append(mirror);
    const y = marker.offsetTop - body.scrollTop; const x = marker.offsetLeft; mirror.remove();
    $('sjMention').style.top = `${Math.max(0, Math.min(y + 28, body.clientHeight - 25))}px`;
    $('sjMention').style.left = `${Math.max(0, Math.min(x, body.clientWidth - Math.min(390, body.clientWidth)))}px`;
  }
  function paintOptions(rows, status, preserveSelection = false) {
    const selectedCode = preserveSelection ? options[optionIndex]?.code : null;
    options = rows; optionIndex = selectedCode ? rows.findIndex((stock) => stock.code === selectedCode) : 0;
    const list = $('sjStockOptions'); list.replaceChildren();
    $('sjMentionStatus').textContent = status;
    if (!rows.length) list.append(node('div', 'sj-no-options', status === '正在搜索…' ? '正在搜索股票…' : mention?.query ? '没有匹配股票，试试名称或完整代码。' : '暂无最近或自选股票，请输入名称或代码。'));
    rows.forEach((stock, index) => {
      const option = node('div', 'sj-option'); option.id = `sjOption${index}`; option.setAttribute('role', 'option');
      const name = node('span', '', stock.name || stock.code); name.append(node('small', '', stock.code));
      const quote = node('span', '', stock.price == null ? (stock.sector || '') : money(stock.price));
      if (stock.price != null) quote.append(node('small', Number(stock.change_pct) > 0 ? 'sj-up' : Number(stock.change_pct) < 0 ? 'sj-down' : '', percent(stock.change_pct)));
      option.append(name, quote);
      option.addEventListener('pointerdown', (event) => { event.preventDefault(); selectStock(stock); });
      option.addEventListener('mouseenter', () => { optionIndex = index; highlightOption(); }); list.append(option);
    });
    highlightOption();
  }
  function highlightOption() {
    const all = $('sjStockOptions').querySelectorAll('[role=option]');
    all.forEach((item, index) => item.setAttribute('aria-selected', String(index === optionIndex)));
    if (all[optionIndex]) body.setAttribute('aria-activedescendant', all[optionIndex].id);
    else body.removeAttribute('aria-activedescendant');
  }
  function updateMention() {
    const active = mentionAtCursor();
    if (!active) return hideMention();
    if (mention?.query === active.query && mention.start === active.start && !$('sjMention').hidden) { mention = active; return; }
    mention = active;
    $('sjMention').hidden = false; body.setAttribute('aria-expanded', 'true'); positionMention();
    const seq = ++mentionSeq;
    clearTimeout(mentionTimer); stockAbort?.abort();
    const cached = searchCache.get(active.query);
    const quick = cached || (searchCache.get('') || []).filter((s) => `${s.code} ${s.name} ${s.sector || ''}`.toLowerCase().includes(active.query.toLowerCase()));
    paintOptions(quick, quick.length ? (active.query ? '匹配股票' : '最近与自选') : '正在搜索…');
    mentionTimer = setTimeout(async () => {
      stockAbort = new AbortController();
      try {
        const result = await request(`/stocks?q=${encodeURIComponent(active.query)}`, { signal: stockAbort.signal });
        if (seq !== mentionSeq || !mention) return;
        const rows = result.stocks || []; searchCache.set(active.query, rows);
        if (searchCache.size > 80) searchCache.delete(searchCache.keys().next().value);
        paintOptions(rows, active.query ? '匹配股票' : '最近与自选', true);
      } catch (err) {
        if (seq !== mentionSeq || err.name === 'AbortError') return;
        $('sjMentionStatus').textContent = '搜索暂不可用，可继续写作';
        if (!options.length) $('sjStockOptions').replaceChildren(node('div', 'sj-no-options', '股票搜索失败，重新输入 @ 可重试。'));
      }
    }, cached ? 0 : 120);
  }
  function selectStock(stock) {
    const active = mentionAtCursor();
    if (!active || !mention || active.start !== mention.start || active.query !== mention.query) return hideMention();
    if (draft.links.length >= 20 && !draft.links.some((link) => link.code === stock.code)) { hideMention(); notice('每篇日记最多关联 20 只股票；可继续写正文，或先移除不需要的关联。', true); return; }
    const token = `@${stock.name || stock.code}(${stock.code}) `;
    body.setRangeText(token, active.start, active.end, 'end');
    hideMention(); body.focus();
    if (!draft.links.some((link) => link.code === stock.code)) {
      const link = { key: uid(), code: stock.code, name: stock.name || stock.code, status: 'pending', snapshot: null };
      draft.links.push(link); fetchSnapshot(link);
    }
    changed(); renderSnapshots();
  }
  function insertMention() {
    if (current || saving) return;
    body.focus(); const pos = body.selectionStart;
    body.setRangeText('@', pos, body.selectionEnd, 'end'); changed(); updateMention();
  }

  function setSaving(value) {
    saving = value; $('sjSave').disabled = value; $('sjNew').disabled = value; $('sjDraftLink').disabled = value;
    $('sjWriteDay').disabled = value;
    for (const id of fields) $(id).disabled = value;
    root.querySelectorAll('[data-sj-template]').forEach((button) => { button.disabled = value; });
    $('sjMentionButton').disabled = value; renderSnapshots();
    renderCalendar();
  }
  async function saveEntry(event) {
    event?.preventDefault();
    if (saving || current) return;
    if (!$('sjJournalDate').value || !$('sjJournalDate').validity.valid) { notice('请选择有效的记录日期。', true); $('sjJournalDate').focus(); return; }
    persist();
    if (!draft.body.trim() && !['thesis', 'evidence', 'counterevidence', 'plan'].some((key) => draft.decision[key]?.trim())) { notice('先写下一点观察或判断，再保存日记。', true); body.focus(); return; }
    ++detailSeq;
    hideMention(); setSaving(true); notice('');
    $('sjSaveState').textContent = '正在保存…';
    try {
      const tasks = draft.links.map((link) => pending.get(link.key)).filter(Boolean);
      if (tasks.length) { $('sjSaveState').textContent = '等待关联快照保存…'; await Promise.all(tasks); }
      if (draft.links.some((link) => !link.snapshot?.id)) throw new Error('部分股票快照尚未取得，请重试或移除该关联后保存。正文草稿已保留。');
      const payload = { id: draft.id, title: draft.title.trim(), body: draft.body.trim(), journal_date: draft.journal_date, kind: draft.kind, review_on: draft.review_on, decision: Object.fromEntries(Object.entries(draft.decision).map(([key, value]) => [key, typeof value === 'string' ? value.trim() : value])), snapshot_ids: draft.links.map((link) => link.snapshot.id) };
      const data = await post('/entries', payload);
      if (!data.entry?.id) throw new Error('保存响应不完整，草稿已保留，请重试');
      if (data.entry.body !== payload.body || (payload.title && data.entry.title !== payload.title) || Object.entries(payload.decision).some(([key, value]) => value && data.entry.decision?.[key] !== value)) {
        draft.id = uid(); persist(); loadList();
        throw new Error('上一次请求已保存。当前修改已保留为新草稿，可再次保存为新记录。');
      }
      current = data.entry;
      selectedDay = current.journal_date || todayDate(); calendarMonth = selectedDay.slice(0, 7); draft = blank(selectedDay);
      $('sjReviewBody').value = ''; $('sjReviewProcess').value = ''; $('sjReviewOutcome').value = ''; reviewId = uid();
      try { localStorage.removeItem(STORAGE); } catch (_) { /* A saved entry remains in the database. */ }
      fillForm(current, true); renderSnapshots(); renderReviews(); loadList(); loadCalendar(); notice('日记已保存。当时的判断和行情快照已固定。');
    } catch (err) {
      if (err.status === 409) {
        draft.id = uid(); persist(); loadList(); err.message = '上一次请求已保存，原始记录不可覆盖。当前修改已保留为新草稿，可再次保存为新记录。';
      }
      $('sjSaveState').textContent = '保存未完成 · 草稿保留'; notice(['AbortError', 'TimeoutError'].includes(err.name) ? '保存超时，草稿已保留。重试会使用同一个记录编号，避免重复。' : err.message, true);
    } finally {
      setSaving(false);
      if (current) fillForm(current, true);
    }
  }
  const processLabels = { sound: '过程合理', improve: '需要改进' };
  const outcomeLabels = { expected: '符合预期', unexpected: '偏离预期' };
  function persistReview() {
    if (!current) return true;
    const text = $('sjReviewBody').value;
    if (text) reviewDrafts[current.id] = { id: reviewId, body: text, process: $('sjReviewProcess').value, outcome: $('sjReviewOutcome').value };
    else delete reviewDrafts[current.id];
    try { localStorage.setItem(REVIEW_STORAGE, JSON.stringify(reviewDrafts)); return true; } catch (_) { return false; }
  }
  function renderReviews() {
    const container = $('sjReviewList'); container.replaceChildren();
    const reviews = current?.reviews || [];
    if (!reviews.length) container.append(node('p', 'sj-empty', '给判断一点时间，再回来对照事实。'));
    reviews.forEach((review) => {
      const item = node('article', 'sj-review-item'); item.append(node('small', '', `${stamp(review.created_at)} · ${processLabels[review.process] || '过程未评价'} · ${outcomeLabels[review.outcome] || '结果待观察'}`), node('p', '', review.body || '')); container.append(item);
    });
  }
  async function saveReview(event) {
    event.preventDefault();
    if (!current || $('sjReviewSave').disabled) return;
    const text = $('sjReviewBody').value.trim(); if (!text) return;
    const entryId = current.id;
    ++detailSeq;
    $('sjReviewSave').disabled = true;
    const formFields = ['sjReviewBody', 'sjReviewProcess', 'sjReviewOutcome']; formFields.forEach((id) => { $(id).disabled = true; });
    try {
      const data = await post(`/entries/${encodeURIComponent(entryId)}/reviews`, { id: reviewId, body: text, process: $('sjReviewProcess').value, outcome: $('sjReviewOutcome').value });
      if (current?.id === entryId) {
        const entry = data.entry || (await request(`/entries/${encodeURIComponent(entryId)}`)).entry;
        if (current?.id !== entryId) return;
        current = entry; renderReviews(); $('sjReviewBody').value = ''; reviewId = uid(); persistReview(); notice('复盘已追加，原始判断和快照保持原样。');
      }
    } catch (err) {
      if (err.status === 409) { reviewId = uid(); persistReview(); }
      notice(`复盘未保存，内容已保留：${err.message}`, true);
    }
    finally { $('sjReviewSave').disabled = false; formFields.forEach((id) => { $(id).disabled = false; }); }
  }
  function exportEntry() {
    if (!current) return;
    const entry = current;
    const lines = [`# ${entry.title || '股票日记'}`, '', `记录归属日期：${entry.journal_date || '未指定'}`, `实际保存时间：${stamp(entry.created_at)}`, `类型：${kindLabels[entry.kind] || entry.kind}`, `计划复盘：${entry.review_on || '未设定'}`, '', entry.body || '', '', '## 决策依据', ''];
    const labels = { thesis: '核心判断', evidence: '支持证据', counterevidence: '证伪条件', plan: '行动计划', confidence: '判断信心' };
    Object.entries(entry.decision || {}).forEach(([key, value]) => { if (value) lines.push(`### ${labels[key] || key}`, '', String(value), ''); });
    lines.push('## 记录时行情快照', '', '以下为保存时的数据，各项可能具有不同的数据时点。', '');
    (entry.snapshots || []).forEach((snapshot) => lines.push(`### ${snapshot.name} (${snapshot.code})`, '', '```json', JSON.stringify(snapshot, null, 2), '```', ''));
    lines.push('## 追加复盘', '');
    (entry.reviews || []).forEach((review) => lines.push(`### ${stamp(review.created_at)}`, '', `决策过程：${processLabels[review.process] || '未评价'}；实际结果：${outcomeLabels[review.outcome] || '待观察'}`, '', review.body, ''));
    const url = URL.createObjectURL(new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' }));
    const a = node('a'); a.href = url; a.download = `${(entry.title || '股票日记').replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_').slice(0, 80)}.md`; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  $('sjForm').addEventListener('submit', saveEntry);
  $('sjNew').addEventListener('click', writeSelectedDay);
  $('sjWriteDay').addEventListener('click', writeSelectedDay);
  $('sjDraftLink').addEventListener('click', () => { showDraft(); setView('writing'); });
  $('sjCalendarView').addEventListener('click', () => setView('calendar'));
  $('sjWritingView').addEventListener('click', () => setView('writing'));
  $('sjPrevMonth').addEventListener('click', () => changeMonth(-1));
  $('sjNextMonth').addEventListener('click', () => changeMonth(1));
  $('sjToday').addEventListener('click', () => selectDay(todayDate()));
  $('sjMonthPicker').addEventListener('change', () => {
    const month = $('sjMonthPicker').value;
    if (/^\d{4}-(0[1-9]|1[0-2])$/.test(month) && Number(month.slice(0, 4)) > 0) { calendarMonth = month; loadCalendar(); }
  });
  $('sjAllDays').addEventListener('click', showAllDays);
  $('sjClearFilters').addEventListener('click', () => {
    ++detailSeq; filterIds.forEach((id) => { $(id).value = ''; }); composingFilters.clear(); invalidateList(); loadList();
  });
  $('sjReload').addEventListener('click', loadList);
  $('sjLoadMore').addEventListener('click', () => loadList(true));
  $('sjMentionButton').addEventListener('click', insertMention);
  $('sjExport').addEventListener('click', exportEntry);
  $('sjReviewForm').addEventListener('submit', saveReview);
  ['sjReviewBody', 'sjReviewProcess', 'sjReviewOutcome'].forEach((id) => $(id).addEventListener('input', persistReview));
  for (const id of fields) $(id).addEventListener('input', changed);
  filterIds.forEach((id) => {
    $(id).addEventListener('input', queueFilterSearch);
    $(id).addEventListener('compositionstart', () => { composingFilters.add(id); ++detailSeq; invalidateList(); });
    $(id).addEventListener('compositionend', () => { composingFilters.delete(id); queueFilterSearch(); });
    $(id).addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.isComposing && !composingFilters.has(id)) { event.preventDefault(); ++detailSeq; invalidateList(); loadList(); }
    });
  });
  root.querySelectorAll('[data-sj-template]').forEach((button) => button.addEventListener('click', () => {
    if (current || saving) return;
    const template = templates[button.dataset.sjTemplate];
    body.value = body.value.trim() ? `${body.value}\n\n${template.text}` : template.text;
    $('sjKind').value = template.kind; changed(); body.focus(); body.setSelectionRange(body.value.length, body.value.length);
  }));
  body.addEventListener('input', () => { if (!composing) updateMention(); });
  body.addEventListener('click', updateMention);
  body.addEventListener('compositionstart', () => { composing = true; hideMention(); });
  body.addEventListener('compositionend', () => { composing = false; updateMention(); });
  body.addEventListener('keyup', (event) => { if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) updateMention(); });
  body.addEventListener('scroll', () => { if (mention) positionMention(); });
  body.addEventListener('keydown', (event) => {
    if (event.isComposing || composing || event.keyCode === 229 || !mention) return;
    if (event.key === 'Escape') { event.preventDefault(); hideMention(); }
    else if (['ArrowUp', 'ArrowDown'].includes(event.key) && options.length) {
      event.preventDefault();
      optionIndex = optionIndex < 0 ? (event.key === 'ArrowDown' ? 0 : options.length - 1) : (optionIndex + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
      highlightOption();
    } else if (event.key === 'Enter' && options[optionIndex]) { event.preventDefault(); selectStock(options[optionIndex]); }
  });
  document.addEventListener('pointerdown', (event) => { if (!event.target.closest('.sj-writing') && event.target !== $('sjMentionButton')) hideMention(); });
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's' && !event.isComposing) { event.preventDefault(); if (!current) saveEntry(); }
  });
  window.addEventListener('pagehide', () => { persist(); persistReview(); });
  window.addEventListener('beforeunload', (event) => {
    const stored = persist(); const reviewStored = persistReview();
    const hasDraft = draft.body || draft.title || draft.links.length || Object.values(draft.decision).some(Boolean);
    if ((!stored && hasDraft) || (!reviewStored && current && $('sjReviewBody').value)) { event.preventDefault(); event.returnValue = ''; }
  });
  document.addEventListener('visibilitychange', () => { if (document.hidden) { persist(); persistReview(); } });
  try {
    const savedReviews = JSON.parse(localStorage.getItem(REVIEW_STORAGE) || '{}');
    if (savedReviews && typeof savedReviews === 'object' && !Array.isArray(savedReviews)) reviewDrafts = savedReviews;
  } catch (_) { /* A malformed review draft cannot prevent writing a new diary. */ }
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE) || 'null');
    if (saved && typeof saved.body === 'string' && Array.isArray(saved.links)) {
      draft = { ...blank(), ...saved, decision: saved.decision || {} };
      if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.journal_date || '')) draft.journal_date = todayDate();
      draft.links = saved.links.filter((link) => link && /^\d{6}$/.test(link.code)).map((link) => ({ ...link, key: link.key || uid(), status: link.snapshot?.id ? 'ready' : 'error', error: link.snapshot?.id ? '' : '上次快照未完成，点击重新获取。' }));
      if (draft.body || draft.title || draft.links.length) notice('已恢复此设备上的未保存草稿。');
    }
  } catch (_) { notice('本地草稿无法读取；仍可正常创建并保存日记。', true); }
  fillForm(draft, false); renderSnapshots(); setView('calendar'); loadCalendar(); loadList();
  request('/stocks?q=').then((data) => searchCache.set('', data.stocks || [])).catch(() => {});
})();
