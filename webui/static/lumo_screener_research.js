/* 投资组合页与条件选股复用筛选控件，选股与回测提交整套组合。 */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const ui = window.lumoScreenerControls;
  if (!$('scrResearch') || !ui) return;
  const esc = ui.esc;
  const clone = item => JSON.parse(JSON.stringify(item));
  const key = 'lumo.screener.lastPlan';
  const labels = Object.fromEntries([...document.querySelectorAll('.scr-chip')].map(el => [el.dataset.preset, el.textContent]));
  const pct = (n, signed = false) => Number.isFinite(n) ? (Math.abs(n) < .00005 ? '0.00%' :
    (signed && n > 0 ? '+' : '') + (n*100).toFixed(2) + '%') : '—';
  const signed = n => '<span class="' + (n >= .00005 ? 'sr-pos' : n <= -.00005 ? 'sr-neg' : '') + '">' + pct(n, true) + '</span>';
  const ratio = n => Number.isFinite(n) ? n.toFixed(2) : '—';
  const set = (id, value) => { $(id).textContent = value; };
  const on = (id, fn) => $(id).addEventListener('click', fn);
  const letter = i => String.fromCharCode(65 + i);
  const maxLegs = 6;
  const money = n => Number.isFinite(n) ? n.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}) : '—';
  const marketNames = {risk_on:'强势',neutral:'震荡',risk_off:'弱势',recovery:'修复',halt:'暂停新增'};
  const healthNames = {active:'正常',watch:'观察',paused:'暂停',testing:'验证中'};
  let policyDefaults = {};
  let defaults = [], plans = [], selected = '', legs = [], active = 0, months = 3;
  let sequence = 0, task = null, report = null, reportId = '', viewId = 0, dirty = false;
  let starting = Promise.resolve();
  const all = () => defaults.concat(plans);
  const sameRules = (a,b) => {
    const ordered = value => Array.isArray(value) ? value.map(ordered) : value && typeof value === 'object'
      ? Object.fromEntries(Object.keys(value).sort().map(k=>[k,ordered(value[k])])) : value;
    return JSON.stringify(ordered(a))===JSON.stringify(ordered(b));
  };
  const conditions = () => legs[active].conditions;
  const sectorText = value => [...$('srSector').options].find(o => o.value === value)?.text || '不限板块';
  const newPlan = () => ({id:'', name:'自定义', legs:[{weight:100, name:'自定义', period:3, conditions:{market:{exclude_st:true}}}]});

  async function api(action, body = {}) {
    const response = await fetch('/api/screener/research', {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({action, ...body})});
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || '操作未完成');
    return data;
  }
  function message(s = '') {
    set('srError', s);
    $('srError').hidden = !s;
  }
  function stop() {
    sequence++;
    if (task?.mode === 'screen') ui.clear('本次筛选已取消。');
    if (task?.id) api('cancel', {id:task.id}).catch(() => {});
    task = null;
    $('srBusy').hidden = true;
  }
  function invalidate(keepStocks = false) {
    stop();
    message();
    report = null;
    reportId = '';
    viewId++;
    $('srReport').hidden = true;
    if (keepStocks) ui.render();
    else ui.clear('请点击「组合选股」查看当前条件命中的股票。');
  }
  function read() {
    const {sort, limit, refresh_features, ...cond} = ui.buildPayload();
    if ($('srSector').value) cond.sector = $('srSector').value;
    legs[active].conditions = cond;
    legs[active].period = +$('srHold').value;
    const style = $('srStyle').value;
    if (style) legs[active].style = style;
    else delete legs[active].style;
    if (legs.length > 1) legs[active].name = $('srLegName').value.trim() || '策略 ' + letter(active);
  }
  function rebalanceWeights(equal = false) {
    let remaining = 100;
    let total = legs.reduce((sum, l) => sum + l.weight, 0);
    legs.forEach((leg,i) => {
      const count = legs.length - i;
      const next = equal ? Math.round(remaining / count) : Math.round(remaining * leg.weight / total);
      total -= leg.weight;
      leg.weight = Math.max(1, Math.min(remaining - count + 1, next));
      remaining -= leg.weight;
    });
  }
  function inputsForWeights() {
    $('srWeightRow').hidden = $('srWeight').disabled = legs.length === 1;
    $('srWeight').value = legs[0].weight;
    $('srWeights').innerHTML = legs.slice(1,-1).map((leg,i) =>
      '<label>'+letter(i+1)+' 权重 <input required type="number" min="1" max="99" step="1" value="'+leg.weight+'">%</label>'
    ).join('');
  }
  function updateWeights() {
    if (legs.length < 2) return;
    const inputs = [...$('srWeightRow').querySelectorAll('input')];
    let remaining = 100;
    inputs.forEach((el,i) => {
      legs[i].weight = +el.value;
      remaining -= legs[i].weight;
    });
    legs[legs.length-1].weight = remaining;
    inputs.forEach((el,i) => { el.max = Math.max(1, remaining + legs[i].weight - 1); });
    $('srWeightBar').replaceChildren(...legs.map((leg,i) => {
      const node=document.createElement('i');
      node.style.flexGrow = Math.max(0, leg.weight);
      node.title = letter(i)+' '+leg.name+' · '+leg.weight+'%';
      return node;
    }));
    set('srRemainder', letter(legs.length-1)+' 剩余 '+remaining+'%');
    $('srRemainder').classList.toggle('sr-pos',remaining<1);
  }
  function setupPolicy() {
    const limits = [
      ['资金约束','行业或题材缺失的股票按未分类合并。相关系数设为 1 可关闭限制，单笔风险设为 0 可关闭该预算。',[
        ['daily_limit','每日新增','只',100,1],['max_positions','最多持仓','只',500,1],
        ['stock_cap','单股上限','%'],['industry_cap','行业上限','%'],['theme_cap','题材上限','%'],
        ['cash_pct','保留现金','%'],['risk_pct','单笔风险','%'],['correlation','相关系数上限','',1]
      ]],
      ['交易成本','往返费率已包含印花税。买卖各计一次最低佣金、滑点和冲击成本，印花税只在卖出时计收。',[
        ['min_fee','最低佣金','元',10000],['stamp_tax','印花税','%',10],['slippage','单边滑点','%',10],['impact','单边冲击','%',10]
      ]],
      ['提前退出','设为 0 关闭对应规则。按收盘价判断，触发后于下一交易日开盘尝试卖出，无法成交时顺延。',[
        ['stop_loss','止损','%'],['take_profit','止盈','%',1000],['trailing','移动止盈','%'],['atr_stop','ATR 止损','倍']
      ]]
    ];
    $('srPolicyFields').innerHTML = limits.map(([title,note,fields]) =>
      '<fieldset><legend>'+title+'</legend><div class="sr-inputs">'+fields.map(([key,label,unit,max=100,min=0]) =>
        '<label>'+label+' <input required type="number" data-policy="'+key+'" min="'+min+'" max="'+max+'" step="'+(min===1?'1':'any')+'">'+unit+'</label>'
      ).join('')+'</div><p>'+note+'</p></fieldset>').join('');
    $('srSort').replaceChildren(...[...$('scrSort').options].map(o=>o.cloneNode(true)));
    $('srSort').oninput=()=>{ $('scrSort').value=$('srSort').value; changed(); };
    $('scrSort').oninput=()=>{ $('srSort').value=$('scrSort').value; };
    $('srPolicy').addEventListener('input',ev=>{
      if(!ev.target.dataset.policy) return;
      policySummary(); changed();
    });
    $('srPolicyFields').addEventListener('invalid',()=>{ $('srLimits').open=true; },true);
    $('srExecution').oninput=()=>{ policySummary(); changed(); };
    on('srResetPolicy',()=>{ fillPolicy(); changed(); });
  }
  function policyData() {
    return Object.fromEntries([...$('srPolicy').querySelectorAll('[data-policy]')].map(el=>
      [el.dataset.policy,el.type==='checkbox' ? el.checked : el.type==='number' ? el.valueAsNumber : el.value]));
  }
  function policySummary() {
    const legacy = $('srExecution').value === 'legacy';
    $('srLegacyCaption').hidden=!legacy;
    $('srPolicy').hidden=legacy;
    $('srPolicy').querySelectorAll('[data-policy]').forEach(el=>{el.disabled=legacy;});
    const policy=policyData();
    set('srLimitsNote', '每日新增 '+policy.daily_limit+' 只 · 持仓上限 '+policy.max_positions+' 只 · 保留现金 '+policy.cash_pct+'%');
  }
  function fillPolicy(overrides) {
    const policy={...policyDefaults, ...overrides};
    $('srPolicy').querySelectorAll('[data-policy]').forEach(el=>{
      const val=policy[el.dataset.policy];
      if (el.type==='checkbox') el.checked=!!val;
      else el.value=val;
    });
    policySummary();
  }
  function setupRun(plan) {
    $('srExecution').value=plan.execution || 'realistic';
    $('srCapital').value=plan.capital ?? 100000;
    $('srCost').value=plan.cost ?? .2;
    $('srSort').value=$('scrSort').value=plan.sort || 'main_net_wan';
    fillPolicy(plan.policy);
  }
  function parameters() {
    return {legs:clone(legs),execution:$('srExecution').value,policy:policyData(),
      sort:$('scrSort').value, capital:+$('srCapital').value, cost:+$('srCost').value};
  }
  const fields = {
    market:{pct_min:'PctMin',pct_max:'PctMax',price_min:'PriceMin',price_max:'PriceMax',turnover_min:'TurnoverMin',
      exclude_st:'ExcludeST',exclude_limit_up:'ExcludeLimitUp'},
    flow:{main_net_min:'MainNetMin',net_rate_min:'NetRateMin',streak_days:'StreakDays'},
    radar:{activity_min:'ActivityMin',changes_min:'ChangesMin',direction:'Direction'},
    accum:{window:'AccumWindow',score_min:'AccumScoreMin',qualified_only:'AccumEnable'},
    dragon:{days:'DragonDays',net_min_wan:'DragonNetMin',quant_seat:'DragonQuantSeat'},
    opportunity:{score_min:'OppScoreMin'},quant:{buy_min:'QuantBuyMin',sell_max:'QuantSellMax'},
    tech:{above_ma20:'TechMa20',ma_bull:'TechMaBull',new_high_20:'TechNewHigh',macd_golden:'TechMacdGolden',
      kdj_golden:'TechKdjGolden',rsi_min:'TechRsiMin',rsi_max:'TechRsiMax',vol_ratio_min:'TechVolRatio'}
  };
  function apply() {
    const c = conditions(), p = c.preset || {};
    const refresh = $('scrRefresh').checked, sort = $('scrSort').value;
    ui.reset();
    $('scrRefresh').checked = refresh;
    $('scrSort').value = sort;
    $('scrExcludeST').checked = !!c.market?.exclude_st;
    for (const [group, inputs] of Object.entries(fields)) {
      for (const [field, id] of Object.entries(inputs)) {
        const value = c[group]?.[field];
        if (value == null) continue;
        const el = $('scr'+id);
        if (el.type === 'checkbox') el.checked = !!value;
        else el.value = value === true ? '1' : value;
      }
    }
    document.querySelectorAll('.scr-board').forEach(el => { el.checked = (c.market?.boards || []).includes(el.value); });
    document.querySelectorAll('.scr-chip, .scr-bull-chip').forEach(el => {
      const checked = el.dataset.preset ? (p.labels || []).includes(el.dataset.preset) : (c.bull?.strategies || []).includes(el.dataset.bull);
      el.classList.toggle('active', checked);
      el.setAttribute('aria-pressed', String(checked));
    });
    $('scrPresetMode').value = p.mode || 'any';
    document.querySelectorAll('[data-scr-param]').forEach(el => {
      const param = el.dataset.scrParam;
      el.value = p[param] ?? (param === 'high_n' ? p.low_n : '') ?? '';
    });
    $('srSector').value = c.sector || '';
    $('srStyle').value = legs[active].style || '';
    $('srHold').value = legs[active].period;
    $('srLegName').value = legs[active].name;
    $('srLegNameRow').hidden = legs.length === 1;
    inputsForWeights();
    updateWeights();
    $('srSolo').hidden = legs.length < 2;
    $('srRemoveLeg').hidden = legs.length < 3;
    $('srAddRow').hidden = legs.length >= maxLegs;
    $('srAddLeg').innerHTML = '<option value="">选择子策略…</option><option value="blank">＋ 空白策略</option>' +
      all().filter(p=>p.legs.length === 1).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('');
    ui.hint();
    renderPlan();
  }
  function renderPlan() {
    $('srUpdate').hidden = !plans.some(p=>p.id===selected) || !dirty;
    $('srHistory').hidden = !plans.some(p=>p.id===selected);
    set('srSave',selected ? '另存为' : '保存组合');
    set('scrConditionsTitle','策略条件 · '+(legs.length > 1 ? letter(active)+'　' : '')+legs[active].name);
    $('srPlans').innerHTML = all().concat(newPlan()).map(p => '<button type="button" data-plan="'+esc(p.id)+
      '" aria-pressed="'+(p.id === selected)+'">'+(p.id ? esc(p.name) : '＋ 新建组合')+'</button>').join('');
    $('srLegs').innerHTML = legs.length === 1 ? '' : legs.map((l,i) => '<button type="button" data-leg="'+i+
      '" aria-pressed="'+(active === i)+'">'+letter(i)+' '+esc(l.name)+' · '+l.weight+'%</button>').join('');
    const plan = all().find(p => p.id === selected);
    set('srState', (plan?.name || '自定义') + (plan?.version ? ' v'+plan.version : '') +
      (dirty ? ' · 已修改' : '') + ' · ' + legs.map(l=>l.period+' 日').join(' / '));
    const c = conditions(), f = c.flow || {}, p = c.preset || {};
    const text = [(p.labels || []).map(k => labels[k]).join(p.mode === 'any' ? ' 或 ' : ' ＋ ')];
    if (c.bull) text.push('牛股挖掘 '+c.bull.strategies.length+' 项');
    if (f.streak_days) text.push('主力连续净流入 ≥ '+f.streak_days+' 日');
    if (f.main_net_min != null) text.push('主力净流入 ≥ '+f.main_net_min+' 万');
    if (f.net_rate_min != null) text.push('主力净流入率 ≥ '+f.net_rate_min+'%');
    if (c.sector) text.push(sectorText(c.sector));
    if (legs[active].style === 'low_vol') text.push('近 20 日涨跌幅标准差 ≤ 1.5%');
    if (legs[active].style === 'leader') text.push('近 20 日上涨 ≥ 10% 且较最高收盘价回撤 2% 至 10%');
    const advanced = Object.keys(c).filter(k=>!['preset','flow','sector','bull'].includes(k))
      .reduce((sum,k)=>sum+Object.keys(c[k]).filter(key=>key!=='exclude_st').length,0);
    if (advanced) text.push('其他筛选条件 '+advanced+' 项');
    set('srRule', (legs.length > 1 ? '正在编辑 '+letter(active)+'  ·  ' : '') +
      (text.filter(Boolean).join('  ＋  ') || '可在下方选择形态标签及高级条件'));
  }
  function choose(plan, run = false) {
    invalidate();
    selected = plan.id;
    legs = clone(plan.legs);
    active = 0;
    dirty = false;
    setupRun(plan);
    apply();
    try { localStorage.setItem(key, selected); } catch (_) {}
    if (run) execute('screen');
  }
  function changed() {
    if (!legs.length) return;
    read();
    dirty = true;
    invalidate();
    renderPlan();
  }
  function range(value) {
    months = value;
    $('srCustom').hidden = !!months;
    $('srRanges').querySelectorAll('button').forEach(el => el.setAttribute('aria-pressed', String(+el.dataset.months === months)));
  }
  function columns() {
    return [
      {key:'legs',label:'命中组合',fmt: ids => ids.map(i=>esc(legs[i].name)).join(' / ')},
      {key:'legs',label:'组合历史胜率',fmt: ids => ids.map(i=>'<button type="button" class="sr-win" data-sr-rate="'+i+'">'+
        (report ? pct(report.branches[i].win_rate) : '计算')+'</button>').join(' / ')},
      {key:'legs',label:'持有周期',fmt: ids => ids.map(i=>legs[i].period+'日').join(' / ')}
    ];
  }
  async function execute(mode, optimize=false) {
    if (!legs.length || !ui.validate()) return;
    read();
    const screen = mode === 'screen';
    if (!screen && !months && (!$('srStart').value || !$('srEnd').value)) return message('请选择回测起止日期');
    stop();
    const serial = sequence;
    message();
    task={mode};
    if (screen) ui.clear('正在按收盘条件筛选全市场…');
    if (!screen || $('srFill').checked || $('scrRefresh').checked) {
      report = null; reportId=''; viewId++; $('srReport').hidden = true; ui.render();
    }
    $('srBusy').hidden = false;
    $('srProgress').value = 0;
    set('srMessage', screen ? '正在准备选股数据…' : '正在准备回测数据…');
    try {
      const request = {mode,...parameters(),planId:selected,months, start:$('srStart').value,end:$('srEnd').value,
        refresh:$('scrRefresh').checked, fill:$('srFill').checked};
      if (optimize) request.objective=$('srObjective').value;
      // 串行提交短请求，防止快速切换时旧任务晚于新任务到达后端。
      const submit = starting.then(()=>serial===sequence ? api('start',request) : null);
      starting = submit.catch(()=>{});
      let job = await submit;
      if (!job) return;
      if (serial !== sequence) { api('cancel',{id:job.id}).catch(()=>{}); return; }
      task = job;
      while (job.status === 'running') {
        set('srMessage', job.message+' · '+job.progress+'%');
        $('srProgress').value = job.progress;
        await new Promise(resolve => setTimeout(resolve, 450));
        if (serial !== sequence) return;
        job = await api('status',{id:job.id});
        if (serial !== sequence) return;
      }
      if (job.status !== 'done') throw new Error(job.message);
      if (screen) {
        ui.show({...job.result,researchColumns:columns()});
        set('srState', (dirty ? '已修改 · ' : '') + job.result.updated_at + ' · 命中 '+job.result.total_matched+' 只');
      } else display(job);
    } catch (e) {
      if (serial !== sequence) return;
      message(e.message);
      if (screen) ui.error(e.message);
    } finally {
      if (serial === sequence) { $('srBusy').hidden = true; task = null; }
    }
  }

  function display(job) {
    report = job.result;
    reportId = job.id;
    $('srRestore').hidden = false;
    $('srReport').hidden = false;
    const s = report.summary, x = s.counts, real=report.settings.execution==='realistic';
    $('srStats').innerHTML = [['盈利胜率',pct(s.win_rate)],['账户收益',signed(s.account_return)],['最大回撤',signed(s.max_dd)],
      ['笔均净收益',signed(s.mean)],['盈亏比',ratio(s.payoff)],['沪深 300',signed(s.benchmark_return)],
      ['超额收益',signed(s.excess_return)]].map(([k,v])=>'<div>'+k+'<b>'+v+'</b></div>').join('');
    set('srScope', (real?'整手与资金约束':'旧版比例分配')+' · '+report.start+' 至 '+report.end+' · '+report.days+' 个交易日 · '+report.universe.toLocaleString()+' 只股票 · '+
      s.n+' 笔平仓（'+s.wins+' 胜 / '+s.losses+' 负 / '+s.flat+' 平） · 期末 '+s.end_value.toLocaleString('zh-CN')+' 元'+
      (job.cached ? ' · 缓存' : '')+' · '+report.calculated_at.slice(0,16).replace('T',' '));
    const flags = report.notes.filter(n => n.includes('可用 ') || n.includes('未覆盖') ||
      n.includes('缺少有效样本') || n.includes('子策略缺数据'));
    const original=report.legacy?.summary;
    $('srCompare').hidden=!original;
    if (original) {
      const change = (key,label) => {
        const delta = Number.isFinite(s[key]) && Number.isFinite(original[key]) ? (s[key]-original[key])*100 : null;
        return [label,key==='win_rate'?pct(original[key]):signed(original[key]),key==='win_rate'?pct(s[key]):signed(s[key]),
          delta==null?'—':'<b class="'+(delta>.005?'sr-pos':delta<-.005?'sr-neg':'')+'">'+(delta>.005?'+':'')+ratio(delta)+' 个百分点</b>'];
      };
      $('srCompare').innerHTML=table(['同区间对照','旧版比例分配','整手与资金约束','新版减旧版'],[
        change('win_rate','盈利胜率'), change('account_return','账户收益'),change('max_dd','最大回撤'),
        ['已平仓',original.n+' 笔',s.n+' 笔',(s.n-original.n)+' 笔']
      ])+'<p class="sr-caption">两组使用相同选股条件，撮合、资金分配与退出规则不同。回撤差为正表示回撤缩小。'+
        (!s.sufficient?'样本不足或信号过于集中。':'')+esc(flags.join('　'))+'</p>';
    }
    for (const button of $('srTabs').querySelectorAll('button')) {
      button.hidden=({attribution:!real,positions:!real,stress:!report.analytics,rolling:!report.analytics,
        optimize:!report.optimization})[button.dataset.view] || false;
    }
    const halves = report.halves.map((h,i)=>(i ? '后段' : '前段')+' '+h.n+' 笔 · 胜率 '+pct(h.win_rate)+' · 笔均 '+pct(h.mean,true));
    const risk = [s.annualized_return != null ? '年化 '+pct(s.annualized_return,true) : '',
      s.sharpe != null ? '夏普 '+ratio(s.sharpe) : '', s.calmar != null ? '卡玛 '+ratio(s.calmar) : '',
      s.capital_utilization != null ? '资金利用率 '+pct(s.capital_utilization) : '',
      s.avg_positions != null ? '平均持仓 '+ratio(s.avg_positions)+' 只' : '',
      s.max_positions != null ? '最多 '+s.max_positions+' 只' : '',
      s.cost_drag != null ? '费用拖累 '+pct(s.cost_drag) : ''].filter(Boolean).join(' · ');
    set('srStability', [!s.sufficient && !original ? '样本不足或信号过于集中' : '', ...(original?[]:flags),
      s.pending ? '未平仓 '+s.pending+' 笔' : '', ...halves, risk].filter(Boolean).join('　'));
    set('srMethod',real ?
      '组合共享现金，按 100 股整数倍尝试成交。涨停或缺价不买，跌停或停牌顺延退出。期末未平仓按市值计入净值。'+
        (report.settings.policy.price_type==='open'?'次日开盘买入，买入日后经过 N 个交易日，再于下一开盘卖出。':'次日收盘买入，买入后第 N 个交易日收盘卖出。')+
        '止损与止盈按收盘确认，触发后尝试于次日开盘退出。':
      '旧版按本金权重合并子账户。按比例分配，不模拟整手、最低佣金与滑点。次日收盘买入，买入后的第 N 个交易日收盘退出。期末不足持有期不开仓。');
    $('srNotes').innerHTML = '<p>平仓涉及 '+s.stocks+' 只股票、'+s.signal_days+' 个信号日。</p>' +
      report.notes.map(n=>'<p>'+esc(n)+'</p>').join('') + '<p>分段日期 '+esc(report.middle)+
      ' · 次日不可买 '+(x.blocked||0)+' · 持仓重叠 '+(x.overlap||0)+' · 延期卖出 '+(x.delayed||0)+
      (real?'':' · 期末不足持有期 '+(x.tail||0))+'</p>';
    showView(report.optimization?'optimize':'chart');
    ui.render();
  }
  function table(header, body) {
    return '<div class="sr-grid"><table><thead><tr>'+header.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+
      body.map(row=>'<tr>'+row.map((v,i)=>'<td'+(header[i]==='命中依据' ? ' class="sr-evidence"' : '')+'>'+v+'</td>').join('')+'</tr>').join('')+
      '</tbody></table></div>';
  }
  const title = label=>'<h3 class="sr-section">'+esc(label)+'</h3>';
  const hint = label=>'<p class="sr-caption">'+esc(label)+'</p>';
  const legendName = i=>letter(i)+' '+esc(report.branches[i].name);
  function heat(n, rate=false) {
    if (!Number.isFinite(n)) return '—';
    const alpha = Math.min(1,Math.abs(n)*(rate ? 10 : 1)) * .18;
    const hue = n>=0 ? '217,84,78' : '27,153,109';
    return '<span class="sr-heat" style="background-color:rgba('+hue+','+alpha+')">'+(rate?pct(n,true):ratio(n))+'</span>';
  }
  function attribution() {
    const s=report.summary, rows=report.branches;
    return title('子策略贡献 · 元')+
      table(['策略','健康度','数据覆盖','设定权重','平仓','胜率','已实现盈亏','持仓盈亏','总盈亏','组合收益贡献'],
        rows.map((b,i)=>[legendName(i),esc(healthNames[b.health] || '—'),b.available_days+' / '+report.days,
          b.weight+'%',b.n,pct(b.win_rate),money(b.realized_pnl),money(b.unrealized_pnl),money(b.pnl),signed(b.contribution)]))+
      hint('贡献按策略累计盈亏除以初始本金计算。健康度参考最近 20 个已完成的入场日，少于 10 日显示验证中。'+
        (report.settings.policy.health_gate?'已启用健康调整，参考独立模拟表现。':'未启用健康调整，状态只做观察。'))+
      title('账户与基准')+table(['组合收益','同仓位指数','候选池毛收益','资金加权胜率','利润因子','已实现盈亏（元）','未实现盈亏（元）','累计成本（元）'],
        [[signed(s.account_return),signed(s.matched_return),signed(s.pool_return),pct(s.weighted_win_rate),ratio(s.profit_factor),
          money(s.realized_pnl),money(s.unrealized_pnl),money(s.fees)]])+
      title('逐日仓位与健康度')+table(['日期','市场','总仓位','股票数','现金（元）',...rows.map((_,i)=>legendName(i))],
        report.curve.slice().reverse().map(p=>[esc(p.day),esc(marketNames[p.regime] || '—'),pct(p.exposure),p.positions,
          money(p.cash),...rows.map((_,i)=>p.available[i] ? esc(healthNames[p.health[i]]) : '缺数据')]));
  }
  function positions() {
    const holdings=report.holdings, pending=report.rebalance, s=report.summary;
    const reasons={risk_gate:'市场风控',health_gate:'策略暂停',leg_budget:'策略额度',cash:'可用资金',
      daily_limit:'每日限额',position_limit:'持仓上限',stock_cap:'单股上限',industry:'行业上限',
      theme:'题材上限',overlap:'已有持仓或在途',risk_budget:'风险预算',invalid_quote:'行情缺失',
      correlation:'相关性过高',below_lot:'不足一手',limit_up:'涨停',suspended:'停牌或缺价',
      exit_blocked:'无法卖出',delayed:'顺延平仓'};
    const skips=Object.entries(reasons).filter(([key])=>s.counts[key]).map(([key,label])=>label+' '+s.counts[key]+' 次');
    function groups(field) {
      const sums = new Map();
      for (const h of holdings) {
        const key=h[field] || '未分类';
        sums.set(key,(sums.get(key) || 0)+h.weight);
      }
      return [...sums.entries()].sort((a,b)=>b[1]-a[1]).map(([name,weight])=>
        '<div class="sr-allocation"><span>'+esc(name)+'</span><meter min="0" max="1" value="'+weight+'"></meter><b>'+pct(weight)+'</b></div>'
      ).join('');
    }
    return title('期末持仓 · '+report.end)+
      hint('持仓 '+holdings.length+' 只 · 现金 '+money(s.cash)+' 元 · 待买预算 '+money(s.frozen)+' 元 · 市场状态 '+(marketNames[report.regime] || '—'))+
      (holdings.length ? table(['股票','策略','数量','买入日','已持有','入场价','最近收盘','市值（元）','仓位','盈亏（元）','行业','题材'],
        holdings.map(h=>[esc(h.name)+' '+esc(h.code),legendName(h.leg),h.qty+' 股',esc(h.buy),h.days+' 日',ratio(h.entry),
          ratio(h.price),money(h.value),pct(h.weight),money(h.pnl),esc(h.industry || '未分类'),esc(h.theme || '未分类')]))+
        '<div class="sr-groups"><div>'+title('行业占净值')+groups('industry')+'</div><div>'+title('题材占净值')+groups('theme')+'</div></div>' :
        hint('期末无持仓。'))+
      title('策略仓位与预算')+table(['策略','当前仓位','目标仓位','目标与当前差额（元）'],
        report.branches.map((b,i)=>[legendName(i),pct(b.current_weight),pct(b.target_weight),money(b.delta_amount)]))+
      hint('目标预算与当前市值之差仅供观察。实际买入受信号、整手、可用资金等限制。')+
      title('下一交易日模拟调仓')+
      (pending.length ? table(['股票','策略','方向','撮合','调整金额（元）','命中依据'], pending.map(o=>[
        esc(o.name)+' '+esc(o.code),legendName(o.leg),o.action==='buy'?'买入':'卖出',
        o.price_type==='open'?'开盘':'收盘',money(o.amount),esc(o.reason)])) : hint('没有待执行的调仓。'))+
      hint('买入显示预算，卖出显示期末市值。这里只展示历史区间结束时的计划，不会创建委托。')+
      (skips.length ? title('区间内未入选与交易限制')+hint(skips.join('　')) : '');
  }
  function rolling(host,windowSize=20) {
    const {rolling:rows,correlation}=report.analytics;
    const periods=[20,60,120], series=rows.filter(r=>r.window===windowSize);
    const cells = row=>[row ? signed(row.account_return) : '—',row ? signed(row.max_dd) : '—',
      pct(row?.volatility),ratio(row?.sharpe)];
    const heading=['收益率','最大回撤','年化波动率','夏普'];
    const labels=report.branches.map((_,i)=>legendName(i));
    host.innerHTML=title('截至 '+report.end+' 的滚动表现')+
      table(['窗口',...heading],periods.map(n=>[n+' 日',...cells(rows.filter(p=>p.window===n).at(-1))]))+
      title('子策略日收益贡献相关性')+
      (labels.length>1 ? table(['策略',...labels], correlation.map((row,i)=>[labels[i],...row.map(v=>heat(v))]))+
        hint(report.analytics.notes[0]) : hint('同一组合添加至少两个策略后可比较相关性。'))+
      '<div class="sr-row">'+title('历史滚动窗口')+'<div class="sr-switch">'+periods.map(n=>
        '<button type="button" data-window="'+n+'" aria-pressed="'+(n===windowSize)+'">'+n+' 日</button>').join('')+'</div></div>'+
      (series.length ? table(['截止日',...heading],series.reverse().map(row=>[esc(row.day),...cells(row)])) :
        hint('不足 '+windowSize+' 个交易日，暂无滚动区间。'));
    host.querySelectorAll('[data-window]').forEach(btn=>{ btn.onclick=()=>rolling(host,+btn.dataset.window); });
  }
  function stress() {
    const {scenarios, notes}=report.analytics;
    return Object.entries({weight:'分配方式敏感性',capital:'本金敏感性',stress:'交易成本与持仓冲击'}).map(([kind,label])=>{
      const items=scenarios.filter(row=>row.kind===kind);
      if (!items.length) return '';
      return title(label)+table(['情景','平仓','盈利胜率','账户收益','最大回撤','资金利用率'],
        items.map(({label,summary:s})=>[esc(label),s.day?'—':s.n,pct(s.win_rate),heat(s.account_return,true),signed(s.max_dd),
          s.day?'发生日仓位 '+pct(s.capital_utilization):pct(s.capital_utilization)]));
    }).join('')+notes.slice(1).map(hint).join('');
  }
  function sensitivity(rows) {
    if (!rows?.length) return '';
    const limits=[1,3,5];
    return title('训练期账户收益 · 参数敏感性')+
      table(['统一持有期',...limits.map(k=>'每日最多 '+k+' 只')],[2,3,5,10].map(h=>{
        const cells=limits.map(k=>{
          const s=rows.find(cell=>cell.period===h && cell.daily_limit===k)?.summary;
          if (!s) return '—';
          const desc='胜率 '+pct(s.win_rate)+' · 最大回撤 '+pct(s.max_dd)+' · 平仓 '+s.n+' 笔';
          return '<span class="sr-matrix-cell" tabindex="0" title="'+esc(desc)+'" data-info="'+esc(desc)+'">'+
            heat(s.account_return,true)+'</span>';
        });
        return [h+' 日',...cells];
      }))+
      '<output class="sr-caption" id="srSensitivityInfo">悬停或选中单元格查看胜率和回撤。</output>'+
      hint('颜色越深表示收益绝对值越大，红色为正，绿色为负。此表仅用于检查训练期参数稳定性，不参与候选选择。');
  }
  function optimization(host) {
    const opt=report.optimization, selectedTrial=opt.selected;
    const objective=[...$('srObjective').options].find(o=>o.value===opt.objective)?.text;
    const rows=[];
    for (const [key,label] of Object.entries({train:'训练',validation:'验证',test:'独立留出'})) {
      const period=opt[key];
      if (!period) continue;
      for (const [name,s] of [['当前方案',period.baseline],['冻结候选',period.candidate]]) {
        if (!s) continue;
        rows.push([label,esc(period.start)+' 至 '+esc(period.end),name,s.n,pct(s.win_rate),
          signed(s.account_return),signed(s.max_dd)]);
      }
    }
    host.innerHTML='<div class="sr-row">'+title((objective || '组合优化')+' · '+(opt.passed?'通过验证':'未通过验证'))+
      (selectedTrial?'<button type="button" id="srTrial" class="button compact secondary">载入候选到草稿</button>':'')+'</div>'+
      hint((selectedTrial?'候选「'+selectedTrial.label+'」 · ':'')+opt.reason)+
      (rows.length ? table(['阶段','区间','方案','平仓','盈利胜率','账户收益','最大回撤'],rows):'')+
      sensitivity(opt.sensitivity)+opt.notes.map(hint).join('')+
      (opt.candidates.length ? title('训练期参数对照 · '+opt.candidates.length+' 组')+
        table(['方案','调整内容','样本门槛','目标分','平仓','胜率','账户收益','最大回撤'], opt.candidates.map(t=>[
          t.label===selectedTrial?.label?'<b>'+esc(t.label)+' · 候选</b>':esc(t.label),esc(t.changes),t.eligible?'达到':'不足',
          Number.isFinite(t.score)?t.score.toFixed(4):'—',t.summary.n,pct(t.summary.win_rate),
          heat(t.summary.account_return,true),signed(t.summary.max_dd)])):'');
    host.querySelectorAll('.sr-matrix-cell').forEach(el=>{
      el.onpointerenter=el.onfocus=()=>set('srSensitivityInfo',el.dataset.info);
    });
    if (selectedTrial) on('srTrial',()=>{
      choose({...report.settings,id:'',legs:selectedTrial.legs,policy:selectedTrial.policy});
      dirty=true; renderPlan();
      set('srState',(opt.passed?'候选':'未通过验证的候选')+'已载入草稿 · 未保存');
      $('scrResearch').scrollIntoView({block:'start'});
    });
  }
  function chart(host, contributions=false) {
    const points=report.curve, width=960, left=64, right=944, bottom=192;
    const lines=[['组合','nav','var(--blue)']];
    const old=report.legacy?.curve;
    const canCompare=report.branches.length>1 && Array.isArray(points[0]?.contributions);
    if (contributions) {
      const colors=['var(--teal)','var(--amber)','#B34D74','#6F8635','#8562B7','#906348'];
      report.branches.forEach((b,i)=>lines.push([letter(i)+' '+b.name,i,colors[i]]));
    } else {
      if (old) lines.push(['旧版','legacy','var(--muted)']);
      lines.push(['沪深300','benchmark','var(--teal)'],['回撤','dd','var(--amber)']);
      if (points.some(p=>p.matched!=null)) lines.push(['同仓位指数','matched','#8E6D38']);
      if (points.some(p=>p.pool!=null)) lines.push(['候选池','pool','#B34D74']);
    }
    const value=(field,i)=>{
      if (typeof field==='number') return points[i].contributions[field];
      const n=field==='legacy'?old[i]?.nav:points[i][field];
      return Number.isFinite(n) ? n-(field==='dd'?0:1) : null;
    };
    const vals = points.flatMap((p,i)=>lines.map(([,key])=>value(key,i) ?? 0));
    const low = Math.min(-.005,...vals), high = Math.max(.005,...vals);
    const x = i=>left+(right-left)*i/Math.max(1,points.length-1);
    const y = v=>bottom-(v-low)*(bottom-12)/(high-low);
    let svg='';
    for(let i=0;i<=4;i++) {
      const v=low+(high-low)*i/4;
      svg+='<path stroke="var(--line)" d="M'+left+' '+y(v)+'H'+right+'"/><text x="55" y="'+(y(v)+4)+'" text-anchor="end">'+(v*100).toFixed(1)+'%</text>';
    }
    const ticks=Math.min(6,points.length);
    for(let j=0;j<ticks;j++) {
      const i=Math.round((points.length-1)*j/Math.max(1,ticks-1));
      svg+='<text x="'+x(i)+'" y="212" text-anchor="'+(j===ticks-1?'end':'middle')+'">'+esc(points[i].day.slice(5))+'</text>';
    }
    for(const [,field,color] of lines) {
      let path='', pen=false;
      points.forEach((p,i)=>{
        const v=value(field,i);
        if (v==null) { pen=false; return; }
        path+=(pen?'L':'M')+x(i)+' '+y(v);
        pen=true;
      });
      svg+='<path data-line="'+field+'" d="'+path+'" stroke="'+color+'" stroke-width="'+(field==='nav'?2.8:1.7)+'" '+
        (field==='legacy'?'stroke-dasharray="5 4" ':'')+'stroke-linejoin="round" fill="none"/>';
    }
    const switcher=canCompare?'<div class="sr-switch sr-chart-mode"><button type="button" data-chart="market" aria-pressed="'+(!contributions)+
      '">组合与基准</button><button type="button" data-chart="legs" aria-pressed="'+contributions+'">子策略累计贡献</button></div>':'';
    host.innerHTML=switcher+'<div class="sr-legend">'+lines.map(([title,field,color])=>
      '<button type="button" aria-pressed="true" data-curve="'+field+'"><i style="background:'+color+'"></i>'+esc(title)+'</button>').join('')+
      '<output></output></div><svg tabindex="0" role="img" aria-label="账户收益走势，用左右方向键逐日查看" viewBox="0 0 960 220" fill="currentColor" font-size="12">'+svg+
      '<line y1="12" y2="192" stroke="currentColor" stroke-dasharray="3 3"/></svg>'+
      (contributions?hint('各策略累计盈亏按初始总本金折算，贡献之和为组合收益。点击图例可切换曲线。'):
        old?hint('同仓位指数按前一日仓位持有沪深 300，现金零利息。候选池为信号去重后等权，次日收盘起算一日毛收益。点图例可切换曲线。'):'');
    host.querySelectorAll('[data-chart]').forEach(el=>{el.onclick=()=>chart(host,el.dataset.chart==='legs');});
    const plot=host.querySelector('svg');
    let cursor=points.length-1;
    function point(i) {
      cursor=i;
      host.querySelector('output').textContent = points[i].day+'　'+lines.filter(([,k])=>
        host.querySelector('[data-curve="'+k+'"]').getAttribute('aria-pressed')==='true'
      ).map(([label,k])=>label+' '+pct(value(k,i),true)).join('　');
      plot.querySelector('line').setAttribute('transform','translate('+x(i)+' 0)');
    }
    host.querySelectorAll('[data-curve]').forEach(btn=>{btn.onclick=()=>{
      const visible=btn.getAttribute('aria-pressed')==='true';
      btn.setAttribute('aria-pressed',String(!visible));
      plot.querySelector('[data-line="'+btn.dataset.curve+'"]').style.display=visible?'none':'';
      point(cursor);
    };});
    plot.onkeydown=ev=>{
      if (!['ArrowLeft','ArrowRight'].includes(ev.key)) return;
      ev.preventDefault();
      point(Math.min(points.length-1,Math.max(0,cursor+(ev.key==='ArrowLeft'?-1:1))));
    };
    plot.onpointermove = ev=>{
      const rect=plot.getBoundingClientRect();
      const i=Math.round(((ev.clientX-rect.left)*width/rect.width-left)/(right-left)*(points.length-1));
      point(Math.min(points.length-1,Math.max(0,i)));
    };
    point(points.length-1);
  }

  async function showView(view, offset = 0, leg = '') {
    const target = $('srContent'), token = ++viewId;
    const filter = $('srTradeLeg');
    filter.hidden = view !== 'trades' || legs.length < 2;
    $('srTabs').querySelectorAll('button').forEach(el => el.setAttribute('aria-pressed',String(el.dataset.view===view)));
    if (view === 'chart') return chart(target);
    if (view === 'attribution') { target.innerHTML=attribution(); return; }
    if (view === 'positions') { target.innerHTML=positions(); return; }
    if (view === 'rolling') return rolling(target);
    if (view === 'stress') { target.innerHTML=stress(); return; }
    if (view === 'optimize') return optimization(target);
    if (view === 'trades') {
      filter.innerHTML = '<option value="">全部策略</option>' + legs.map((l,i)=>
        '<option value="'+i+'">'+letter(i)+' '+esc(l.name)+'</option>').join('');
      filter.value = leg;
      target.textContent = '正在读取成交记录…';
      try {
        const r = await api('trades',{id:reportId, offset, leg:leg === '' ? null : Number(leg)});
        if (token !== viewId) return;
        if (!r.total) { target.textContent='区间内无已平仓交易。'; return; }
        const detail=report.settings.execution==='realistic';
        target.innerHTML = table(['股票','策略','信号日','买入日','买入价','卖出日','卖出价','净收益',
          ...(detail?['数量','盈亏（元）','成本（元）','退出原因','最大浮盈','最大浮亏']:[]),'延卖天数','命中依据'],
          r.trades.map(t=>[esc(t.name)+' '+esc(t.code),esc(legs[t.leg].name),esc(t.signal),esc(t.buy),ratio(t.entry),
            esc(t.sell),ratio(t.exit),signed(t.net),...(detail?[t.qty,money(t.pnl),money(t.fees),esc(t.exit_reason),signed(t.mfe),signed(t.mae)]:[]),
            t.delayed,esc(t.evidence)]))+
          '<div class="sr-pages"><button class="button secondary compact" id="srPrev" '+(offset?'':'disabled')+'>上一页</button>'+
          (offset+1)+' – '+(offset+r.trades.length)+' / '+r.total+
          '<button class="button secondary compact" id="srNext" '+(offset+50>=r.total?'disabled':'')+'>下一页</button></div>';
        on('srPrev',()=>showView(view,offset-50,leg));
        on('srNext',()=>showView(view,offset+50,leg));
      } catch (e) { if (token === viewId) target.textContent=e.message; }
      return;
    }
    const periods = view === 'periods';
    const rows = periods ? report.branches.concat(report.periods) : report.monthly;
    target.innerHTML=table([periods?'子策略 / 统一持有期':'月份','平仓','胜 / 负 / 平','胜率','笔均净收益','盈亏比',...(periods?[]:['基准收益']),'账户收益',...(periods?['最大回撤']:[])],
      rows.map(r=>[periods ? (r.name?esc(r.name)+' · '+r.weight+'%':'全部策略')+' · '+r.period+' 日':esc(r.month),
        r.n,[r.wins,r.losses,r.flat].join(' / '),pct(r.win_rate),signed(r.mean),ratio(r.payoff),...(periods?[]:[signed(r.benchmark_return)]),signed(r.account_return),
        ...(periods?[signed(r.max_dd)]:[])]));
  }

  function dialog(manage, update = false) {
    if (!legs.length || (!manage && !ui.validate())) return;
    if (!manage) read();
    const box=$('srDialog');
    set('srDialogTitle',manage?'管理组合':update?'更新当前组合':'另存当前组合');
    set('srFeedback','');
    $('srManager').innerHTML = manage ? '<label>已存组合 <select id="srPick">'+all().map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+
      (defaults.includes(p)?' · 内置':'')+'</option>').join('')+'</select></label>' : '';
    let source, deleting=false;
    function refresh() {
      source=manage ? all().find(p=>p.id===$('srPick').value) : {...(update ? plans.find(p=>p.id===selected) : {}),...parameters()};
      const builtin=defaults.includes(source);
      $('srName').value=source.name || '';
      $('srReason').value='';
      $('srConfirm').hidden=builtin;
      set('srConfirm',manage?'重命名':update?'确认更新':'保存');
      $('srCopy').hidden=!manage;
      $('srDelete').hidden=!manage || builtin;
      set('srDelete','删除');
      deleting=false;
      set('srFeedback',builtin?'内置组合可改名保存副本。':update?'将保存当前条件、仓位、费用与持有期，旧设置可从版本记录调出。':'');
    }
    if (manage) {
      $('srPick').value=selected || defaults[0].id;
      $('srPick').onchange=refresh;
    }
    refresh();
    async function save(copy) {
      const name=$('srName').value.trim();
      try {
        const list=clone(source.legs);
        if (list.length===1) list[0].name=name;
        const {execution,policy,sort,capital,cost} = source;
        const r=await api('save',{id:copy ? '' : source.id, name, legs:list,reason:$('srReason').value.trim(),
          execution:execution || 'realistic',policy,sort,capital,cost});
        plans=plans.filter(p=>p.id!==r.plan.id).concat(r.plan);
        box.close();
        choose(r.plan);
      } catch(e) { set('srFeedback',e.message); }
    }
    $('srConfirm').onclick=()=>save(false);
    $('srCopy').onclick=()=>save(true);
    $('srDelete').onclick=async()=>{
      if (!deleting) { deleting=true; set('srDelete','确认删除'); return; }
      try {
        plans=(await api('delete',{id:source.id})).plans;
        box.close();
        if(selected===source.id) choose(defaults[0]); else renderPlan();
      } catch(e) { set('srFeedback',e.message); }
    };
    box.showModal();
  }
  async function versions() {
    const id=selected, box=$('srVersionDialog');
    const area=$('srVersions');
    set('srVersionTitle', (plans.find(p=>p.id===id)?.name || '')+' · 版本记录');
    area.textContent='正在读取版本…';
    box.showModal();
    try {
      const data=await api('versions',{id});
      if (selected!==id || !box.open) return;
      const list=data.versions;
      if (!list.length) { area.textContent='尚无版本记录。下次更新组合时将保存设置。'; return; }
      area.innerHTML='<p class="sr-caption">载入旧版本会替换当前编辑内容，需手动保存后才会更新组合。</p>'+
        table(['版本','保存时间','设置','修改说明','最近回测','胜率','账户收益','最大回撤','操作'],list.map(({version,at,reason,plan,metrics},i)=>[
          'v'+esc(version),at?esc(at.slice(0,16).replace('T',' ')):'—',
          plan.legs.map(l=>esc(l.name)+' '+esc(l.weight)+'% · '+esc(l.period)+' 日').join('<br>'),
          esc(reason || '—'),metrics?esc(metrics.start)+' 至 '+esc(metrics.end)+'<br>'+metrics.n+' 笔':'暂无',
          pct(metrics?.win_rate),signed(metrics?.account_return),signed(metrics?.max_dd),
          '<button type="button" data-version="'+i+'" class="button secondary compact">载入编辑器</button>']));
      area.onclick=ev=>{
        const button=ev.target.closest('[data-version]');
        if (!button) return;
        const version=list[+button.dataset.version];
        box.close();
        choose({...version.plan,id});
        dirty=true;
        renderPlan();
        set('srState','已载入 v'+version.version+' · 未保存');
      };
    } catch(e) { area.textContent=e.message; }
  }

  function bind() {
    // 窄窗口侧栏改为横向滚动，导航后保留当前入口，避免移动正文。
    const menu = document.querySelector('.sidebar .nav');
    const current = menu?.querySelector('a.active');
    function revealMenu() {
      if (!current || menu.scrollWidth <= menu.clientWidth) return;
      const link = current.getBoundingClientRect(), nav = menu.getBoundingClientRect();
      if (link.left < nav.left || link.right > nav.right) {
        menu.scrollLeft += link.left - nav.left + (link.width - nav.width) / 2;
      }
    }
    revealMenu();
    window.addEventListener('resize',revealMenu);
    window.lumoResearchRun=()=>execute('screen');
    const calc=$('srCalculate').cloneNode(true);
    calc.id='srRunBelow';
    $('scrRunBtn').after(calc);
    on('srRunBelow',()=>{ $('scrResearch').scrollIntoView({block:'start'}); execute('backtest'); });
    on('srPlans',ev=>{
      const el=ev.target.closest('[data-plan]');
      if (!el) return;
      const plan=all().find(p=>p.id===el.dataset.plan);
      choose(plan || newPlan(),!!plan);
    });
    on('srLegs',ev=>{
      const el=ev.target.closest('[data-leg]');
      if (!el || !ui.validate()) return;
      read(); active=+el.dataset.leg; apply(); ui.render();
    });
    $('srAddLeg').addEventListener('change',ev=>{
      const id=ev.target.value;
      ev.target.value='';
      if (!id || legs.length >= maxLegs || !ui.validate()) return;
      read();
      const source = all().find(p=>p.id===id);
      const next = source ? clone(source.legs[0]) : newPlan().legs[0];
      if (legs[0].name==='自定义') legs[0].name='策略 A';
      if (!source || legs.some(l=>l.name===next.name)) next.name='策略 '+letter(legs.length);
      next.weight = 100/legs.length;
      legs.push(next);
      rebalanceWeights();
      active=legs.length-1; dirty=true;
      invalidate(); apply();
    });
    $('srWeightRow').addEventListener('input',()=>{ updateWeights(); changed(); });
    on('srEqual',()=>{
      read(); rebalanceWeights(true); inputsForWeights(); updateWeights(); changed();
    });
    on('srRemoveLeg',()=>{
      if (legs.length < 3 || !ui.validate()) return;
      legs.splice(active,1);
      active=Math.min(legs.length-1,active);
      rebalanceWeights();
      dirty=true;
      invalidate(); apply();
    });
    on('srSolo',()=>{
      if (!ui.validate()) return;
      read(); legs=[{...legs[active],weight:100}];
      active=0; dirty=true;
      invalidate(); apply();
    });
    on('srEditConditions',()=>$('scrConditionsTitle').closest('.panel').scrollIntoView({block:'start'}));
    on('srRanges',ev=>{
      if (!ev.target.dataset.months) return;
      range(+ev.target.dataset.months); invalidate(true);
    });
    on('srSelect',()=>execute('screen'));
    on('srCalculate',()=>execute('backtest'));
    on('srOptimize',()=>execute('backtest',true));
    on('srHistory',versions);
    on('srVersionClose',()=>$('srVersionDialog').close());
    on('srCancel',()=>{
      stop(); set('srState','已取消');
    });
    on('srTabs',ev=>{ if(ev.target.dataset.view) showView(ev.target.dataset.view); });
    $('srTradeLeg').addEventListener('change',ev=>showView('trades',0,ev.target.value));
    on('scrResultTable',ev=>{
      const rate=ev.target.closest('[data-sr-rate]');
      if(rate) {
        $('scrResearch').scrollIntoView({block:'start'});
        if(report) showView('trades',0,rate.dataset.srRate); else execute('backtest');
      }
    });
    on('srSave',()=>dialog(false));
    on('srUpdate',()=>dialog(false,true));
    on('srManage',()=>dialog(true));
    on('srClose',()=>$('srDialog').close());
    on('scrResetBtn',()=>choose(newPlan()));
    on('scrPresetClear',changed);
    on('scrPresetChips',ev=>{if (ev.target.closest('.scr-chip')) changed();});
    // 牛股快捷选择在原脚本中会立即选股，先清除旧报告再读取已切换的控件。
    $('scrBullChips').addEventListener('click',()=>{invalidate(); dirty=true;},true);
    on('scrBullChips',()=>{read(); renderPlan();});
    document.querySelectorAll('#scrAdv input, #scrAdv select, [data-scr-param], #scrPresetMode, #srSector, #srStyle, #srHold, #srLegName, #scrSort')
      .forEach(el=>el.addEventListener('input',changed));
    for (const id of ['srStart','srEnd','srFill','scrRefresh']) $(id).addEventListener('input',()=>invalidate(true));
    for (const id of ['srCapital','srCost']) $(id).addEventListener('input',()=>{
      dirty=true; invalidate(true); renderPlan();
    });
    on('srRestore',async()=>{
      stop();
      const serial=sequence;
      try {
        await starting;
        if (sequence!==serial) return;
        const job=await api('restore');
        if (sequence!==serial) return;
        const s=job.result.settings;
        const original=all().find(p=>p.id===s.planId);
        choose({...s,id:original?.id || '',execution:s.execution || 'legacy'});
        dirty=!!original && (!sameRules(original.legs,s.legs) || !sameRules({...policyDefaults,...original.policy},parameters().policy) ||
          (original.execution || 'realistic')!==parameters().execution || (original.capital ?? 100000)!==s.capital ||
          (original.cost ?? .2)!==s.cost || (original.sort || 'main_net_wan')!==s.sort);
        renderPlan();
        range(0); $('srStart').value=s.start; $('srEnd').value=s.end;
        if (s.objective) $('srObjective').value=s.objective;
        set('srState','上次保存的回测 · 按原条件恢复');
        display(job);
      } catch(e) { if(sequence===serial) message(e.message); }
    });
  }
  async function init() {
    try {
      const data=await api('init');
      defaults=data.builtins.concat(data.templates || []); plans=data.plans;
      policyDefaults=data.policy_defaults;
      setupPolicy();
      $('srRestore').hidden=!data.last;
      $('srEnd').value=$('srStart').max=$('srEnd').max=data.today;
      const first=new Date(data.today+'T00:00:00Z');
      first.setUTCDate(first.getUTCDate()-90);
      $('srStart').value=first.toISOString().slice(0,10);
      let saved;
      try { saved=localStorage.getItem(key); } catch (_) {}
      bind();
      if (new URLSearchParams(location.search).get('from')==='screener') {
        const draft=newPlan();
        const raw=sessionStorage.getItem('lumo.portfolio.fromScreener');
        sessionStorage.removeItem('lumo.portfolio.fromScreener');
        history.replaceState(null,'',location.pathname);
        if (raw) {
          draft.legs[0].conditions=JSON.parse(raw);
          choose(draft);
          dirty=true;
          renderPlan();
          set('srState','已带入选股条件 · 尚未保存');
          return;
        }
      }
      choose(all().find(p=>p.id===saved) || (saved===''?newPlan():defaults[0]));
    } catch(e) { message(e.message); set('srState','组合初始化失败'); }
  }
  init();
})();
