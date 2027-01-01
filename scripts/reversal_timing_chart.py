"""四组买卖时点的本地交互对照。仅嵌入回测摘要与日终净值。"""
import json
from pathlib import Path


def render(root: Path, cases: list):
    data = []
    for case in cases:
        dates = [p['day'] for p in case['rows'][0]['report']['curve']]
        rows = []
        for row in case['rows']:
            report = row['report']
            if [p['day'] for p in report['curve']] != dates:
                raise ValueError('同一情景的四组交易日未对齐')
            rows.append(dict(name=row['name'], **{key: report['summary'][key] for key in
                             ('win_rate', 'account_return', 'max_dd', 'n')},
                             nav=[p['nav'] for p in report['curve']],
                             dd=[p['dd'] for p in report['curve']]))
        data.append(dict(label=case['label'], offset=case['offset'], dates=dates, rows=rows))
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = _PAGE.replace('__DATA__', payload.replace('<', r'\u003c'))
    (root/'四组时点对比.html').write_text(html, encoding='utf-8')


_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势反转 · 四组买卖时点对比</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f4f6f8;color:#182d43;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1136px;margin:auto;padding:32px 28px}header{border-top:4px solid #173955;padding-top:14px}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:space-between}
h1{font-size:clamp(22px,3vw,32px);letter-spacing:-.03em;margin:10px 0 0}h2{margin:0;font-size:17px}
p,footer{font-size:13px;color:#52677c;margin:6px 0}
section{margin:18px 0;padding:18px 22px;background:white;border:1px solid #d9e2ea;border-radius:12px}
aside{font-size:13px;padding:9px 14px;background:#fff5e4;color:#77440c;border-left:3px solid #d59427;margin-top:12px}
select{max-width:100%;color:#203f63;font:inherit;background:white;border:1px solid #becddc;border-radius:6px;padding:6px 10px}
.table{overflow:auto;margin:12px 0}table{width:100%;border-collapse:collapse;text-align:right;white-space:nowrap}
td,th{padding:10px 12px;border-bottom:1px solid #e5ebf1}th{font-size:13px;color:#586b7e;font-weight:550;background:#f3f6fa}
td{font-size:16px;font-weight:560}td:first-child,th:first-child{text-align:left}
td.best{background:#e6f6f2;color:#045b50;font-weight:700}
canvas{width:100%;display:block;touch-action:pan-y;cursor:crosshair}
.dot:before{content:'';display:inline-block;width:9px;height:9px;border-radius:50%;background:currentColor;margin-right:6px}
#legend{display:flex;gap:6px 16px;flex-wrap:wrap;font-weight:600;font-size:13px}
input{accent-color:#295dba;flex:1}time{font-weight:600}
output{background:#f4f7fa;padding:10px 12px;display:grid;grid-template-columns:1fr 1fr;font-size:13px;border-radius:6px;margin-top:8px}
@media(max-width:750px){main{padding:13px 9px}section{padding:12px 9px}td,th{font-size:12px;padding:8px 4px}
output{grid-template-columns:1fr;padding:7px;font-size:12px}td:first-child,th:first-child{padding-left:0}
#legend{display:grid;grid-template-columns:1fr 1fr;width:100%}select{width:100%}}
</style><main>
<header><div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<h1>强势反转 · 四组买卖时点对比</h1>
<p>每组初始资金 10 万元，最多同时持有 5 只。D 为信号次日的买入日。主对照在买入后第 5 个交易日卖出，D+6 多持有一天，用于复核此前的开盘买、开盘卖规则。</p>
<aside><strong>含历史重建数据</strong>　两年主对照共 485 个交易日，其中 367 日按申万二级重建行业，207 日用当日可用概念补齐热点。这些日期的重建字段与原始快照有别。</aside></header>
<section><div class="row"><h2>账户表现</h2><select id="scenario" aria-label="选择回测情景"></select></div>
<p id="rule"></p>
<div class="table"><table><thead><tr><th>买卖时点</th><th>盈利胜率</th><th>累计收益率</th><th>最大回撤</th><th>平仓数</th></tr></thead><tbody></tbody></table></div>
<p>绿色底纹标出各列最优值。最大回撤越接近零越好。胜率仅统计扣费后已平仓的交易，累计收益计入期末浮盈亏。</p></section>
<section><div class="row"><h2>每日净值与回撤</h2><div id="legend"></div></div>
<p>移动指针或轻触图表可联动查看同一交易日，拖动滑块或用方向键逐日检查。</p>
<canvas id="nav" aria-label="每日净值"></canvas><canvas id="dd" aria-label="每日回撤"></canvas>
<div class="row"><time id="date"></time><input id="seek" aria-label="查看日期" type="range" step="1" min="0"></div>
<output id="info"></output></section>
<footer>主对照采用 0.20% 往返费率，含卖出印花税。单边最低佣金 5 元，另计买卖各 0.05% 滑点。跌停或停牌时顺延卖出。最大回撤按日终净值计算。历史模拟无法保证未来收益。</footer></main>
<script type="application/json" id="data">__DATA__</script>
<script>
const get=id=>document.getElementById(id),cases=JSON.parse(get('data').textContent);
const colors=['#295dba','#067968','#b65213','#8253ae'],pct=x=>x==null?'—':(x*100).toFixed(2)+'%';
const menu=get('scenario'),seek=get('seek');
let active;
cases.forEach((c,i)=>menu.add(new Option(c.label,i)));
function load(){
 active=cases[+menu.value];
 const {dates,rows,offset}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('rule').textContent='计划卖出日为 D+'+offset+'，即买入后第 '+offset+' 个交易日。';
 const body=document.querySelector('tbody');body.replaceChildren();get('legend').replaceChildren();
 rows.forEach((r,j)=>{
  const tr=body.insertRow(),label=tr.insertCell();
  label.textContent=r.name;label.style.color=colors[j];label.className='dot';
  const item=document.createElement('span');item.className='dot';item.style.color=colors[j];item.textContent=r.name;
  get('legend').append(item);
  for(const key of ['win_rate','account_return','max_dd']){
   const td=tr.insertCell();td.textContent=pct(r[key]);
   if(r[key]!=null&&rows.every(s=>s[key]==null||s[key]<=r[key]))td.className='best';
  }
  tr.insertCell().textContent=r.n;
 });
 seek.max=dates.length-1;seek.value=seek.max;inspect();
}
function plot(key,i){
 const canvas=get(key),ctx=canvas.getContext('2d'),w=canvas.clientWidth,h=key==='nav'?236:154;
 const ratio=window.devicePixelRatio||1, left=56,right=w-10,bottom=h-24;
 canvas.width=Math.round(w*ratio);canvas.height=Math.round(h*ratio);canvas.style.height=h+'px';
 ctx.scale(ratio,ratio);ctx.font='11px sans-serif';
 const {rows,dates}=active,n=dates.length-1,values=rows.flatMap(r=>r[key]);
 const base=key==='nav'?1:0,lo=Math.min(base,...values),hi=Math.max(base,...values);
 const x=k=>left+(right-left)*k/(n||1),y=v=>16+(hi-v)*(bottom-16)/(hi-lo||1);
 ctx.textAlign='right';ctx.fillStyle='#52677c';
 for(let t=0;t<=(hi===lo?0:4);t++){
  const v=hi-(hi-lo)*t/4;
  ctx.fillText(key==='nav'?v.toFixed(3):pct(v),50,y(v)+4);
  ctx.strokeStyle='#dce4eb';ctx.beginPath();ctx.moveTo(left,y(v));ctx.lineTo(right,y(v));ctx.stroke();
 }
 const count=Math.max(1,Math.min(n,Math.floor((right-left)/108)));
 for(let t=0;t<=count;t++){
  const k=Math.round(n*t/count);
  ctx.textAlign=t===0?'left':t===count?'right':'center';ctx.fillText(dates[k],x(k),h-5);
 }
 ctx.strokeStyle='#708094';ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(x(i),10);ctx.lineTo(x(i),bottom);ctx.stroke();ctx.setLineDash([]);
 rows.forEach((r,j)=>{
  ctx.strokeStyle=ctx.fillStyle=colors[j];ctx.lineWidth=1.7;ctx.beginPath();
  r[key].forEach((v,k)=>ctx.lineTo(x(k),y(v)));ctx.stroke();
  ctx.beginPath();ctx.arc(x(i),y(r[key][i]),3.5,0,Math.PI*2);ctx.fill();
 });
 canvas.onpointerdown=canvas.onpointermove=e=>{
  const k=Math.round((e.clientX-canvas.getBoundingClientRect().left-left)/(right-left)*n);
  if(k!==i){seek.value=k;inspect()}
 };
}
function inspect(){
 const i=+seek.value;get('date').textContent=active.dates[i];plot('nav',i);plot('dd',i);
 get('info').replaceChildren(...active.rows.map((r,j)=>{
  const el=document.createElement('div');el.style.color=colors[j];
  el.textContent=r.name+'　净值 '+r.nav[i].toFixed(6)+'　回撤 '+pct(r.dd[i]);return el;
 }));
}
menu.onchange=load;seek.oninput=inspect;window.addEventListener('resize',inspect);load();
</script></html>"""
