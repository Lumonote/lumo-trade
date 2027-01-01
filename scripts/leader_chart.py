"""龙头趋势策略离线对比，行情、仓位与候选按交易日对齐。"""
import json
from pathlib import Path

from scripts.reversal_compound_chart import _compact


def _budget_ledger(account: dict, report: dict, days: dict, single: bool):
    """每天的仓位、委托和持仓事件必须来自当前账户。"""
    dates = account['dates']
    budgets = report['budgets'] if single else [days[d]['budget'] for d in dates]
    orders = report['daily_orders'] if single else [days[d]['candidates'] for d in dates]
    events = report['daily_events'] if single else [days[d]['events'] for d in dates]
    if any(len(rows) != len(dates) for rows in (budgets, orders, events)):
        raise ValueError('预算、委托或卖出记录与本账户交易日不一致')
    account['budgets'] = budgets
    account['orders'] = [{x['code']: x['amount'] for x in row if x.get('amount')} for row in orders]
    account['events'] = events


def render(root: Path, data: dict):
    payload = dict(carry=_compact(data['carry']), test=_compact(data['test']),
                   selected=data['selected'])
    days = {row['day']: row for row in data['days']}
    if len(days) != len(data['days']) or set(days) != set(payload['carry']['dates']):
        raise ValueError('龙头趋势记录和连续账户交易日不一致')
    payload['days'] = [days[d] for d in payload['carry']['dates']]
    payload['carry']['exposure'] = [row['exposure'] for row in payload['days']]
    payload['test']['exposure'] = [p['exposure'] for p in data['test']['opt']['curve']]
    if not set(payload['test']['dates']).issubset(days):
        raise ValueError('独立账户缺少龙头趋势记录')
    template = _PAGE
    output = '龙头趋势对比.html'
    if data.get('weak'):
        payload['weak'] = data['weak']
        payoff = data.get('payoff') is True
        rebound = data.get('rebound') is True
        title = '盈亏比与动态预算' if payoff else '弱势反弹' if rebound else '弱市防守'
        output = title + '对比.html'
        template = (template.replace('龙头趋势对比', title + '对比')
                    .replace('龙头趋势', '动态预算' if payoff else title).replace('龙头与趋势', title)
                    .replace('机器学习＋大盘过滤', '龙头＋行业重排')
                    .replace('逐日开仓状态', '收益归因所用的上一交易日收盘状态')
                    .replace('当天的开仓状态、仓位和持仓决策', '当日仓位和决策。色带按上一交易日收盘状态标示当日收益归属')
                    .replace('此前已查看 2026 年的行情和回测表现', '此前已多次研究 2026 年的行情和回测表现')
                    .replace('到期持仓处理', '次日收盘卖出')
                    .replace('当天的延持和次日卖出信号', '本账户的卖出信号' if payoff
                             else '到期和个股独立风险卖出信号' if rebound
                             else '到期、亏损退出和主动降仓信号'))
        if payoff or rebound:
            if payoff:
                payload['payoff'] = True
                for mode in ('carry', 'test'):
                    _budget_ledger(payload[mode], data[mode]['opt'], days, mode == 'test')
                    payload[mode]['realized'] = [
                        {k: data[mode][key]['summary'].get(k)
                         for k in ('payoff', 'pending', 'unrealized_pnl')} for key in ('base', 'opt')
                    ]
            else:
                payload['rebound'] = True
            template = (template.replace('弱市防守采用相对沪深 300 的超额强度、亏损提前退出和主动降仓规则。',
                                        '反弹阶段仍属弱势。预测值按五个交易日估算，实际盈亏比仅统计已平仓交易。'
                                        if payoff else '反弹阶段仍属弱势。提前卖出仅由个股独立风险触发，卖出信号在下一交易日收盘执行。')
                        .replace('色带按上一交易日收盘状态标示当日收益归属。',
                                 '上方色带按上一交易日收盘状态标示当日收益归属，下方色带显示当日收盘后的行情阶段。'))
    elif data.get('rank_only'):
        template = template.replace('龙头趋势对比','仅重排探索').replace('龙头与趋势','仅重排').replace('龙头趋势','仅重排')
    elif data.get('min_gain'):
        template = template.replace('龙头趋势对比','高盈利延持探索')
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = template.replace('__DATA__', raw.replace('<', r'\u003c'))
    (root/output).write_text(html, encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>龙头趋势对比 · 组合研究</title>
<style>
*{box-sizing:border-box}body{background:#f4f6f8;color:#162e45;margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1260px;padding:26px 24px;margin:auto}header{border-top:4px solid #173955;padding-top:10px}
h1{font-size:clamp(23px,3vw,31px);letter-spacing:-.03em;margin:7px 0}h2{margin:0;font-size:17px}h3{margin:0;font-size:14px}
.row,.legend,.controls{display:flex;align-items:center;gap:9px;flex-wrap:wrap}.row{justify-content:space-between}
.split{display:grid;grid-template-columns:1.8fr minmax(370px,1fr);gap:14px}
section{min-width:0;background:white;border:1px solid #d9e2ea;border-radius:12px;padding:16px 18px;margin-top:14px}
aside{background:#fff5e4;border-left:3px solid #d59427;padding:8px 13px;font-size:13px;color:#77440c;margin:8px 0}
p,footer,small{font-size:13px;color:#52677c;margin:5px 0}footer{margin-top:12px}
button,select{background:white;color:#2458ab;font:inherit;max-width:100%;padding:5px 10px;border:1px solid #becddc;border-radius:6px;cursor:pointer}
button:hover,button[aria-pressed=true]{border-color:#295dba;background:#eaf3ff}
button:disabled{color:#9cabb9;cursor:default;background:#f6f8fa;border-color:#dce4ec}
.scroll{overflow:auto;margin:9px 0}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}
td,th{padding:8px;border-bottom:1px solid #e5ebf1}th{background:#f3f6fa;color:#50667b;font-size:13px;font-weight:560}
td:first-child,th:first-child{text-align:left}#totals td{font-size:16px;font-weight:600}#totals tr:last-child td{font-size:13px;font-weight:530}
.before,.after{font-weight:630}.before{color:#295dba}.after{color:#067968}
.dot:before{display:inline-block;content:'';border-radius:50%;background:currentColor;width:9px;height:9px;margin-right:6px}
.legend{font-size:13px;gap:15px}.up{color:#06745e}.down{color:#a74620}
#annual tr.active{background:#f0f6ff}#annual td{padding:7px 9px;line-height:1.8}
#annual span{display:block}#annual td:first-child{vertical-align:middle}
canvas{display:block;width:100%;touch-action:pan-y;cursor:crosshair}
output{display:grid;gap:3px;padding:8px 10px;border-radius:6px;background:#f4f7fa;margin-top:6px;font-size:13px}
#info div{display:flex;gap:4px 12px;flex-wrap:wrap}#info span{white-space:nowrap}
input{accent-color:#295dba;min-width:70px;flex:1}time{font-weight:600}
#series{display:flex;gap:6px;margin:6px 0}#series button{font-size:12px;padding:3px 8px}
#states{display:flex;gap:4px 14px;flex-wrap:wrap;margin:4px 0;font-size:12px}
#daily select{color:#203d58;font-weight:600}#daily button{padding:3px 8px}
#regime{margin-top:12px;border-left:3px solid var(--tone);padding:10px 12px;background:#f4f7fa}
#state{font-size:20px;color:var(--tone);font-weight:660}
#strategy{font-size:14px;color:#203d58;margin:3px 0 0;overflow-wrap:anywhere}
#allocation{margin:12px 0}#allocation .row{margin-top:7px;font-size:13px}
.bar{height:6px;border-radius:5px;background:#eaf0f5;margin-top:4px;overflow:hidden}
.bar i{display:block;background:#087968;height:100%}
#decisions{border-top:1px solid #d9e2ea;padding-top:12px;margin-top:15px}
#toggle{display:none}
@media(max-width:1010px){.split{grid-template-columns:1fr;gap:0}}
@media(max-width:720px){main{padding:13px 8px}section{padding:12px 10px}td,th,#annual td{padding:7px 4px;font-size:12px}
button,select{padding:4px 6px;font-size:12px}header .controls,#toggle{width:100%;gap:5px}header .controls button,#toggle button,#series button{flex:auto}
#info div{display:grid;grid-template-columns:1fr 1fr;gap:0 4px}#info div span:first-child{grid-column:1 / -1}
output{font-size:12px;gap:4px;padding:8px}.legend{font-size:12px;gap:6px 12px}.dot:before{margin-right:4px}
#toggle{display:flex}
#annual:not(.amounts) tr>:nth-child(n+6),#annual.amounts tr>:nth-child(n+3):nth-child(-n+5){display:none}
#annual td,#annual th{padding:6px 2px}
#totals{display:grid;grid-template-columns:1.2fr 1fr 1fr 1fr}
#totals thead,#totals tbody{display:contents}#totals tr{display:grid;grid-template-rows:repeat(8,auto)}
#totals th,#totals td,#totals tr:last-child td{font-size:12px;padding:7px 2px}
#totals th{text-align:left}#totals td{text-align:right}#totals td:first-child{background:#f3f6fa}}
#indicators{display:grid;grid-template-columns:1fr 1fr;gap:4px 15px}
#indicators div{display:flex;justify-content:space-between;gap:4px;font-size:13px}
#eventDate,#buyDay{font-size:12px}#eventDate{width:100%;margin:8px 0}
#events{max-height:180px;overflow:auto}#events p{margin:2px 0}#events strong{padding-right:8px}
#states span{font-size:12px}#rules{overflow-wrap:anywhere}
#list{overflow:auto;max-height:360px}#list td,#list th{padding:7px 9px;font-size:13px}
#candidates thead th{position:sticky;top:0}#candidates tbody tr:hover{background:#f5f9fe}
#candidates tr.bought{background:#eef9f6}#candidates td:nth-child(3){text-align:left}
#candidateDay{color:#2458ab;font-weight:600}#sort{font-size:13px}
#list td .meter{display:inline-block;background:#dcf1eb;text-align:right;padding:1px 4px;border-radius:3px;min-width:70px}
#events .sell{color:#a74620}#detailSwitch{display:none}
#weakStats{background:#f4f7fa;padding:9px 12px;border-radius:6px;margin:10px 0}
#weakValues{display:flex;flex-wrap:wrap;gap:5px 20px;font-weight:630}
#target{background:#687f95}
#phaseKey{display:flex;flex-wrap:wrap;gap:4px 14px;margin:4px 0;font-size:12px}
#phaseDate{width:100%;font-size:13px;margin-top:8px}
#phaseText{font-weight:650}
#candidates .modelMetric{white-space:nowrap}
#payoffStats{font-size:13px;margin:12px 0 4px}
#payoffStats>div{display:flex;gap:3px 14px;flex-wrap:wrap}
#payoffStats strong{min-width:58px}
#prediction summary{font-size:13px;color:#2458ab;cursor:pointer}
#prediction{margin:5px 0 10px}
#detailSwitch.payoff{display:flex;gap:5px;margin:10px 0;flex-wrap:wrap}
#detailSwitch.payoff button{font-size:13px}
#detailSwitch.payoff button:nth-child(n+4){order:-1}
#candidates.payoff:not(.forecast) .forecastVal,#candidates.payoff:not(.outcomes) .outcomeVal,
#candidates.payoff:is(.forecast,.outcomes) :is(.leader-score,.persistence,.streak,.relative){display:none}
#budgetLegend{margin:6px 0;font-size:12px}
#budgetLegend span{margin-right:14px}
@media(max-width:720px){
#list td,#list th{padding:6px 2px;font-size:12px}
#list td .meter{min-width:52px;padding:1px 2px}
#detailSwitch{display:flex;gap:5px;margin:9px 0}#detailSwitch button{flex:1}
#candidates:not(.industry) :is(.sector,.streak,.persistence),#candidates.industry :is(.amount,.original,.leader-score){display:none}
#candidates:not(.excess) .relative,#candidates.excess :is(.amount,.leader-score){display:none}
#candidates:not(.models) .modelMetric,#candidates.models :is(.amount,.leader-score){display:none}
#detailSwitch.four{display:grid;grid-template-columns:1fr 1fr}
#detailSwitch.payoff{display:grid;grid-template-columns:repeat(6,1fr)}
#detailSwitch.payoff button{font-size:12px;grid-column:span 2;padding:5px 1px}
#detailSwitch.payoff button:nth-child(n+4){grid-column:span 3}
#candidates.payoff:is(.forecast,.outcomes) :is(.amount,.original){display:none}
#payoffStats>div{font-size:12px;gap:2px 8px}
#payoffStats strong{min-width:48px}
#series{flex-wrap:wrap}
#weakValues{font-size:12px;gap:4px 9px}
#candidates td.sector{white-space:normal;max-width:78px}
#indicators div{font-size:12px}#daily .controls{gap:3px}
}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>龙头趋势对比</h1><div class="controls">
<button id="carry">2023–2026 连续</button><button id="test">2026 独立</button><button id="find">龙头候选</button><button id="jump">年度分解</button></div></div>
<div class="legend"><span class="dot before">原方案 · 机器学习＋大盘过滤</span><span class="dot after">龙头与趋势</span></div>
<p><strong>2026 年配置　</strong><span id="rules"></span></p>
<p id="weakIntro" hidden>弱市防守采用相对沪深 300 的超额强度、亏损提前退出和主动降仓规则。</p>
<aside><strong>历史复演</strong>　此前已查看 2026 年的行情和回测表现，策略开发可能受已知结果影响。独立账户仅重置资金和持仓。</aside>
</header>
<section id="account"><div class="row"><h2 id="heading"></h2><small id="basis"></small></div>
<div id="weakStats" hidden>
<div class="row"><h3>弱势交易日复合收益率</h3><small id="weakDays"></small></div>
<div id="weakValues"></div>
<p>若上一交易日沪深 300 收盘低于其 60 日均线，则当日收益归入弱势组。这里只复合计算这些交易日的账户收益。当日收盘状态用于生成下一交易日的订单。</p>
</div>
<div class="scroll"><table id="totals"><thead><tr><th>方案</th><th>盈利胜率</th><th>复合收益率</th><th>最大回撤</th><th>平均仓位</th><th>平仓笔数</th><th>费用（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p>差值按龙头与趋势减原方案计算后四舍五入。比例差为百分点，回撤差为正表示跌幅缩小。胜率只计已平仓交易，净值含交易费用及期末持仓浮盈亏。</p>
<div id="payoffStats" hidden></div>
</section>
<div class="split">
<section id="charts"><div class="row"><h2>逐日净值</h2><div class="legend"><span class="dot before">原方案</span><span class="dot after">龙头趋势</span></div></div>
<p>移动指针或拖动滑块查看当天的开仓状态、仓位和持仓决策。近 60 日收益包含当日。</p>
<canvas id="nav" aria-label="净值对比"></canvas>
<canvas id="strip" aria-label="逐日开仓状态"></canvas><div id="states"></div>
<div id="phaseTrack" hidden><canvas id="phaseStrip" aria-label="当日收盘行情阶段"></canvas><div id="phaseKey"></div></div>
<div id="series"><button data-key="dd">回撤</button><button data-key="recent">近 60 日收益</button><button data-key="daily">当日收益</button></div>
<div id="budgetLegend" hidden><span class="dot before">次日目标仓位</span><span class="dot after">当日收盘实际仓位</span></div>
<canvas id="detail" aria-label="回撤"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看交易日"></div>
<output id="info"></output></section>
<section id="daily"><div class="row"><h2>当日决策</h2><div class="controls"><button id="prev" aria-label="上一交易日">‹</button><select id="date" aria-label="交易日"></select><button id="next" aria-label="下一交易日">›</button></div></div>

<div id="regime"><small id="stateLabel" hidden>当日收盘状态 · 用于次日订单</small><div id="state"></div><p id="strategy"></p></div>
<div id="allocation">
<div id="targetLine" hidden><div class="row"><span>目标仓位</span><strong id="targetPct"></strong></div><div class="bar"><i id="target"></i></div></div>
<div class="row"><span>收盘实际仓位</span><strong id="actualPct"></strong></div><div class="bar"><i id="actual"></i></div>
</div>
<div id="indicators"></div>
<div id="phasePicker" hidden><select id="phaseDate" aria-label="跳转至反弹日"></select></div>
<div id="decisions"><h3>到期持仓处理</h3>
<select id="eventDate" aria-label="跳转至持仓决策日"></select>
<div id="events"></div>
<p>从上方列表选择事件日，可查看当天的延持和次日卖出信号。卖出信号不代表已成交。</p></div>
<p id="independent" hidden>独立账户仅展示该账户的实际仓位及同日候选。连续账户的买入计划和持仓处理记录仅在连续视图展示。</p>
<div class="row"><p id="overview"></p><button id="openList">查看候选</button></div>
</section></div>
<section id="opportunities"><div class="row"><h2>龙头候选　<span id="candidateDay"></span></h2>
<div class="controls"><button id="prevList">上一日</button><button id="nextList">下一日</button>
<select id="candidateDate" aria-label="跳转至有候选的交易日"></select></div></div>
<p id="explain"></p>
<details id="prediction" hidden><summary>五日预测如何计算</summary>
<p>以信号日为 D，假设 D+1 收盘买入、D+6 收盘卖出，持有 5 个交易日，往返费用按 0.30% 计。盈亏比为平均盈利除以平均亏损幅度。期望收益为胜率乘以平均盈利，再减去亏损概率乘以平均亏损幅度。最大不利幅度为持有期内最差收盘收益的亏损幅度。</p>
<p>原名次取自龙头＋行业重排方案。5 日和 20 日超额为个股同期累计收益率减沪深 300 累计收益率，单位为百分点。切换排序仅影响展示顺序。</p></details>
<div class="row"><small id="count"></small><div class="controls"><select id="sort" aria-label="候选排序">
<option value="rank">策略名次 ↑</option><option value="original">原名次 ↑</option>
<option value="leader">龙头分 ↓</option><option value="persistence">行业持续性 ↓</option>
<option value="streak">强势天数 ↓</option><option id="byAmount" value="amount">拟买金额 ↓</option>
</select><select id="sector" aria-label="行业筛选"></select></div></div>
<div id="detailSwitch"><button aria-pressed="true">排名与龙头分</button><button aria-pressed="false">行业持续性与强势天数</button></div>
<div id="list"><table id="candidates"><thead><tr>
<th>名次</th><th>代码</th><th class="sector">行业</th><th class="original">原名次</th><th class="leader-score">龙头分</th>
<th class="persistence">行业持续性</th><th class="streak">强势天数</th><th class="amount" id="order">次日拟买（元）</th>
</tr></thead><tbody></tbody></table></div>
</section>
<section id="breakdown"><h2 id="yearTitle"></h2>
<p id="yearNote"></p>
<div id="toggle" class="controls"><button aria-pressed="true">胜率、收益与回撤</button><button aria-pressed="false">平仓与账户权益</button></div>
<div class="scroll"><table id="annual"><thead><tr><th>年份</th><th>方案</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th>平仓数</th><th>期初权益（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p id="chain"></p>
</section>

<footer>连续账户保留跨年持仓，独立账户从 2026 年空仓起步。候选来自历史模拟，计划金额不代表实际成交。历史回测不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),data=JSON.parse(get('data').textContent),seek=get('seek');
const weak=Boolean(data.weak),rebound=data.rebound===true,payoff=data.payoff===true,hasPhase=payoff||rebound;
const metrics=['win_rate','account_return','max_dd','capital_utilization','n','fees','end_value'];
const money=v=>v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const percent=v=>v.toFixed(v!==0&&Math.abs(v)<.01?5:2),pct=v=>v==null?'—':percent(100*v)+'%';
const names=['原方案','龙头趋势'],styles=['before','after'],colors=['#295dba','#067968'];
const amount=k=>['fees','end_value','start_value'].includes(k);
const fmt=(k,v)=>v==null?'—':amount(k)?money(v):k==='n'?String(v):pct(v);
let active;
function el(parent,tag,text,cls=''){
 const child=document.createElement(tag);child.textContent=text;child.className=cls;parent.append(child);return child;
}
function cell(tr,text='',cls=''){return el(tr,'td',text,cls)}
function diff(target,k,a,b){
 if(a==null||b==null){target.textContent='—';return}
 const numeric=amount(k)||k==='n',raw=(b-a)*(numeric?1:100);
 const d=Math.abs(raw)<(numeric ? .005 : .000005)?0:raw;
 target.textContent=(d>0?'+':'')+(k==='n'?String(d):amount(k)?money(d):percent(d));
 if(!['fees','capital_utilization','n','start_value'].includes(k))target.className=d>0?'up':d<0?'down':'';
}

function annual(single){
 const body=get('annual').tBodies[0],[base,opt]=active.rows;
 body.replaceChildren();
 get('yearTitle').textContent=get('heading').textContent+' · 年度分解';
 get('yearNote').textContent=(single?'此表仅包含 2026 年独立测试，年初为空仓 10 万元。':
  '逐年继承前一年的持仓与资金。年度收益以年初权益为基数，年内回撤另算。')+'点击年份可定位到该年最后一个交易日。';
 base.annual.forEach((a,i)=>{
  const b=opt.annual[i],tr=body.insertRow(),year=String(a.year);
  const jump=el(cell(tr),'button',year);
  jump.onclick=()=>{
   seek.value=active.dates.findLastIndex(d=>d.startsWith(year+'-'));
   inspect();get('charts').scrollIntoView({block:'nearest'});
  };
  const kind=cell(tr);names.forEach((n,j)=>el(kind,'span',n,styles[j]));el(kind,'span','差值');
  for(const k of ['win_rate','account_return','max_dd','n','start_value','end_value']){
   const c=cell(tr);el(c,'span',fmt(k,a[k]));el(c,'span',fmt(k,b[k]));diff(el(c,'span',''),k,a[k],b[k]);
  }
 });
 get('chain').textContent=single?'':'将连续账户各年增长倍数相乘后减 1，得到全期复合收益率。'+
  active.rows.map((r,j)=>names[j]+' '+pct(r.annual.reduce((v,y)=>v*(1+y.account_return),1)-1)).join('，')+'。';
}



const byDate=new Map(data.days.map(d=>[d.day,d]));
const two=x=>x==null?'—':x.toFixed(2);
const multiple=x=>x==null?'—':two(x)+' 倍';
function realizedSummary(){
 const box=get('payoffStats');box.hidden=false;box.replaceChildren();
 active.realized.forEach((r,j)=>{
  const line=el(box,'div','');
  el(line,'strong',names[j],styles[j]);
  el(line,'span','实际盈亏比 '+multiple(r.payoff));
  if(r.pending!=null)el(line,'span','未平仓 '+r.pending+' 只');
  if(r.unrealized_pnl!=null)el(line,'span','浮动盈亏 '+money(r.unrealized_pnl)+' 元');
 });
}
function dayEvents(i){
 if(payoff)return active.events[i];
 return active===data.test?[]:byDate.get(active.dates[i]).events;
}
let series='dd',selectedDay=-1;
function weakSummary(mode){
 const pair=data.weak[mode],box=get('weakValues');
 box.replaceChildren();
 const count=active.dates.filter(day=>byDate.get(day).prior_state==='弱势').length;
 get('weakDays').textContent='按上一交易日收盘状态　'+count+' / '+active.dates.length+' 日';
 el(box,'span','原方案 '+pct(pair.base),'before');
 el(box,'span',names[1]+' '+pct(pair.opt),'after');
 const delta=el(box,'span','');diff(delta,'account_return',pair.base,pair.opt);
 if(delta.textContent!=='—')delta.textContent='差值 '+delta.textContent+' 个百分点';
}
function load(mode){
 active=data[mode];const single=mode==='test';selectedDay=-1;
 for(const k of ['carry','test'])get(k).setAttribute('aria-pressed',k===mode);
 const {dates,rows}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('heading').textContent=single?'2026 年独立账户':'2023–2026 连续账户';
 get('basis').textContent=single?'两组均以 10 万元空仓起步，未继承上年末持仓和资金。':'两组均以 10 万元空仓起步，跨年不重置。';
 annual(single);
 if(weak)weakSummary(mode);
 if(payoff)realizedSummary();
 const body=get('totals').tBodies[0];body.replaceChildren();
 rows.forEach((r,j)=>{
  const tr=body.insertRow();cell(tr,names[j],styles[j]);
  metrics.forEach(k=>cell(tr,fmt(k,r.summary[k])));
 });
 const tr=body.insertRow();cell(tr,'差值');metrics.forEach(k=>diff(cell(tr),k,rows[0].summary[k],rows[1].summary[k]));

 const hidePlan=single&&!payoff;
 get('order').hidden=hidePlan;get('byAmount').hidden=hidePlan;
 if(hidePlan&&get('sort').value==='amount')get('sort').value='rank';
 get('decisions').hidden=hidePlan;get('independent').hidden=!hidePlan;
 get('explain').textContent='名次沿用当天策略排序，切换排序方式或筛选行业不会改变名次。'+(hidePlan?'仅显示同日候选。':'次日拟买金额为'+(single?'独立':'连续')+'账户收盘后冻结的计划金额。“未计划”表示未安排买入。');
 if(weak)get('explain').textContent+='原名次为龙头＋行业重排方案的名次。5 日和 20 日超额为个股同期累计收益率减沪深 300 累计收益率，单位为百分点。';
 if(rebound)get('explain').textContent+='模型分位和个股独立风险分按百分数显示。风险分越高，风险信号越强。';
 if(payoff)get('explain').textContent=(single?'独立':'连续')+'账户 · 预测按持有 5 个交易日、往返费用 0.30% 估算。通过筛选仍可能因预算或仓位限制未安排买入。切换到“排名与龙头分”可查看次日拟买金额。';
 get('date').replaceChildren(...dates.map((day,i)=>new Option(day,i)));
 get('states').replaceChildren();for(const [text,color] of tones)el(get('states'),'span',text,'dot').style.color=color;
 get('eventDate').replaceChildren(new Option(weak?'跳转至卖出信号日':'跳转至延持或次日卖出日期',''));
 get('candidateDate').replaceChildren(new Option('跳转至候选日',''));
 if(hasPhase)get('phaseDate').replaceChildren(new Option('跳转至反弹日',''));
 dates.forEach((date,i)=>{
  const d=byDate.get(date),events=dayEvents(i);
  if(hasPhase&&d.phase==='反弹')get('phaseDate').add(new Option(date+'　满足 '+d.rebound+' / 4 项',i));
  if(events.length){
   const held=events.filter(e=>e.action==='延持').length;
   const label=weak?'次日收盘卖出 '+events.length:'延持 '+held+' · 次日卖出 '+(events.length-held);
   get('eventDate').add(new Option(date+'　'+label,i));
  }
  if(d.candidates.length)get('candidateDate').add(new Option(date+' · '+d.candidates.length+' 只',i));
 });
 get('eventDate').disabled=get('eventDate').options.length===1;
 get('candidateDate').disabled=get('candidateDate').options.length===1;
 if(hasPhase)get('phaseDate').disabled=get('phaseDate').options.length===1;
 seek.max=dates.length-1;seek.value=seek.max;inspect();
}
const state=d=>weak?d.state:d.paused?'暂停新买':'允许新买';
const tones=new Map(weak?[['常态','#087968'],['预警','#aa6915'],['弱势','#ad3c29']]:[['允许新买','#087968'],['暂停新买','#a65819']]);
const phaseTones=new Map([['上涨','#087968'],['震荡','#64768d'],['下跌','#ad3c29'],['反弹','#7651ad']]);
function strip(i,phase=false){
 const canvas=get(phase?'phaseStrip':'strip'),ctx=canvas.getContext('2d'),w=canvas.clientWidth,h=21,pad=59,end=w-10;
 const scale=window.devicePixelRatio||1,dates=active.dates,n=dates.length;
 canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);canvas.style.height=h+'px';
 ctx.scale(scale,scale);
 const width=(end-pad)/Math.max(n-1,1),x=j=>pad+width*j;
 ctx.fillStyle='#52677c';ctx.font='11px sans-serif';ctx.fillText(phase?'当日阶段':weak?'上日状态':'开仓状态',5,14);
 dates.forEach((day,j)=>{
  const d=byDate.get(day);
  ctx.fillStyle=(phase?phaseTones.get(d.phase):tones.get(weak?d.prior_state:state(d)))||'#dce4eb';
  const left=Math.max(pad,x(j)-width/2),right=Math.min(end,x(j)+width/2);
  ctx.fillRect(left,4,Math.max(1/scale,right-left),13);
 });
 ctx.fillStyle='#152c43';ctx.fillRect(x(i)-1,0,2,h);
 canvas.onpointerdown=canvas.onpointermove=e=>move(Math.round((e.clientX-canvas.getBoundingClientRect().left-pad)/width));
}

function decision(i){
 const d=byDate.get(active.dates[i]),single=active===data.test,events=dayEvents(i);
 get('date').value=i;get('prevList').disabled=get('prev').disabled=i===0;
 get('nextList').disabled=get('next').disabled=i===active.dates.length-1;
 get('regime').style.setProperty('--tone',tones.get(state(d)));get('state').textContent=state(d);
 get('strategy').textContent=(payoff?(single?'独立账户 · ':'连续账户 · '):'')+d.policy;
 const v=active.exposure[i];get('actualPct').textContent=pct(v);
 get('actual').style.width=Math.max(0,Math.min(100,100*v))+'%';
 const indicators=[['指数',two(d.index)],['60 日均线',two(d.ma60)],['基础持有期',d.period+' 日'],['候选',d.candidates.length+' 只']];
 if(weak){
  const target=payoff?active.budgets[i].target:d.target;
  get('targetPct').textContent=target+'%';get('target').style.width=target+'%';
  indicators.push(['上日收盘',d.prior_state||'—'],['次日新买',d.paused?'暂停':'允许']);
  if(hasPhase){
   indicators.push(['当日阶段',d.phase],['反弹条件',d.rebound+' / 4 项']);
   if(payoff){
    const r=d.recovery,b=active.budgets[i];
    indicators.push(['修复概率',pct(r.prob)],['修复模型',r.ready?'已就绪':'未就绪'],
                    ['扩散比例',pct(r.diffusion)],['修复确认',r.confirm?'是':'否'],
                    ['日波动',pct(d.volatility)],['近20日回撤',pct(b.dd)],
                    ['单股上限',b.stock+'%'],['风险预算',b.risk+'%'],
                    ['预算缩减',b.cut?'是':'否'],['符合筛选',d.candidates.filter(c=>c.eligible).length+' 只']);
   }else indicators.push(['模型',d.model_ready?'已就绪':'未就绪'],['独立风险阈值',d.risk_limit?pct(d.risk_limit):'关闭']);
   get('phaseDate').value=d.phase==='反弹'?i:'';
  }else indicators.push(['亏损退出',d.stop?pct(d.stop):'关闭']);
 }
 get('indicators').replaceChildren();
 for(const [title,value] of indicators){
  const line=el(get('indicators'),'div','');el(line,'span',title);const label=el(line,'b',value);
  if(title==='当日阶段'){label.id='phaseText';label.style.color=phaseTones.get(d.phase)}
 }
 get('events').replaceChildren();get('events').scrollTop=0;
 get('eventDate').value=events.length?i:'';
 if(!single||payoff){
  if(!events.length)el(get('events'),'p',weak?'当日没有卖出信号。':'当日没有延持或次日卖出记录。');
  events.forEach(e=>{
   const p=el(get('events'),'p',''),sell=e.action==='卖出';
   el(p,'strong',e.code+'　'+(weak?'次日收盘卖出':sell?'次日卖出':'延持'),sell?'sell':'after');p.append(e.reason);
  });
 }
 get('candidateDay').textContent=d.day;get('candidateDate').value=d.candidates.length?i:'';
 const choices=new Set(d.candidates.map(c=>c.industry||'未分类'));
 get('sector').replaceChildren(new Option('全部行业',''),...Array.from(choices,s=>new Option(s,s)));
 get('overview').textContent=d.candidates.length?'首位 '+d.candidates[0].code+'　'+(d.candidates[0].industry||'未分类'):'当日无候选';
 candidates();
}
function candidates(){
 const i=+seek.value,d=byDate.get(active.dates[i]),hidePlan=active===data.test&&!payoff;
 const order=get('sort').value,industry=get('sector').value;
 const lines=d.candidates.map((c,j)=>({
  ...c,...c.payoff,rank:j+1,industry:c.industry||'未分类',amount:payoff?(active.orders[i][c.code]||0):c.amount
 })).filter(c=>!industry||c.industry===industry);
 const asc=order==='rank'||order==='original';
 lines.sort((a,b)=>(asc?1:-1)*(a[order]-b[order])||a.rank-b.rank);
 const body=get('candidates').tBodies[0];body.replaceChildren();get('list').scrollTop=0;
 get('count').textContent='显示 '+lines.length+' / '+d.candidates.length+' 只';
 if(!lines.length)cell(body.insertRow(),'当日无候选').colSpan=get('candidates').tHead.rows[0].cells.length;
 for(const c of lines){
  const tr=body.insertRow();if(!hidePlan&&c.amount>0)tr.className='bought';
  cell(tr,c.rank);cell(tr,c.code);cell(tr,c.industry,'sector');cell(tr,c.original,'original');
  for(const [v,cls] of [[c.leader,'leader-score'],[c.persistence,'persistence']]){
   const tag=el(cell(tr,'',cls),'span',pct(v),'meter');
   tag.style.background='linear-gradient(90deg,#d8eee7 '+pct(v)+',transparent '+pct(v)+')';
  }
  cell(tr,c.streak,'streak');
  if(weak)for(const value of [c.excess5,c.excess20]){
   const td=cell(tr);diff(td,'account_return',0,value);td.classList.add('relative');
  }
  if(rebound){
   cell(tr,pct(c.model),'modelMetric');
   cell(tr,pct(c.risk),'modelMetric'+(d.risk_limit>0&&c.risk>=d.risk_limit?' down':''));
  }
  if(payoff){
   cell(tr,pct(c.win),'forecastVal');cell(tr,two(c.ratio),'forecastVal');
   cell(tr,pct(c.edge),'forecastVal '+(c.edge>0?'up':c.edge<0?'down':''));
   cell(tr,c.eligible?'通过':'未通过','forecastVal');
   cell(tr,pct(c.gain),'outcomeVal');cell(tr,pct(c.loss),'outcomeVal');
   cell(tr,pct(c.mae),'outcomeVal');cell(tr,c.ready?'就绪':'未就绪','outcomeVal');
  }
  if(!hidePlan)cell(tr,c.amount>0?money(c.amount):'未计划','amount');
 }
}
function candidateView(index){
 get('candidates').classList.toggle('industry',index===1);
 get('candidates').classList.toggle('excess',index===2);
 get('candidates').classList.toggle('models',rebound&&index===3);
 get('candidates').classList.toggle('forecast',payoff&&index===3);
 get('candidates').classList.toggle('outcomes',payoff&&index===4);
 Array.from(get('detailSwitch').children).forEach((b,j)=>b.setAttribute('aria-pressed',j===index));
}
function chart(id,dates,lines,i,range,update){
 const el=get(id),ctx=el.getContext('2d'),w=el.clientWidth,h=id==='detail'?168:215;
 const ratio=window.devicePixelRatio||1,pad=59,end=w-10,bottom=h-24;
 el.width=Math.round(w*ratio);el.height=Math.round(h*ratio);el.style.height=h+'px';
 ctx.scale(ratio,ratio);ctx.font='11px sans-serif';
 const base=id==='nav'?1:0,values=lines.flat().filter(Number.isFinite);
 if(!values.length){ctx.fillStyle='#52677c';ctx.fillText('当前区间不足 60 个交易日',pad,h/2);el.onpointerdown=el.onpointermove=null;return}
 const lo=Math.min(base,...values),hi=Math.max(base,...values),n=dates.length-1;
 const x=k=>pad+(end-pad)*(n?k/n:.5),y=v=>14+(hi-v)*(bottom-14)/(hi-lo||1);
 ctx.textAlign='right';ctx.fillStyle='#52677c';
 for(let k=0;k<=(hi===lo?0:4);k++){
  const v=hi-(hi-lo)*k/4;
  ctx.fillText(id==='nav'?v.toFixed(3):pct(v),pad-6,y(v)+4);
  ctx.strokeStyle='#dce4eb';ctx.beginPath();ctx.moveTo(pad,y(v));ctx.lineTo(end,y(v));ctx.stroke();
 }
 if(lo<base&&base<hi){
  ctx.strokeStyle='#8a99ac';ctx.beginPath();ctx.moveTo(pad,y(base));ctx.lineTo(end,y(base));ctx.stroke();
 }
 const ticks=Math.min(n,Math.max(1,Math.floor((end-pad)/110)));
 for(let k=0;k<=ticks;k++){
  const j=Math.round(n*k/(ticks||1));ctx.textAlign=!n?'center':!k?'left':k===ticks?'right':'center';
  ctx.fillText(dates[j],x(j),h-5);
 }
 ctx.strokeStyle='#8090a1';ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(x(i),10);ctx.lineTo(x(i),bottom);ctx.stroke();ctx.setLineDash([]);
 lines.forEach((line,j)=>{
  ctx.strokeStyle=ctx.fillStyle=colors[j];ctx.lineWidth=1.7;ctx.beginPath();
  line.forEach((v,k)=>{
   if(v==null)return;
   if(!k||line[k-1]==null)ctx.moveTo(x(k),y(v));else ctx.lineTo(x(k),y(v));
  });
  ctx.stroke();
  if(line[i]!=null){ctx.beginPath();ctx.arc(x(i),y(line[i]),3.5,0,Math.PI*2);ctx.fill()}
 });
 el.onpointerdown=el.onpointermove=e=>{
  range.value=Math.round((e.clientX-el.getBoundingClientRect().left-pad)/(end-pad)*n);
  if(+range.value!==i)update();
 };
}


function move(i){seek.value=i;inspect()}
function inspect(){
 const i=+seek.value;get('day').textContent=active.dates[i];
 chart('nav',active.dates,active.rows.map(r=>r.nav),i,seek,inspect);
 const allocation=series==='allocation';
 get('budgetLegend').hidden=!allocation;
 chart('detail',active.dates,allocation?[active.budgets.map(b=>b.target/100),active.exposure]:active.rows.map(r=>r[series]),i,seek,inspect);
 strip(i);if(hasPhase)strip(i,true);if(i!==selectedDay){decision(i);selectedDay=i}
 get('info').replaceChildren();
 active.rows.forEach((r,j)=>{
  const line=el(get('info'),'div','',styles[j]);
  el(line,'span',names[j],'dot');el(line,'span','净值 '+r.nav[i].toFixed(6));
  el(line,'span','当日 '+pct(r.daily[i]));el(line,'span','近 60 日 '+pct(r.recent[i]));el(line,'span','回撤 '+pct(r.dd[i]));
 });
}
function showSeries(button){
 series=button.dataset.key;get('detail').setAttribute('aria-label',button.textContent);
 for(const other of get('series').children)other.setAttribute('aria-pressed',button===other);
 inspect();
}


get('rules').textContent=data.selected;
if(weak){
 get('weakStats').hidden=get('targetLine').hidden=get('weakIntro').hidden=get('stateLabel').hidden=false;
 get('targetLine').querySelector('span').textContent='次日目标仓位';
 get('detailSwitch').children[1].textContent='行业与强势天数';
 el(get('detailSwitch'),'button','超额强度').setAttribute('aria-pressed',false);
 for(const n of [5,20]){
  get('sort').add(new Option(n+' 日超额 ↓','excess'+n),get('byAmount'));
  const th=document.createElement('th');th.className='relative';th.textContent=n+' 日超额';
  get('order').before(th);
 }
}
if(hasPhase){
 get('phasePicker').hidden=get('phaseTrack').hidden=false;
 for(const [text,color] of phaseTones)el(get('phaseKey'),'span',text,'dot').style.color=color;
}
if(rebound){
 get('detailSwitch').classList.add('four');
 el(get('detailSwitch'),'button','模型与独立风险');
 for(const [key,name] of [['model','模型分位'],['risk','独立风险分']]){
  get('sort').add(new Option(name+' ↓',key),get('byAmount'));
  const th=document.createElement('th');th.className='modelMetric';th.textContent=name;
  get('order').before(th);
 }
 candidateView(3);
}
if(payoff){
 get('prediction').hidden=false;
 get('detailSwitch').classList.add('payoff');get('candidates').classList.add('payoff');
 el(get('detailSwitch'),'button','预估胜率与盈亏比');
 el(get('detailSwitch'),'button','盈利与亏损幅度');
 el(get('series'),'button','目标与实际仓位').dataset.key='allocation';
 for(const [key,name,cls] of [
  ['win','预测胜率','forecastVal'],['ratio','盈亏比（倍）','forecastVal'],['edge','期望收益','forecastVal'],['eligible','筛选','forecastVal'],
  ['gain','平均盈利','outcomeVal'],['loss','平均亏损','outcomeVal'],['mae','最大不利幅度','outcomeVal'],['ready','模型','outcomeVal']
 ]){
  get('sort').add(new Option(name+' ↓',key),get('byAmount'));
  const th=document.createElement('th');th.className=cls;th.textContent=name;get('order').before(th);
 }
 candidateView(3);
}
get('phaseDate').onchange=get('eventDate').onchange=get('candidateDate').onchange=e=>{if(e.target.value!=='')move(+e.target.value)};
get('sort').onchange=()=>{
 const key=get('sort').value;
 candidateView(['gain','loss','mae','ready'].includes(key)?4:['model','risk','win','ratio','edge','eligible'].includes(key)?3:key.startsWith('excess')?2:['persistence','streak'].includes(key)?1:0);
 candidates();
};
get('sector').onchange=candidates;
Array.from(get('detailSwitch').children).forEach((b,j)=>b.onclick=()=>candidateView(j));
get('find').onclick=get('openList').onclick=()=>get('opportunities').scrollIntoView({block:'start'});
get('prevList').onclick=()=>move(+seek.value-1);get('nextList').onclick=()=>move(+seek.value+1);
get('date').onchange=()=>move(+get('date').value);
get('prev').onclick=()=>move(+seek.value-1);get('next').onclick=()=>move(+seek.value+1);
for(const key of ['carry','test']){
 for(const r of data[key].rows){
  const growth=(v,i,n)=>i+1<n?null:v/(i+1===n?1:r.nav[i-n])-1;
  r.daily=r.nav.map((v,i)=>growth(v,i,1));
  r.recent=r.nav.map((v,i)=>growth(v,i,60));
 }
 get(key).onclick=()=>load(key);
}
get('jump').onclick=()=>get('breakdown').scrollIntoView({block:'start'});
Array.from(get('toggle').children).forEach((button,i)=>{
 button.onclick=()=>{
  get('annual').classList.toggle('amounts',i===1);
  for(const option of get('toggle').children)option.setAttribute('aria-pressed',option===button);
 };
});

for(const button of get('series').children)button.onclick=()=>showSeries(button);
seek.oninput=inspect;window.addEventListener('resize',inspect);load('carry');showSeries(get('series').firstElementChild);
</script></html>"""
