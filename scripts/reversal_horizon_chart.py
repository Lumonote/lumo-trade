"""强势反转持有期与买卖时点的离线对照。"""
import json
from pathlib import Path


def render(root: Path, cases: list):
    data = []
    for case in cases:
        dates = case['rows'][0]['dates']
        rows = []
        for row in case['rows']:
            if row['dates'] != dates or len(row['nav']) != len(dates):
                raise ValueError('情景内净值日期不一致')
            rows.append({k: row[k] for k in ('name', 'period', 'n', 'nav', 'account_return',
                                             'win_rate', 'max_dd', 'buy', 'sell')})
        data.append(dict(label=case['label'], dates=dates, rows=rows,
                         annual=dates != cases[0]['rows'][0]['dates'],
                         risk=case['risk_period'], fee=case['fee']))
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = _PAGE.replace('__DATA__', payload.replace('<', r'\u003c'))
    (root/'持有期对比.html').write_text(html, encoding='utf-8')


_PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>强势反转 · 持有期对比</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f6f8;color:#182d43;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1216px;margin:auto;padding:30px 24px}header{border-top:4px solid #173955;padding-top:14px}
.row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:space-between}
h1{font-size:clamp(22px,3vw,32px);letter-spacing:-.03em;margin:10px 0}h2{margin:0;font-size:17px}
p,footer{font-size:13px;color:#52677c;margin:6px 0}
section{min-width:0;margin-top:15px;padding:18px;background:white;border:1px solid #d9e2ea;border-radius:12px}
aside{font-size:13px;padding:9px 14px;background:#fff5e4;color:#77440c;border-left:3px solid #d59427;margin-top:10px}
select,button{font:inherit;color:inherit;background:white;cursor:pointer}
select{max-width:100%;border:1px solid #becddc;border-radius:6px;padding:6px 10px}
button{border:none;padding:5px 7px;border-radius:5px}button:hover,button:focus-visible{outline:2px solid #3369bc;outline-offset:-2px}
#tops,.split{display:grid;gap:14px;grid-template-columns:repeat(3,1fr)}#tops{margin-top:14px}
#tops button{text-align:left;padding:12px 16px;border:1px solid #d9e2ea;border-radius:10px}
#tops strong{display:block;font-size:22px;color:#097668}small{color:#536b80;font-size:12px}
.split{grid-template-columns:1fr 1fr}table{width:100%;border-collapse:collapse;text-align:right;white-space:nowrap}
td,th{padding:6px 9px;border-bottom:1px solid #e5ebf1}th{font-size:13px;color:#516b80;font-weight:550;background:#f3f6fa}
td:first-child,th:first-child{text-align:left}th button,td button{background:none;padding:0}
#heat{table-layout:fixed;text-align:center;border-collapse:separate;border-spacing:3px;margin:12px 0}
#heat td,#heat th{padding:0;border:none}#heat th{background:white;font-size:12px}#heat th:first-child{width:48px}
#heat button{width:100%;font-weight:580;padding:9px 0}#heat [aria-pressed=true]{outline:3px solid #144fa6;outline-offset:-3px}
.six{background:#fff2d8}.six td:first-child{color:#844b00;font-weight:bold}.current{background:#eaf3ff}
canvas{width:100%;display:block;cursor:crosshair;touch-action:pan-y}input{flex:1;accent-color:#295dba}
output{display:block;color:#245299;font-weight:600;padding:6px 0}
.scroll{overflow:auto;margin-top:10px;max-height:580px}.scroll thead th{position:sticky;top:0}footer{margin-top:12px}
@media(max-width:990px){.split{grid-template-columns:1fr;gap:0}}
@media(max-width:680px){main{padding:14px 8px}section{padding:12px 8px}td,th{font-size:12px;padding:6px 5px}
#tops{gap:4px}#tops button{padding:7px 5px;font-size:12px}#tops strong{font-size:17px}#tops small{font-size:11px}
#heat{border-spacing:2px}#heat th:first-child{width:34px}#heat th{white-space:normal;font-size:11px}
#heat button{font-size:12px}#scenario{width:100%}#heat td:first-child{font-size:11px}}
</style><main>
<header><div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>强势反转 · 持有期对比</h1><select id="scenario" aria-label="回测情景"></select></div>
<p>持有 2 至 10 日，交叉比较四种买卖时点。每组以 10 万元起步，最多持有 5 只。D 为信号次日的买入日，计划在买入后第 N 个交易日卖出，遇跌停或停牌顺延。</p>
<p id="policy"></p>
<aside><strong>样本限制</strong>　主对照 485 个交易日中，367 日按申万二级重建行业，207 日以当日可用概念补齐热点，99 日严格核对价格后有效股票不足 4,000 只。多次使用同一段历史筛选参数，存在过拟合风险。</aside></header>
<div id="tops"></div>
<div class="split"><section><div class="row"><h2>持有期与买卖时点</h2><select id="metric" aria-label="热图指标">
<option value="account_return">累计收益率</option><option value="win_rate">盈利胜率</option><option value="max_dd">最大回撤</option></select></div>
<table id="heat"></table><p>同一情景内，绿色越深代表该指标越好。回撤为负值，越接近零越好。点击数值查看净值，蓝框标出所选组合。</p></section>
<section id="plot"><div class="row"><h2 id="chosen"></h2><small id="rank"></small></div>
<p id="stats"></p><canvas id="nav" aria-label="日终净值"></canvas><canvas id="dd" aria-label="日终回撤"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="检查交易日"></div>
<output id="info"></output><p>滑动或移动指针逐日检查。切换情景会保留所选持有期和时点。</p></section></div>
<section><h2>6 日持有期的稳健性</h2><p id="explain"></p><div class="scroll"><table id="stability"></table></div></section>
<section><h2>改变回测起点</h2><p id="sensitivity"></p><div class="scroll"><table id="windows"></table></div></section>
<section><h2>全部组合明细</h2><p>默认按扣费后累计收益率从高到低排列。点击列名排序，点击买卖时点查看曲线。胜率仅计已平仓交易，净值包含期末持仓浮盈亏。</p>
<div class="scroll"><table id="all"></table></div></section>
<footer>年度情景各自空仓起步，不能直接拼接为两年连续账户。历史模拟无法保证未来收益。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),cases=JSON.parse(get('data').textContent);
const pct=v=>v==null?'—':(v*100).toFixed(2)+'%',title=r=>r.period+' 日 · '+r.name;
const menu=get('scenario'),metric=get('metric'),seek=get('seek');
const keys=['account_return','win_rate','max_dd'],columns=['累计收益率','盈利胜率','最大回撤'];
let active,chosen,dd,sort='account_return',dir=-1;
function button(label,fn){
 const b=document.createElement('button');b.textContent=label;b.onclick=fn;return b;
}
function header(id,labels){
 const t=get(id);t.replaceChildren();const h=t.createTHead().insertRow();
 labels.forEach(v=>{const th=document.createElement('th');th.append(v);h.append(th)});
 return t.createTBody();
}
function ranked(rows,key,sign=-1){
 return [...rows].sort((a,b)=>a[key]==null?Number(b[key]!=null):b[key]==null?-1:
 sign*(typeof a[key]==='string'?a[key].localeCompare(b[key]):a[key]-b[key]));
}
const rank=(c,r)=>c.rows.filter(a=>a.account_return>r.account_return).length+1;
const same=(r,t)=>r.buy===t.buy&&r.sell===t.sell;
function grid(){
 const key=metric.value,values=active.rows.map(r=>r[key]).filter(Number.isFinite);
 const lo=Math.min(...values),hi=Math.max(...values);
 const body=header('heat',['天数',...active.rows.slice(0,4).map(r=>r.name)]);
 let tr;
 active.rows.forEach((r,i)=>{
  if(i%4===0){tr=body.insertRow();tr.insertCell().textContent=r.period+' 日';if(r.period===6)tr.className='six'}
  const b=button(pct(r[key]),()=>choose(r,true));
  b.title=title(r)+'　'+keys.map((k,j)=>columns[j]+' '+pct(r[k])).join('　');
  b.setAttribute('aria-pressed',r===chosen);
  if(r[key]!=null){
   const w=(r[key]-lo)/(hi-lo||1);b.style.background='hsl(164 49% '+(97-61*w-(w>.8?13:0))+'%)';
   if(w>.8)b.style.color='white';
  }
  tr.insertCell().append(b);
 });
}
function details(){
 const names=['period','name',...keys,'n'];
 const body=header('all',['天数','买卖时点',...columns,'平仓数'].map((v,i)=>{
  const key=names[i];return button(v+(sort===key?(dir<0?' ↓':' ↑'):''),()=>{
   dir=sort===key?-dir:-1;sort=key;details();
  });
 }));
 for(const r of ranked(active.rows,sort,dir)){
  const tr=body.insertRow();tr.className=r===chosen?'current':r.period===6?'six':'';
  tr.insertCell().textContent=r.period;tr.insertCell().append(button(r.name,()=>choose(r,true)));
  keys.forEach(k=>tr.insertCell().textContent=pct(r[k]));tr.insertCell().textContent=r.n;
 }
}
function stability(){
 const short=cases.filter(c=>c.annual).sort((a,b)=>a.dates[0].localeCompare(b.dates[0]));
 const at=(c,n)=>c.rows.find(r=>r.period===n&&same(r,chosen));
 const profits=short.map(c=>at(c,6).account_return);
 get('explain').textContent='固定为 6 日、'+chosen.name+'，比较各情景内的收益排名及同一时点的其他持有期。点击情景切换至对应的 6 日曲线。';
 get('sensitivity').textContent='每月空仓起步，运行 12 个月，共 '+short.length+' 个重叠窗口。6 日'+chosen.name+
  '有 '+profits.filter(v=>v>0).length+' 次盈利、'+short.filter(c=>rank(c,at(c,6))===1).length+
  ' 次收益第一，最低收益 '+pct(Math.min(...profits))+'，最高收益 '+pct(Math.max(...profits))+'。';
 for(const [id,group] of [['stability',cases.filter(c=>!c.annual)],['windows',short]]){
  const body=header(id,['情景','收益排名','5 日收益','6 日收益','7 日收益','10 日收益','6 日胜率','6 日最大回撤']);
  for(const c of group){
   const tr=body.insertRow(),r=at(c,6);
   if(active===c)tr.className='current';
   tr.insertCell().append(button(c.label,()=>{menu.value=cases.indexOf(c);load(6);get('plot').scrollIntoView({block:'nearest'})}));
   tr.insertCell().textContent=rank(c,r)+' / '+c.rows.length;
   for(const v of [at(c,5).account_return,r.account_return,at(c,7).account_return,at(c,10).account_return,r.win_rate,r.max_dd])tr.insertCell().textContent=pct(v);
  }
 }
}
function load(period){
 active=cases[+menu.value];const {rows,dates}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('policy').textContent=(active.risk?'风险预算固定按 '+active.risk+' 日波动估算':'风险预算按各自的持有天数估算')+
  '，往返费率 '+active.fee.toFixed(2)+'%，另计单边滑点 0.05%。收益按日终账户净值计算，最大回撤以收盘为准。';
 get('tops').replaceChildren(...keys.map((k,j)=>{
  const r=ranked(rows,k)[0],b=button(['最高累计收益率','最高盈利胜率','最小回撤幅度'][j],()=>{metric.value=k;choose(r,true)});
  const v=document.createElement('strong'),s=document.createElement('small');v.textContent=pct(r[k]);
  const ties=rows.filter(t=>t[k]===r[k]).length;
  s.textContent=r[k]==null?'无有效样本':title(r)+(ties>1?' 等 '+ties+' 组':'');b.append(v,s);return b;
 }));
 seek.max=dates.length-1;seek.value=seek.max;
 choose(rows.find(r=>chosen&&same(r,chosen)&&r.period===(period||chosen.period))||ranked(rows,'account_return')[0]);
}
function choose(r,scroll){
 chosen=r;let high=1;dd=r.nav.map(v=>{high=Math.max(high,v);return v/high-1});
 get('chosen').textContent=title(r);get('rank').textContent='收益排名 '+rank(active,r)+' / '+active.rows.length;
 get('stats').textContent=keys.map((k,j)=>columns[j]+' '+pct(r[k])).join('　')+'　平仓 '+r.n+' 笔';
 grid();stability();details();inspect();
 if(scroll)get('plot').scrollIntoView({block:'nearest'});
}
function graph(id,values,i){
 const el=get(id),ctx=el.getContext('2d'),w=el.clientWidth,h=id==='nav'?190:125;
 const ratio=window.devicePixelRatio||1,pad=56,end=w-9,bottom=h-24;
 el.width=Math.round(w*ratio);el.height=Math.round(h*ratio);el.style.height=h+'px';
 ctx.scale(ratio,ratio);ctx.font='11px sans-serif';
 const base=id==='nav'?1:0,lo=Math.min(base,...values),hi=Math.max(base,...values),n=values.length-1;
 const x=k=>pad+(end-pad)*k/(n||1),y=v=>14+(hi-v)*(bottom-14)/(hi-lo||1);
 ctx.textAlign='right';ctx.fillStyle='#52677c';
 for(let k=0;k<=(hi===lo?0:3);k++){
  const v=hi-(hi-lo)*k/3;
  ctx.fillText(id==='nav'?v.toFixed(3):pct(v),50,y(v)+4);
  ctx.strokeStyle='#dce4eb';ctx.beginPath();ctx.moveTo(pad,y(v));ctx.lineTo(end,y(v));ctx.stroke();
 }
 const ticks=Math.max(1,Math.min(n,Math.floor((end-pad)/108)));
 for(let k=0;k<=ticks;k++){
  const j=Math.round(n*k/ticks);ctx.textAlign=!k?'left':k===ticks?'right':'center';
  ctx.fillText(active.dates[j],x(j),h-5);
 }
 ctx.strokeStyle='#8090a1';ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(x(i),10);ctx.lineTo(x(i),bottom);ctx.stroke();ctx.setLineDash([]);
 ctx.strokeStyle=ctx.fillStyle=id==='nav'?'#295dba':'#b65213';ctx.lineWidth=1.6;ctx.beginPath();
 values.forEach((v,k)=>ctx.lineTo(x(k),y(v)));ctx.stroke();
 ctx.beginPath();ctx.arc(x(i),y(values[i]),3.5,0,Math.PI*2);ctx.fill();
 el.onpointerdown=el.onpointermove=e=>{
  seek.value=Math.round((e.clientX-el.getBoundingClientRect().left-pad)/(end-pad)*n);
  if(+seek.value!==i)inspect();
 };
}
function inspect(){
 const i=+seek.value;get('day').textContent=active.dates[i];graph('nav',chosen.nav,i);graph('dd',dd,i);
 get('info').textContent='净值 '+chosen.nav[i].toFixed(6)+'　回撤 '+pct(dd[i]);
}
cases.forEach((c,i)=>menu.add(new Option(c.label,i)));
menu.onchange=()=>load();metric.onchange=grid;seek.oninput=inspect;window.addEventListener('resize',inspect);load();
</script></html>"""
