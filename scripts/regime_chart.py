"""市场环境策略离线对比，行情、仓位与候选按交易日对齐。"""
import json
from pathlib import Path

from scripts.reversal_compound_chart import _compact


def render(root: Path, data: dict):
    payload = dict(carry=_compact(data['carry']), test=_compact(data['test']),
                   selected=data['selected'])
    days = {row['day']: row for row in data['days']}
    if len(days) != len(data['days']) or set(days) != set(payload['carry']['dates']):
        raise ValueError('市场环境记录和连续账户交易日不一致')
    payload['days'] = [days[d] for d in payload['carry']['dates']]
    payload['carry']['exposure'] = [row['exposure'] for row in payload['days']]
    payload['test']['exposure'] = [p['exposure'] for p in data['test']['opt']['curve']]
    if not set(payload['test']['dates']).issubset(days):
        raise ValueError('独立账户缺少市场环境记录')
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = _PAGE.replace('__DATA__', raw.replace('<', r'\u003c'))
    (root/'市场环境策略对比.html').write_text(html, encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>市场环境策略对比 · 组合研究</title>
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
.bar i{display:block;background:#087968;height:100%}.bar i#target{background:#647992}
#opportunities{border-top:1px solid #d9e2ea;padding-top:12px;margin-top:15px}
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
#signals{display:grid;grid-template-columns:1fr 1fr;gap:4px 15px}
#signals div{display:flex;justify-content:space-between;gap:3px;font-size:12px;color:#52677c}
#signals b{font-weight:580;color:#1b344d}
#list{max-height:216px;overflow:auto}
#list th{position:sticky;top:0}#list td,#list th{font-size:12px;padding:5px 7px}
#leaders,#selected{overflow-wrap:anywhere}#states span{white-space:nowrap}
@media(max-width:390px){#signals{gap:4px 8px}#signals div{flex-wrap:wrap}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>市场环境策略对比</h1><div class="controls">
<button id="carry">2023–2026 连续</button><button id="test">2026 独立</button><button id="jump">年度分解</button></div></div>
<div class="legend"><span class="dot before">原方案 · 机器学习＋大盘过滤</span><span class="dot after">市场环境策略</span></div>
<aside><strong>历史复演</strong>　此前已查看 2026 年的行情和回测表现，策略开发可能受已知结果影响。独立账户仅重置资金和持仓。</aside>
</header>
<section id="account"><div class="row"><h2 id="heading"></h2><small id="basis"></small></div>
<div class="scroll"><table id="totals"><thead><tr><th>方案</th><th>盈利胜率</th><th>复合收益率</th><th>最大回撤</th><th>平均仓位</th><th>平仓笔数</th><th>费用（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p>差值按市场环境策略减原方案计算后四舍五入。比例差为百分点，回撤差为正表示跌幅缩小。胜率只计已平仓交易，净值含交易费用及期末持仓浮盈亏。</p>
</section>
<div class="split">
<section id="charts"><div class="row"><h2>逐日净值</h2><div class="legend"><span class="dot before">原方案</span><span class="dot after">环境策略</span></div></div>
<p>移动指针或拖动滑块查看当天的市场状态、仓位与候选。近 60 日收益包含当日。</p>
<canvas id="nav" aria-label="净值对比"></canvas>
<canvas id="strip" aria-label="逐日市场状态"></canvas><div id="states"></div>
<div id="series"><button data-key="dd">回撤</button><button data-key="recent">近 60 日收益</button><button data-key="daily">当日收益</button></div>
<canvas id="detail" aria-label="回撤"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看交易日"></div>
<output id="info"></output></section>
<section id="daily"><div class="row"><h2>当日决策</h2><div class="controls"><button id="prev" aria-label="上一交易日">‹</button><select id="date" aria-label="交易日"></select><button id="next" aria-label="下一交易日">›</button></div></div>
<div id="regime"><div id="state"></div><p id="strategy"></p></div>
<div id="allocation">
<div class="row"><span>目标仓位</span><strong id="targetPct"></strong></div><div class="bar"><i id="target"></i></div>
<div class="row"><span>收盘实际仓位</span><strong id="actualPct"></strong></div><div class="bar"><i id="actual"></i></div>
</div>
<div id="signals"></div><p id="leaders"></p>
<div id="opportunities"><div class="row"><h3>当日机会候选</h3><small id="count"></small></div>
<div id="list"><table id="candidates"><thead><tr><th>排名</th><th>代码</th><th>行业</th><th id="order">次日计划（元）</th></tr></thead><tbody></tbody></table></div>
<p id="explain"></p>
</div></section></div>
<section id="breakdown"><h2 id="yearTitle"></h2>
<p id="yearNote"></p>
<div id="toggle" class="controls"><button aria-pressed="true">胜率、收益与回撤</button><button aria-pressed="false">平仓与账户权益</button></div>
<div class="scroll"><table id="annual"><thead><tr><th>年份</th><th>方案</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th>平仓数</th><th>期初权益（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p id="chain"></p>
</section>

<section><h2>2026 年冻结参数</h2><p id="selected"></p></section>
<footer>连续账户保留跨年持仓，独立账户从 2026 年空仓起步。候选来自历史模拟，计划金额不代表实际成交。历史回测不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),data=JSON.parse(get('data').textContent),seek=get('seek');
const metrics=['win_rate','account_return','max_dd','capital_utilization','n','fees','end_value'];
const money=v=>v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const percent=v=>v.toFixed(v!==0&&Math.abs(v)<.01?5:2),pct=v=>v==null?'—':percent(100*v)+'%';
const names=['原方案','环境策略'],styles=['before','after'],colors=['#295dba','#067968'];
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
const palette=['#2a6aa4','#087966','#aa5417','#8455ab','#55667e','#a53661','#407846','#766119'];
const tones=new Map([...new Set(data.days.map(d=>d.state))].map((s,i)=>[s,palette[i%palette.length]]));
const two=x=>x==null?'—':x.toFixed(2);
let series='dd',selectedDay=-1;
function load(mode){
 active=data[mode];const single=mode==='test';selectedDay=-1;
 for(const k of ['carry','test'])get(k).setAttribute('aria-pressed',k===mode);
 const {dates,rows}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('heading').textContent=single?'2026 年独立账户':'2023–2026 连续账户';
 get('basis').textContent=single?'两组均以 10 万元空仓起步，未继承上年末持仓和资金。':'两组均以 10 万元空仓起步，跨年不重置。';
 annual(single);
 const body=get('totals').tBodies[0];body.replaceChildren();
 rows.forEach((r,j)=>{
  const tr=body.insertRow();cell(tr,names[j],styles[j]);
  metrics.forEach(k=>cell(tr,fmt(k,r.summary[k])));
 });
 const tr=body.insertRow();cell(tr,'差值');metrics.forEach(k=>diff(cell(tr),k,rows[0].summary[k],rows[1].summary[k]));
 get('order').hidden=single;
 get('explain').textContent=single?'此处仅显示同日市场候选。收盘仓位取自独立账户，不展示连续账户的买入计划。':
   '计划金额按当日收盘信号确定，用于次日模拟买入。“未计划”表示未安排买入。';
 get('date').replaceChildren(...dates.map((day,i)=>new Option(day,i)));
 get('states').replaceChildren();
 for(const state of new Set(dates.map(day=>byDate.get(day).state))){
  el(get('states'),'span',state,'dot').style.color=tones.get(state);
 }
 seek.max=dates.length-1;seek.value=seek.max;inspect();
}
function strip(i){
 const canvas=get('strip'),ctx=canvas.getContext('2d'),w=canvas.clientWidth,h=21,pad=59,end=w-10;
 const scale=window.devicePixelRatio||1,dates=active.dates,n=dates.length;
 canvas.width=Math.round(w*scale);canvas.height=Math.round(h*scale);canvas.style.height=h+'px';
 ctx.scale(scale,scale);
 const width=(end-pad)/Math.max(n-1,1),x=j=>pad+width*j;
 ctx.fillStyle='#52677c';ctx.font='11px sans-serif';ctx.fillText('市场状态',5,14);
 dates.forEach((day,j)=>{
  ctx.fillStyle=tones.get(byDate.get(day).state);
  const left=Math.max(pad,x(j)-width/2),right=Math.min(end,x(j)+width/2);
  ctx.fillRect(left,4,Math.max(1/scale,right-left),13);
 });
 ctx.fillStyle='#152c43';ctx.fillRect(x(i)-1,0,2,h);
 canvas.onpointerdown=canvas.onpointermove=e=>move(Math.round((e.clientX-canvas.getBoundingClientRect().left-pad)/width));
}
function decision(i){
 const d=byDate.get(active.dates[i]),single=active===data.test;
 get('date').value=i;get('prev').disabled=i===0;get('next').disabled=i===active.dates.length-1;
 get('regime').style.setProperty('--tone',tones.get(d.state));
 get('state').textContent=d.state;
 get('strategy').textContent=d.style+(d.period>0?'　·　持有 '+d.period+' 日':'');
 for(const [k,v] of [['target',d.target/100],['actual',active.exposure[i]]]){
  get(k+'Pct').textContent=pct(v);
  get(k).style.width=Math.max(0,Math.min(100,100*v))+'%';
 }
 const signals=[['指数',two(d.index)],['60 日均线',two(d.ma60)],['上涨占比',pct(d.breadth)],['成交额倍数',two(d.turnover)],
  ['涨停数',d.limit_up],['跌停数',d.limit_down],['资金流',pct(d.flow)],['行业集中度',pct(d.concentration)]];
 get('signals').replaceChildren();
 for(const [title,value] of signals){
  const line=el(get('signals'),'div','');el(line,'span',title);el(line,'b',value??'—');
 }
 get('leaders').textContent='净流入领先行业　'+(d.leaders.join('、')||'—');
 get('count').textContent=d.candidates.length+' 只';
 const body=get('candidates').tBodies[0];body.replaceChildren();get('list').scrollTop=0;
 if(!d.candidates.length)cell(body.insertRow(),'当日无候选').colSpan=single?3:4;
 d.candidates.forEach((c,j)=>{
  const row=body.insertRow();cell(row,j+1);cell(row,c.code);cell(row,c.industry||'未分类');
  if(!single)cell(row,c.amount>0?money(c.amount):'未计划',c.amount>0?'after':'');
 });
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
 chart('detail',active.dates,active.rows.map(r=>r[series]),i,seek,inspect);
 strip(i);if(i!==selectedDay){decision(i);selectedDay=i}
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

get('selected').textContent=data.selected;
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
