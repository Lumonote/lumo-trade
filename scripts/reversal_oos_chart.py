"""强势反转双方案年度复核。报告只嵌入各情景的日终曲线和汇总。"""
import json
from pathlib import Path


_METRICS = ('n', 'wins', 'win_rate', 'account_return', 'max_dd')


def _metrics(row):
    return {k: row[k] for k in _METRICS}


def _pair(rows):
    ordered = sorted(rows, key=lambda r: r['period'])
    if [r['period'] for r in ordered] != [6, 10]:
        raise ValueError('每个区间需要 6 日和 10 日两组结果')
    return ordered


def _account(rows):
    pair = _pair(rows)
    dates = [p['day'] for p in pair[0]['report']['curve']]
    if not dates or dates != [p['day'] for p in pair[1]['report']['curve']]:
        raise ValueError('两组账户日期未对齐')
    series = []
    for row in pair:
        report = row['report']
        series.append(dict(name=row['name'], **_metrics(report['summary']),
                           nav=[p['nav'] for p in report['curve']],
                           dd=[p['dd'] for p in report['curve']]))
    return dict(dates=dates, rows=series)


def _case(case):
    pair = _pair(case['rows'])
    annual = {}
    for row in pair:
        for y in row['checked']['annual']:
            key = str(y['year'])
            slot = annual.setdefault(key, dict(start=y['start'], end=y['end'], rows=[]))
            if (slot['start'], slot['end']) != (y['start'], y['end']):
                raise ValueError('同一年度两组区间不一致')
            slot['rows'].append(_metrics(y))
    if any(len(item['rows']) != 2 for item in annual.values()):
        raise ValueError('年度对比缺少一组结果')
    years = {str(y): _account(rows) for y, rows in case.get('years', {}).items()}
    windows = [dict(start=w['start'], end=w['end'], rows=[_metrics(r) for r in _pair(w['rows'])])
               for w in case.get('windows', [])]
    return dict(label=case['label'], note=case['note'], full=_account(pair),
                annual=annual, years=years, windows=windows)


