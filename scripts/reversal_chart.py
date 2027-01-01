"""强势反转 5 日双账户复核页。只用已核验结果，图表和数据全部内嵌。"""
from __future__ import annotations

from datetime import date
from html import escape
import json
from pathlib import Path
from string import Template


def _intervals(rows, key):
    """按连续交易日合并非原归档区间，周末和节假日不切段。"""
    spans = []
    start = None
    for i, row in enumerate(rows):
        if row[key] == 'archive':
            continue
        if i == 0 or rows[i-1][key] == 'archive':
            start = row['day']
            spans.append(start)
        else:
            spans[-1] = start + ' 至 ' + row['day']
    return '、'.join(spans) or '无'


def render(root: Path, results: list, audit: list):
    case = results[0]
    main = case['validated']
    curves = [case['accounts'][key]['curve'] for key in ('ten', 'five')]
    points = []
    for meta, a, b in zip(audit, *curves, strict=True):
        if meta['day'] != a['day'] or meta['day'] != b['day']:
            raise ValueError('图表日期与覆盖记录不匹配')
        points.append([date.fromisoformat(meta['day']).isoformat(), a['nav'], b['nav'], a['dd'], b['dd'],
                       meta['industry'] != 'archive', meta['hot'] != 'archive',
                       meta['valid'], meta['signals'], a['positions'], b['positions']])
    bands = [sum(p[i] for p in points) for i in (5, 6)]
    ci = main['bootstrap']
    # 只发布汇总与日终数据，不把完整交易台账重复嵌入 HTML。
    payload = json.dumps(dict(points=points, main=main, cases=[
        [item['label'], item['validated']] for item in results[1:]
    ]), ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    html = _PAGE.substitute(
        start=points[0][0], end=points[-1][0], days=len(points),
        capital=f"{main['ten']['start_value']:,.0f}",
        industry=bands[0], hot=bands[1],
        industry_spans=escape(_intervals(audit, 'industry')),
        hot_spans=escape(_intervals(audit, 'hot')),
        low=sum(p[7] < 4000 for p in points),
        filled=sum(not row['original_complete'] and row['complete'] for row in audit),
        incomplete=sum(not row['complete'] for row in audit),
        mean=f"{ci['mean_daily_delta']*10000:+.2f}",
        ci=' 至 '.join(f'{x*10000:+.2f}' for x in ci['ci95']),
        block=ci['block_days'], draws=f"{ci['draws']:,}", payload=payload)
    (root/'强势反转5日对比.html').write_text(html, encoding='utf-8')


_PAGE = Template("""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势反转 5 日 · 持仓上限对照</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#182d43;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1136px;padding:32px 28px;margin:auto}header,section,footer{margin-bottom:20px}
header{border-top:4px solid #173955;padding-top:14px}.row{display:flex;gap:8px;justify-content:space-between;align-items:center;flex-wrap:wrap}
h1{font-size:clamp(22px,3vw,32px);letter-spacing:-.03em;margin:12px 0 0}h2{font-size:17px;margin:0}h3{font-size:14px;margin:10px 0 2px}
p,small,footer{color:#52677c;font-size:13px;margin:5px 0}small{display:block}strong{font-weight:650}
section{padding:18px 22px;background:white;border:1px solid #d9e2ea;border-radius:12px}
aside{padding:9px 14px;background:#fff5e4;color:#77440c;border-left:3px solid #d59427;margin:12px 0;font-size:13px}
summary,a{cursor:pointer;color:#2458ab}summary{font-weight:600}details{margin:10px 0}a{margin-right:14px}
.ten{color:#295dba}.five{color:#067968}.dot:before{content:'';display:inline-block;width:10px;height:10px;border-radius:50%;background:currentColor;margin-right:6px}
.scroller{overflow:auto;margin:10px 0 4px}table{border-collapse:collapse;width:100%;font-size:13px;text-align:right;white-space:nowrap}
td,th{padding:8px 10px;border-bottom:1px solid #e5ebf1}th{font-weight:550;background:#f3f6fa;color:#586b7e}
th:first-child,td:first-child{text-align:left;padding-left:6px}td:first-child{font-weight:600}
tbody tr:hover{background:#f3f8fe}#primary td{font-size:18px;font-weight:640}#primary tr:last-child td{font-size:13px;color:#4e6378}
.legend{display:flex;gap:19px;font-weight:600}.plot{width:100%;touch-action:pan-y;display:block;user-select:none;cursor:crosshair}
output{display:block;background:#f4f7fa;padding:9px 12px;border-radius:6px;color:#2e475d;font-size:13px}
.inspect{display:flex;align-items:center;gap:14px;margin-top:10px}input{flex:1;min-width:0;accent-color:#295dba}time{font-weight:600}
#source{color:#835011}select{font:inherit;color:#203f63;background:white;border:1px solid #becddc;padding:5px 10px;border-radius:6px}
.positive{color:#057463}.negative{color:#ab431c}
@media(max-width:720px){main{padding:14px 9px}section{padding:12px 10px;border-radius:8px}td,th{padding:7px 6px;font-size:12px}
#primary td{font-size:15px}#primary tr:last-child td{font-size:12px}.scroller td:first-child,.scroller th:first-child{position:sticky;left:0;background:#f8fafc}
.scroller td:first-child{white-space:normal;min-width:86px}header{padding-left:4px}output{padding:5px 7px}.inspect{gap:6px}}
@media print{main{padding:0}section{break-inside:avoid}.scroller{overflow:visible}td,th{padding:4px;font-size:10px}}
</style>
<main>
<header><div class="row"><strong>Lumo Trade　/　组合研究</strong><span>$start 至 $end　·　$days 个交易日</span></div>
<h1>强势反转 5 日 · 持仓上限对照</h1>
<p>每组以 $capital 元空仓起步，使用相同信号、相同费用与交易规则。仅将同时持仓上限从 10 只改为 5 只。</p>
<aside><strong>含历史重建数据</strong>　行业排名有 $industry 日采用申万二级重建，热点有 $hot 日采用历史成分重建。热点仅影响题材限额。<a href="#coverage">查看逐段日期</a></aside>
</header>
<section><h2>连续账户表现</h2>
<div class="scroller"><table id="primary"><thead><tr><th>持仓上限</th><th>盈利胜率</th><th>累计收益率</th><th>最大回撤</th></tr></thead><tbody></tbody></table></div>
<p>差值按 5 只减 10 只计算，单位为百分点。回撤差为正时，跌幅缩小。</p>
<div class="scroller"><table id="account"><thead><tr><th>持仓上限</th><th>盈利 / 平仓</th><th>平均仓位</th><th>合计费用（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
</section>
<section><div class="row"><h2>每日净值与回撤</h2><div class="legend"><span class="ten dot">10 只</span><span class="five dot">5 只</span></div></div>
<p>移动指针、轻触图表或用下方滑块逐日查看。净值起点为 1，回撤按日终高点计算。</p>
<div id="plots"><svg id="nav" class="plot" role="img" aria-label="两组每日账户净值"></svg>
<svg id="dd" class="plot" role="img" aria-label="两组每日回撤"></svg></div>
<div class="inspect"><time id="date"></time><input id="seek" type="range" min="0" step="1" aria-label="检查交易日"></div>
<output id="info"></output><small id="source"></small>
</section>
<section><div class="row"><h2>分年与情景复核</h2><select id="metric" aria-label="对比指标">
<option value="account_return">收益率</option><option value="win_rate">盈利胜率</option><option value="max_dd">最大回撤</option></select></div>
<p>分年结果沿用上一年末持仓，重算年内高点。其余情景各自空仓起步。切换指标可比较两组差异。</p>
<div class="scroller"><table id="cases"><thead><tr><th>期间或规则</th><th>交易日</th><th>10 只</th><th>5 只</th><th>差值（百分点）</th><th>平仓笔数（10 / 5）</th></tr></thead><tbody></tbody></table></div>
<p>主对照的日均收益差为 $mean 基点。按 $block 日连续区块配对重采样 $draws 次，探索性 95% 区间为 $ci 基点。该区间只适用于日均差。此前已查看上次留出段表现，本次为历史复核。</p>
<details><summary>情景的选股与成交口径</summary>
<p>仅原归档情景在缺原行业标签的日期暂停发出新信号，热点缺归档时不设题材标签。低覆盖日暂停组在有效股票不足 4,000 只的日期暂停发出新信号。两者均继续估值和处理已有订单。</p>
<p>涨跌额复核组额外纳入同股同日正式涨跌额非零、据此重算的涨跌幅与资金表相差不超过 0.005 个百分点的记录，成交仍采用正式日线。次日开盘模式在买入经过 5 个交易日后，于下一开盘卖出。</p>
</details></section>
<section id="coverage"><h2>原始归档与重建范围</h2>
<p>以下按交易日连续区间列出重建日期。其余交易日使用对应的原归档。每日数据的发布时间和修订历史无法完全还原。</p>
<h3>行业重建　$industry 日</h3><p>$industry_spans</p>
<h3>热点重建　$hot 日</h3><p>$hot_spans</p>
<p>申万二级按纳入和剔除日期还原同行。热点按当日板块涨幅及历史成员重建，$filled 日通过后续概念补齐板块，$incomplete 日仍不完整。有效股票不足 4,000 只的交易日共 $low 日。</p>
<h3>选股与交易规则</h3>
<p>剔除 ST，要求资金表与日线收盘价相符、连续行情至少 21 日。本股以外至少有 10 名同行。同行平均涨幅排名前 20%、上涨且资金净流入，同时满足阳线穿均线和缩量条件，缩量参数为 0.5。主力净流入降序，同值按代码升序。</p>
<p>每日最多新增 5 只，单股、行业与题材上限分别为 10%、25%、30%，保留现金 10%。相关系数上限 0.8，单笔计划风险 1%。开启市场风控，不启用健康调仓或提前退出。</p>
<p>次日收盘按 100 股整手买入，第 5 个后续交易日收盘卖出。涨停不买，跌停或停牌顺延卖出。往返费率 0.20% 含卖出税 0.05%，单边最低佣金 5 元，单边滑点 0.05%。盈利胜率只计算已平仓交易，净值计入未实现盈亏。未模拟排队和部分成交。</p>
</section>
<footer><a href="每日数据覆盖.csv">每日覆盖</a><a href="每日净值.csv">每日净值</a><a href="情景对照.csv">情景明细</a><a href="逐笔平仓.csv">逐笔平仓</a>历史模拟无法保证未来收益。</footer>
</main>
<script type="application/json" id="payload">$payload</script>
<script>
const get=id=>document.getElementById(id),{points,main,cases}=JSON.parse(get('payload').textContent);
const pct=x=>x==null?'—':(100*x).toFixed(2)+'%',diff=x=>x==null?'—':(x>0?'+':'')+(100*x).toFixed(2);
const money=x=>x.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
function row(id,cells,style=''){
 const r=get(id).tBodies[0].insertRow();
 cells.forEach((v,i)=>{const c=r.insertCell();c.textContent=v;if(!i)c.className=style});
 return r;
}
for(const [k,title] of [['ten','10 只'],['five','5 只']]){
 const s=main[k];
 row('primary',[title,pct(s.win_rate),pct(s.account_return),pct(s.max_dd)],k+' dot');
 row('account',[title,s.wins+' / '+s.n,pct(s.capital_utilization),money(s.fees),money(s.end_value)],k);
}
row('primary',['差值',...['win_rate','account_return','max_dd'].map(k=>diff(main.delta[k]))]);
function compare(){
 const m=get('metric').value;
 get('cases').tBodies[0].replaceChildren();
 for(const [title,r] of [...main.annual.map(y=>[y.year+' 年',y]),...cases]){
  const delta=r.delta[m],tr=row('cases',[title,r.days,pct(r.ten[m]),pct(r.five[m]),diff(delta),r.ten.n+' / '+r.five.n]);
  tr.title=r.start+' 至 '+r.end;
  if(r.start!==main.start||r.end!==main.end){
   const dates=document.createElement('small');dates.textContent=tr.title;tr.cells[0].append(dates);
  }
  tr.cells[4].className=delta>0?'positive':delta<0?'negative':'';
 }
}
get('metric').onchange=compare;compare();
const range=get('seek'),N=points.length-1,colors=['#295dba','#067968'];
range.max=N;range.value=N;
let cursors=[];
function draw(){
 cursors=[];
 for(const start of [1,3]){
  const svg=get(start===1?'nav':'dd'),w=svg.clientWidth,h=start===1?230:142;
  const pad=56,right=w-10,bottom=h-24,values=points.flatMap(p=>p.slice(start,start+2)),base=start===1?1:0;
  const lo=Math.min(base,...values),hi=Math.max(base,...values),x=i=>pad+(right-pad)*i/Math.max(N,1);
  const y=v=>16+(hi-v)*(bottom-16)/(hi-lo||1);
  svg.setAttribute('height',h);
  let html='';
  for(let k=0;k<=(hi===lo?0:4);k++){
   const v=hi-(hi-lo)*k/4;
   html+='<path stroke="#dce4eb" d="M'+pad+' '+y(v)+'H'+right+'"/><text x="50" y="'+(y(v)+4)+'" text-anchor="end">'+(start===1?v.toFixed(3):pct(v))+'</text>';
  }
  const ticks=Math.max(1,Math.min(N,Math.floor((right-pad)/108)));
  for(let k=0;k<=ticks;k++){
   const i=Math.round(N*k/ticks);
   html+='<text x="'+x(i)+'" y="'+(h-5)+'" text-anchor="'+(!k?'start':k===ticks?'end':'middle')+'">'+points[i][0]+'</text>';
  }
  colors.forEach((color,j)=>{
   html+='<path stroke="'+color+'" fill="none" stroke-width="1.8" d="'+points.map((p,i)=>(i?'L':'M')+x(i)+' '+y(p[start+j])).join('')+'"/>';
  });
  svg.innerHTML='<g font-size="11" fill="#52677c">'+html+'</g><line y1="10" y2="'+bottom+'" stroke="#40556f" stroke-dasharray="3 3"/>'+
    colors.map(c=>'<circle fill="'+c+'" stroke="white" r="4"/>').join('');
  cursors.push(i=>{
   const line=svg.querySelector('line');line.setAttribute('x1',x(i));line.setAttribute('x2',x(i));
   svg.querySelectorAll('circle').forEach((dot,j)=>{dot.setAttribute('cx',x(i));dot.setAttribute('cy',y(points[i][start+j]))});
  });
  svg.onpointerdown=svg.onpointermove=e=>{
   range.value=Math.round((e.clientX-svg.getBoundingClientRect().left-pad)/(right-pad)*N);inspect();
  };
 }
 inspect();
}
function inspect(){
 const i=+range.value,p=points[i];cursors.forEach(fn=>fn(i));get('date').textContent=p[0];
 get('info').replaceChildren(...['10 只','5 只'].map((title,j)=>{
  const el=document.createElement('div');el.style.color=colors[j];
  el.textContent=title+'　净值 '+p[j+1].toFixed(6)+'　回撤 '+pct(p[j+3])+'　持股 '+p[j+9]+' 只';return el;
 }));
 get('source').textContent='行业'+(p[5]?'重建':'原归档')+'　热点'+(p[6]?'重建':'原归档')+'　有效 '+p[7]+' 只　命中 '+p[8]+' 只';
}
range.oninput=inspect;window.addEventListener('resize',draw);draw();
</script></html>""")
