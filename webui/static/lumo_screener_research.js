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
    if (legs.length === 2) {
      legs[active].name = $('srLegName').value.trim() || (active ? '策略 B' : '策略 A');
      legs[0].weight = +$('srWeight').value;
      legs[1].weight = 100 - legs[0].weight;
    }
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
    const refresh = $('scrRefresh').checked;
    ui.reset();
    $('scrRefresh').checked = refresh;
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
    $('srHold').value = legs[active].period;
    $('srLegName').value = legs[active].name;
    $('srLegNameRow').hidden = legs.length === 1;
    $('srWeight').value = legs[0].weight;
    $('srWeight').disabled = $('srWeightRow').hidden = legs.length !== 2;
    $('srSolo').hidden = legs.length !== 2;
    $('srAddRow').hidden = legs.length !== 1;
    $('srAddLeg').innerHTML = '<option value="">选择第二个策略…</option><option value="blank">＋ 空白策略</option>' +
      all().filter(p=>p.legs.length === 1).map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('');
    ui.hint();
    renderPlan();
  }
  function renderPlan() {
    $('srUpdate').hidden = !plans.some(p=>p.id===selected) || !dirty;
    set('srSave',selected ? '另存为' : '保存组合');
    set('scrConditionsTitle','策略条件 · '+(legs.length === 2 ? (active ? 'B　' : 'A　') : '')+legs[active].name);
    $('srPlans').innerHTML = all().concat(newPlan()).map(p => '<button type="button" data-plan="'+esc(p.id)+
      '" aria-pressed="'+(p.id === selected)+'">'+(p.id ? esc(p.name) : '＋ 新建组合')+'</button>').join('');
    $('srLegs').innerHTML = legs.length === 1 ? '' : legs.map((l,i) => '<button type="button" data-leg="'+i+
      '" aria-pressed="'+(active === i)+'">'+(i ? 'B ' : 'A ')+esc(l.name)+' · '+l.weight+'%</button>').join('');
    const plan = all().find(p => p.id === selected);
    set('srState', (plan?.name || '自定义') + (dirty ? ' · 已修改' : '') + ' · ' + legs.map(l=>l.period+' 日').join(' / '));
    const c = conditions(), f = c.flow || {}, p = c.preset || {};
    const text = [(p.labels || []).map(k => labels[k]).join(p.mode === 'any' ? ' 或 ' : ' ＋ ')];
    if (c.bull) text.push('牛股挖掘 '+c.bull.strategies.length+' 项');
    if (f.streak_days) text.push('主力连续净流入 ≥ '+f.streak_days+' 日');
    if (f.main_net_min != null) text.push('主力净流入 ≥ '+f.main_net_min+' 万');
    if (f.net_rate_min != null) text.push('主力净流入率 ≥ '+f.net_rate_min+'%');
    if (c.sector) text.push(sectorText(c.sector));
    const advanced = Object.keys(c).filter(k=>!['preset','flow','sector','bull'].includes(k))
      .reduce((sum,k)=>sum+Object.keys(c[k]).filter(key=>key!=='exclude_st').length,0);
    if (advanced) text.push('其他筛选条件 '+advanced+' 项');
    set('srRule', (legs.length > 1 ? '正在编辑 '+(active ? 'B' : 'A')+'  ·  ' : '') +
      (text.filter(Boolean).join('  ＋  ') || '可在下方选择形态标签及高级条件'));
  }
  function choose(plan, run = false) {
    invalidate();
    selected = plan.id;
    legs = clone(plan.legs);
    active = 0;
    dirty = false;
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
  async function execute(mode) {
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
      const request = {mode,legs:clone(legs),planId:selected,months, start:$('srStart').value,end:$('srEnd').value,
        sort:$('scrSort').value, capital:+$('srCapital').value, cost:+$('srCost').value,
        refresh:$('scrRefresh').checked, fill:$('srFill').checked};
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
    const s = report.summary, x = s.counts;
    $('srStats').innerHTML = [['胜率',pct(s.win_rate)],['笔均净收益',signed(s.mean)],['盈亏比',ratio(s.payoff)],
      ['账户收益',signed(s.account_return)],['最大回撤',signed(s.max_dd)],
      ['基准收益',signed(s.benchmark_return)],['超额收益',signed(s.excess_return)]].map(([k,v])=>'<div>'+k+'<b>'+v+'</b></div>').join('');
    set('srScope', report.start+' 至 '+report.end+' · '+report.days+' 个交易日 · '+report.universe.toLocaleString()+' 只股票 · '+
      s.n+' 笔平仓（'+s.wins+' 胜 / '+s.losses+' 负 / '+s.flat+' 平） · 期末 '+s.end_value.toLocaleString('zh-CN')+' 元'+
      (job.cached ? ' · 缓存' : '')+' · '+report.calculated_at.slice(0,16).replace('T',' '));
    const flags = report.notes.filter(n => n.includes('可用 ') || n.includes('未覆盖') || n.includes('缺少有效样本'));
    const halves = report.halves.map((h,i)=>(i ? '后段' : '前段')+' '+h.n+' 笔 · 胜率 '+pct(h.win_rate)+' · 笔均 '+pct(h.mean,true));
    const risk = [s.annualized_return != null ? '年化 '+pct(s.annualized_return,true) : '',
      s.sharpe != null ? '夏普 '+ratio(s.sharpe) : '', s.calmar != null ? '卡玛 '+ratio(s.calmar) : '',
      s.capital_utilization != null ? '资金利用率 '+pct(s.capital_utilization) : '',
      s.avg_positions != null ? '平均持仓 '+ratio(s.avg_positions)+' 只' : '',
      s.max_positions != null ? '最多 '+s.max_positions+' 只' : '',
      s.cost_drag != null ? '费用拖累 '+pct(s.cost_drag) : ''].filter(Boolean).join(' · ');
    set('srStability', [!s.sufficient ? '样本不足或信号过于集中' : '', ...flags,
      s.pending ? '未平仓 '+s.pending+' 笔' : '', ...halves, risk].filter(Boolean).join('　'));
    $('srNotes').innerHTML = '<p>平仓涉及 '+s.stocks+' 只股票、'+s.signal_days+' 个信号日。各子策略独立记账，胜率按笔统计，账户按本金权重合并。</p>' +
      report.notes.map(n=>'<p>'+esc(n)+'</p>').join('') + '<p>分段日期 '+esc(report.middle)+
      ' · 次日不可买 '+(x.blocked||0)+' · 持仓重叠 '+(x.overlap||0)+' · 延期卖出 '+(x.delayed||0)+' · 期末不足持有期 '+(x.tail||0)+'</p>';
    showView('chart');
    ui.render();
  }
  function table(header, body) {
    return '<div class="sr-grid"><table><thead><tr>'+header.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+
      body.map(row=>'<tr>'+row.map((v,i)=>'<td'+(header[i]==='命中依据' ? ' class="sr-evidence"' : '')+'>'+v+'</td>').join('')+'</tr>').join('')+
      '</tbody></table></div>';
  }
  function chart(host) {
    const points=report.curve, width=960, left=64, right=944, bottom=192;
    const lines=[['策略','nav','var(--blue)'],['沪深300','benchmark','var(--teal)'],['回撤','dd','var(--amber)']];
    const vals = points.flatMap(p=>[p.nav-1, p.benchmark==null ? 0 : p.benchmark-1, p.dd]);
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
        if (p[field]==null) { pen=false; return; }
        path+=(pen?'L':'M')+x(i)+' '+y(p[field]-(field==='dd'?0:1));
        pen=true;
      });
      svg+='<path d="'+path+'" stroke="'+color+'" stroke-width="2" stroke-linejoin="round" fill="none"/>';
    }
    host.innerHTML='<div class="sr-legend">'+lines.map(([title,,color])=>'<span><i style="background:'+color+'"></i>'+title+'</span>').join('')+
      '<output></output></div><svg role="img" aria-label="策略收益、沪深300与最大回撤走势" viewBox="0 0 960 220" fill="currentColor" font-size="12">'+svg+
      '<line y1="12" y2="192" stroke="currentColor" stroke-dasharray="3 3"/></svg>';
    const plot=host.querySelector('svg');
    function point(i) {
      const p=points[i];
      host.querySelector('output').textContent = p.day+'　策略 '+pct(p.nav-1,true)+'　沪深300 '+pct(p.benchmark==null?null:p.benchmark-1,true)+'　回撤 '+pct(p.dd,true);
      plot.querySelector('line').setAttribute('transform','translate('+x(i)+' 0)');
    }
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
    if (view === 'trades') {
      filter.innerHTML = '<option value="">全部策略</option>' + legs.map((l,i)=>
        '<option value="'+i+'">'+(i ? 'B ' : 'A ')+esc(l.name)+'</option>').join('');
      filter.value = leg;
      target.textContent = '正在读取成交记录…';
      try {
        const r = await api('trades',{id:reportId, offset, leg:leg === '' ? null : Number(leg)});
        if (token !== viewId) return;
        if (!r.total) { target.textContent='区间内无已平仓交易。'; return; }
        target.innerHTML = table(['股票','策略','信号日','买入日','买入价','卖出日','卖出价','净收益','延卖天数','命中依据'],
          r.trades.map(t=>[esc(t.name)+' '+esc(t.code),esc(legs[t.leg].name),esc(t.signal),esc(t.buy),ratio(t.entry),
            esc(t.sell),ratio(t.exit),signed(t.net),t.delayed,esc(t.evidence)]))+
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
      source=manage ? all().find(p=>p.id===$('srPick').value) : update ? {...plans.find(p=>p.id===selected),legs} : {legs};
      const builtin=defaults.includes(source);
      $('srName').value=source.name || '';
      $('srConfirm').hidden=builtin;
      set('srConfirm',manage?'重命名':update?'确认更新':'保存');
      $('srCopy').hidden=!manage;
      $('srDelete').hidden=!manage || builtin;
      set('srDelete','删除');
      deleting=false;
      set('srFeedback',builtin?'内置组合可改名保存副本。':update?'保存后将替换该组合的条件、权重和持有周期。':'');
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
        const r=await api('save',{id:copy ? '' : source.id, name, legs:list});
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
      if (!id || legs.length !== 1 || !ui.validate()) return;
      read();
      const source = all().find(p=>p.id===id);
      const next = source ? clone(source.legs[0]) : newPlan().legs[0];
      if (legs[0].name==='自定义') legs[0].name='策略 A';
      if (!source || legs[0].name===next.name) next.name='策略 B';
      legs[0].weight=next.weight=50;
      legs.push(next);
      active=1; dirty=true;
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
    document.querySelectorAll('#scrAdv input, #scrAdv select, [data-scr-param], #scrPresetMode, #srSector, #srHold, #srWeight, #srLegName')
      .forEach(el=>el.addEventListener('input',changed));
    for (const id of ['srStart','srEnd','srCapital','srCost','srFill','scrRefresh']) $(id).addEventListener('input',()=>invalidate(true));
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
        choose({id:original?.id || '',legs:s.legs});
        dirty=!!original && !sameRules(original.legs,s.legs);
        renderPlan();
        range(0); $('srStart').value=s.start; $('srEnd').value=s.end;
        $('srCost').value=s.cost; $('srCapital').value=s.capital;
        set('srState','上次保存的回测 · 按原条件恢复');
        display(job);
      } catch(e) { if(sequence===serial) message(e.message); }
    });
  }
  async function init() {
    try {
      const data=await api('init');
      defaults=data.builtins; plans=data.plans;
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