def render(root: Path, cases: list):
    data = json.dumps([_case(c) for c in cases], ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).replace('<', r'\u003c')
    (root/'双方案年度对比.html').write_text(_PAGE.replace('__DATA__', data), encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势反转 · 双方案年度验证</title>
<style>
*{box-sizing:border-box}body{background:#f4f6f8;color:#182d43;margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1176px;padding:28px 24px;margin:auto}header{border-top:4px solid #173955;padding-top:12px}
h1{font-size:clamp(23px,3vw,32px);letter-spacing:-.03em;margin:8px 0}h2{margin:0;font-size:17px}
.row,.legend{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
section{min-width:0;background:white;border:1px solid #d9e2ea;border-radius:12px;padding:16px 20px;margin-top:15px}
aside{background:#fff5e4;border-left:3px solid #d59427;padding:10px 15px;font-size:13px;color:#77440c;margin:9px 0}
p,footer{font-size:13px;color:#52677c;margin:6px 0}footer{margin-top:12px}
select{background:white;color:#203f63;font:inherit;max-width:100%;padding:6px 9px;border:1px solid #becddc;border-radius:6px;cursor:pointer}
#note{color:#284c6b;font-size:14px}#mode{color:#194787}
.scroll{overflow:auto;margin-top:10px}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}
td,th{padding:8px 10px;border-bottom:1px solid #e5ebf1}th{background:#f3f6fa;color:#50667b;font-size:13px;font-weight:560}
td:first-child,th:first-child{text-align:left}#totals td{font-size:18px;font-weight:620}
#totals tr:last-child td{color:#52677c;font-size:13px;font-weight:500}
.six,.ten{font-weight:630}.six{color:#295dba}.ten{color:#067968}
.dot:before{display:inline-block;content:'';border-radius:50%;background:currentColor;width:9px;height:9px;margin-right:6px}
.legend{font-size:13px;gap:18px}td.best{background:#ecf6f0}
#years td[rowspan]{font-weight:600;text-align:left}#years td[rowspan] small{display:block;color:#607386;font-weight:400}
#years td.active{background:#eaf2ff}#years tbody tr td:nth-last-child(5),#years th:nth-child(2){text-align:left}
canvas{display:block;width:100%;touch-action:pan-y;cursor:crosshair}
output{display:flex;gap:10px 24px;flex-wrap:wrap;padding:9px 12px;border-radius:6px;background:#f4f7fa;margin-top:6px;font-size:13px}
input{accent-color:#295dba;min-width:70px;flex:1}time{font-weight:600}.summary{color:#214562;font-weight:580;white-space:pre-line}
@media(max-width:680px){main{padding:13px 8px}section{padding:12px 10px}td,th{padding:7px 5px;font-size:12px}
#totals td{font-size:13px}#totals tr:last-child td{font-size:12px}
select{width:100%}.scroll td[rowspan]{position:sticky;left:0;background:#f6f8fb}output{font-size:12px;gap:4px;padding:8px}
output span{width:100%}.legend{font-size:12px;gap:6px 12px}.dot:before{margin-right:4px}#note{font-size:13px}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>强势反转 · 双方案年度验证</h1><select id="scenario" aria-label="数据与情景"></select></div>
<p id="note"></p>
<aside><strong>分开检验</strong>　2020–2024 年用统一代理数据做样本外检验。2023 年 9 月至 2024 年的原始资金数据用于短段补充。2025–2026 年已参与选参，仅作基准。各段分别运行，不拼接净值。</aside>
</header>
<section><div class="row"><h2>账户表现</h2><select id="mode" aria-label="连续账户或年度空仓重置"></select></div>
<p id="basis"></p>
<div class="scroll"><table id="totals"><thead><tr><th>方案</th><th>盈利胜率</th><th>累计收益率</th><th>最大回撤</th><th>盈利 / 平仓</th></tr></thead><tbody></tbody></table></div>
<p>差值为 10 日减 6 日，单位为百分点。回撤差为正表示跌幅缩小。胜率只计扣费后已平仓的交易，账户收益含期末持仓浮盈亏。</p></section>
<section><div class="row"><h2>逐年表现</h2><strong id="yearMode"></strong></div>
<p id="yearNote"></p>
<div class="scroll"><table id="years"><thead><tr><th>起止日期</th><th>方案</th><th>盈利 / 平仓</th><th>盈利胜率</th><th>年度收益率</th><th>最大回撤</th></tr></thead><tbody></tbody></table></div>
<p class="summary" id="yearStats"></p><p>浅绿色标出同一年度表现较好的指标。部分年份只覆盖表中列出的交易日期。</p></section>
<section><div class="row"><h2>每日净值与回撤</h2><div class="legend" id="legend"></div></div>
<p>移动指针或拖动滑块检查同一天的读数。净值从 1 起算，图中回撤相对当前账户此前的日终高点计算。</p>
<canvas id="nav" aria-label="日终净值对照"></canvas><canvas id="dd" aria-label="日终回撤对照"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看日期"></div>
<output id="info"></output></section>
<section id="rolling"><div class="row"><h2>滚动一年收益率</h2><div class="legend" id="rollingLegend"></div></div>
<p>按窗口结束日期排列，始终展示当前情景的全部窗口，独立于上方年度选择。相邻窗口重叠，窗口数不能视为独立样本数。</p>
<p class="summary" id="rollStats"></p>
<canvas id="returns" aria-label="滚动一年收益率对照"></canvas>
<div class="row"><time id="interval"></time><input type="range" min="0" step="1" id="window" aria-label="查看滚动窗口"></div>
<output id="values"></output></section>
<footer>两组初始资金均为 10 万元，最多同时持有 5 只，按 5 日预算分配资金。D 为信号次日的买入日，均按 D+N 到期。6 日方案收盘买、开盘卖，10 日方案收盘买、收盘卖。回测未模拟委托排队，历史结果不构成投资建议。</footer>
</main><script type="application/json" id="data">__DATA__</script>
<script>
const get=id=>document.getElementById(id),cases=JSON.parse(get('data').textContent);
const menu=get('scenario'),mode=get('mode'),seek=get('seek'),roll=get('window');
const keys=['win_rate','account_return','max_dd'],colors=['#295dba','#067968'],styles=['six','ten'];
const pct=v=>v==null?'—':(100*v).toFixed(2)+'%';
function diff(a,b){return a==null||b==null?'—':(b>a?'+':'')+((b-a)*100).toFixed(2)}
const count=r=>r.wins+' / '+r.n;
let active,account,series;
function cell(tr,value,cls=''){
 const c=tr.insertCell();c.textContent=value;c.className=cls;return c;
}
function legend(id,values){
 get(id).replaceChildren(...values.map((v,j)=>{
  const label=document.createElement('span');label.className=styles[j]+' dot';label.textContent=v;return label;
 }));
}
function metrics(tr,rows,j){
 for(const k of keys){
  const a=rows[j][k],b=rows[1-j][k];cell(tr,pct(a),a!=null&&b!=null&&a>b?'best':'');
 }
}
function stats(blocks){
 return account.rows.map((r,j)=>{
  const ret=b=>b.rows[j].account_return;
  const valid=blocks.filter(b=>Number.isFinite(ret(b)));
  if(!valid.length)return r.name+'　无有效区间';
  const positive=valid.filter(b=>ret(b)>0).length;
  const worst=valid.reduce((a,b)=>ret(b)<ret(a)?b:a);
  const start=worst.dates?worst.dates[0]:worst.start,end=worst.dates?worst.dates.at(-1):worst.end;
  return r.name+'　正收益 '+positive+' / '+valid.length+'　最低收益 '+pct(ret(worst))+'（'+start+' 至 '+end+'）';
 }).join('\n');
}
function annual(reset){
 const entries=Object.entries(reset?active.years:active.annual);
 get('yearMode').textContent=reset?'每年空仓起步':'连续持仓跨年';
 get('yearNote').textContent=reset?'每年分别以 10 万元空仓起步。表中各行相互独立，年度收益不能直接连乘为连续账户收益。':
 '延续上年末持仓和现金，按年初权益计算当年收益，年内重新计算净值高点。平仓交易按卖出日归属年度。';
 const body=get('years').tBodies[0];body.replaceChildren();
 for(const [year,a] of entries){
  const start=reset?a.dates[0]:a.start,end=reset?a.dates.at(-1):a.end;
  a.rows.forEach((r,j)=>{
   const tr=body.insertRow();
   if(!j){
    const title=cell(tr,year+' 年',mode.value===year?'active':'');title.rowSpan=2;
    const dates=document.createElement('small');dates.textContent=start.slice(5)+' 至 '+end.slice(5);title.append(dates);
   }
   cell(tr,account.rows[j].name,styles[j]);cell(tr,count(r));metrics(tr,a.rows,j);
  });
 }
 get('yearStats').textContent=stats(entries.map(e=>e[1]));
}
function changeAccount(){
 const reset=mode.value!=='full';
 account=reset?active.years[mode.value]:active.full;
 const {dates,rows}=account;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('basis').textContent=reset?'仅显示所选年度独立账户的汇总与曲线，未继承上年持仓。':
 '全期空仓起步，跨年继续持有。'+(mode.options.length===1?'本情景仅提供连续账户。':'切换到年度重置可查看各年独立回测。');
 const body=get('totals').tBodies[0];body.replaceChildren();
 rows.forEach((r,j)=>{
  const tr=body.insertRow();cell(tr,r.name,styles[j]+' dot');metrics(tr,rows,j);cell(tr,count(r));
 });
 const tr=body.insertRow();cell(tr,'差值');keys.forEach(k=>cell(tr,diff(rows[0][k],rows[1][k])));cell(tr,'—');
 annual(reset);legend('legend',rows.map(r=>r.name));seek.max=dates.length-1;seek.value=seek.max;inspect();
}
function load(){
 active=cases[+menu.value];get('note').textContent=active.note;
 mode.replaceChildren(new Option('连续账户 · 全期','full'));
 Object.keys(active.years).forEach(y=>mode.add(new Option('年度空仓重置 · '+y+' 年',y)));
 mode.disabled=mode.options.length===1;
 changeAccount();
 const w=active.windows;get('rolling').hidden=!w.length;
 if(!w.length)return;
 legend('rollingLegend',active.full.rows.map(r=>r.name));
 series=[0,1].map(j=>w.map(a=>a.rows[j].account_return));
 get('rollStats').textContent=stats(w);
 roll.max=w.length-1;roll.value=roll.max;inspectRoll();
}
function chart(id,dates,lines,i,range,update){
 const el=get(id),ctx=el.getContext('2d'),w=el.clientWidth,h=id==='dd'?152:222;
 const ratio=window.devicePixelRatio||1,pad=59,end=w-10,bottom=h-24;
 el.width=Math.round(w*ratio);el.height=Math.round(h*ratio);el.style.height=h+'px';
 ctx.scale(ratio,ratio);ctx.font='11px sans-serif';
 const base=id==='nav'?1:0,values=lines.flat().filter(Number.isFinite);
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
function inspect(){
 const {dates,rows}=account,i=+seek.value;get('day').textContent=dates[i];
 for(const k of ['nav','dd'])chart(k,dates,rows.map(r=>r[k]),i,seek,inspect);
 legend('info',rows.map(r=>r.name+'　净值 '+r.nav[i].toFixed(6)+'　回撤 '+pct(r.dd[i])));
}
function inspectRoll(){
 const w=active.windows;if(!w.length)return;
 const i=+roll.value,a=w[i];get('interval').textContent=a.start+' 至 '+a.end;
 chart('returns',w.map(r=>r.end),series,i,roll,inspectRoll);
 legend('values',active.full.rows.map((r,j)=>r.name+'　收益 '+pct(series[j][i])+'　回撤 '+pct(a.rows[j].max_dd)));
}
cases.forEach((c,i)=>menu.add(new Option(c.label,i)));
menu.onchange=load;mode.onchange=changeAccount;seek.oninput=inspect;roll.oninput=inspectRoll;
window.addEventListener('resize',()=>{inspect();inspectRoll()});load();
</script></html>"""
