"""跨周期组合对比。每年分别展示同一交易日历下的独立账户。"""
import json
from pathlib import Path


_METRICS = ('win_rate', 'account_return', 'max_dd', 'capital_utilization', 'n', 'end_value')


def render(root: Path, rows: list, names: dict):
    years = {}
    for row in rows:
        report = row['report']
        dates = [point['day'] for point in report['curve']]
        key = str(row['year'])
        year = years.setdefault(key, dict(source=row['source'], dates=dates, plans={}))
        if not dates or year['dates'] != dates or year['source'] != row['source']:
            raise ValueError(f'{key} 年方案交易日期或来源不一致')
        if row['plan'] in year['plans']:
            raise ValueError(f"{key} 年存在重复方案 {row['plan']}")
        year['plans'][row['plan']] = dict(
            train_end=row['train_end'], params=row['params'],
            summary={k: report['summary'][k] for k in _METRICS},
            nav=[p['nav'] for p in report['curve']], dd=[p['dd'] for p in report['curve']])
    if 'base' not in names or len(names) < 2 or not years:
        raise ValueError('需要基准、比较方案和年度数据')
    if any(y['plans'].keys() != names.keys() for y in years.values()):
        raise ValueError('年度方案列表不完整')
    payload = json.dumps(dict(names=names, years=years), ensure_ascii=False, allow_nan=False,
                         separators=(',', ':')).replace('<', r'\u003c')
    (root/'跨周期组合对比.html').write_text(_PAGE.replace('__DATA__', payload), encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>跨周期组合对比 · 年度独立账户</title>
<style>
*{box-sizing:border-box}body{background:#f4f6f8;color:#182d43;margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1230px;padding:28px 24px;margin:auto}header{border-top:4px solid #173955;padding-top:12px}
h1{font-size:clamp(23px,3vw,32px);letter-spacing:-.03em;margin:8px 0}h2{margin:0;font-size:17px}
.row,.legend{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.split{display:grid;grid-template-columns:minmax(430px,43fr) 57fr;gap:14px}
section{min-width:0;background:white;border:1px solid #d9e2ea;border-radius:12px;padding:16px 18px;margin-top:15px}
aside{background:#fff5e4;border-left:3px solid #d59427;padding:10px 15px;font-size:13px;color:#77440c;margin:9px 0}
p,footer{font-size:13px;color:#52677c;margin:6px 0}footer{margin-top:12px}
select,button{background:white;color:#203f63;font:inherit;max-width:100%;padding:6px 9px;border:1px solid #becddc;border-radius:6px;cursor:pointer}
button{color:#2458ab;padding:3px 8px;font-weight:600;font-size:13px}
button:hover,button[aria-pressed=true]{border-color:#295dba;background:#eaf3ff}
.scroll{overflow:auto;margin:10px 0}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}
td,th{padding:8px 9px;border-bottom:1px solid #e5ebf1}th{background:#f3f6fa;color:#50667b;font-size:13px;font-weight:560}
td:first-child,th:first-child{text-align:left}#totals td{padding:9px 6px;font-weight:570}
.before,.after{font-weight:630}.before{color:#295dba}.after{color:#067968}
.dot:before{display:inline-block;content:'';border-radius:50%;background:currentColor;width:9px;height:9px;margin-right:6px}
.legend{font-size:13px;gap:18px}.up{color:#06745e}.down{color:#a74620}
tr.active{background:#f0f6ff}#annual td{padding:7px 9px;line-height:1.8}
#annual span,#annual small{display:block}small{color:#52677c}#annual td:first-child{vertical-align:middle}
#config{padding-top:6px;border-top:1px solid #e5ebf1}#config strong{margin-right:7px}
canvas{display:block;width:100%;touch-action:pan-y;cursor:crosshair}
output{display:flex;gap:6px 16px;flex-wrap:wrap;padding:8px 10px;border-radius:6px;background:#f4f7fa;margin-top:6px;font-size:13px}
input{accent-color:#295dba;min-width:70px;flex:1}time{font-weight:600}
#source{color:#284c6b}#explain{color:#214562;font-weight:560}.switch{display:none}
@media(max-width:1000px){.split{grid-template-columns:1fr;gap:0}}
@media(max-width:720px){main{padding:13px 8px}section{padding:12px 10px}td,th,#totals td,#annual td{padding:7px 4px;font-size:12px}
button{padding:3px 5px;font-size:12px}.controls,select{width:100%}
output{font-size:12px;gap:4px;padding:8px}output span{width:100%}.legend{font-size:12px;gap:6px 12px}.dot:before{margin-right:4px}
#annual td:first-child,#annual th:first-child,#alternatives td:first-child,#alternatives th:first-child{background:#f6f8fa;position:sticky;left:0}
#alternatives button,#alternatives td:first-child{white-space:normal;min-width:82px;max-width:116px}
.switch{display:flex;gap:6px;margin-top:10px}.switch button{flex:1}
table.compare:not(.more) tr>:nth-last-child(-n+3),table.compare.more tr>:nth-last-child(n+4):nth-last-child(-n+6){display:none}
#totals td,#totals th{padding:8px 2px}#totals td:first-child{white-space:normal}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>跨周期组合对比</h1><div class="row controls">
<select id="year" aria-label="测试年度"></select><select id="plan" aria-label="比较方案"></select></div></div>
<aside><strong>2026 年是最近一次“下一年”历史复演，结果已看过。2027 年暂无行情。</strong> 各年均以 10 万元空仓起步，独立运行，不能拼接净值或将年度收益连乘。</aside>
<p id="source">2023–2024 年使用资金分项数据，2025–2026 年使用东财数据。两段数据口径不同，请分别比较。</p>
</header>
<div class="split"><section id="account"><div class="row"><h2 id="heading">年度账户</h2><small id="training"></small></div>
<p id="explain"></p>
<div class="scroll"><table id="totals"><thead><tr><th>指标</th><th class="before">基准</th><th class="after">所选方案</th><th>差值</th></tr></thead><tbody></tbody></table></div>
<p>差值按所选方案减基准计算，先相减再四舍五入。比例差为百分点，回撤差为正表示跌幅缩小。笔数和金额使用原单位。没有平仓时，胜率及其差值显示为“—”。</p>
<div id="config"></div>
</section>
<section><div class="row"><h2>每日净值与回撤</h2><div class="legend"><span class="dot before">基准</span><span class="dot after">所选方案</span></div></div>
<p>移动指针或拖动滑块查看同一天的净值与回撤。</p>
<canvas id="nav" aria-label="净值对比"></canvas><canvas id="dd" aria-label="回撤对比"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看交易日"></div>
<output id="info"></output></section></div>
<section><div class="row"><h2>分年度对照</h2><strong id="pair"></strong></div>
<p>点击年份切换上方账户与曲线。差值的绿色表示改善，橙色表示退步。仓位和笔数只显示变化幅度。</p>
<div class="scroll"><table id="annual" class="compare"><thead></thead><tbody></tbody></table></div>
</section>
<section><div class="row"><h2 id="altTitle"></h2><small>点击方案名查看该方案与基准的对照</small></div>
<div class="scroll"><table id="alternatives" class="compare"><thead></thead><tbody></tbody></table></div>
</section>
<footer>每个账户最多持有 5 只。D 为信号次日的买入日，收盘买入，D+10 收盘到期卖出。胜率仅计已平仓交易，期末资金按含持仓的账户权益计算。历史演练不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),{names,years}=JSON.parse(get('data').textContent);
const year=get('year'),plan=get('plan'),seek=get('seek'),colors=['#295dba','#067968'];
const metrics=['win_rate','account_return','max_dd','capital_utilization','n','end_value'];
const labels=['盈利胜率','收益率','最大回撤','平均仓位','平仓笔数','期末资金（元）'];
const percentNumber=x=>x.toFixed(x!==0&&Math.abs(x)<.01?5:2);
const pct=v=>v==null?'—':percentNumber(v*100)+'%';
const money=v=>v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const format=(i,v)=>v==null?'—':i<4?pct(v):i===4?String(v):money(v);
const dates=Object.keys(years).sort(),alternatives=Object.keys(names).filter(k=>k!=='base');
let active,lines;
function el(parent,tag,text,cls=''){
 const child=document.createElement(tag);child.textContent=text;child.className=cls;parent.append(child);return child;
}
function cell(tr,text='',cls=''){return el(tr,'td',text,cls)}
function diff(target,i,a,b){
 if(a==null||b==null){target.textContent='—';return}
 const raw=(b-a)*(i<4?100:1),d=Math.abs(raw)<(i<4 ? .000005 : .005)?0:raw;
 target.textContent=(d>0?'+':'')+(i===4?String(d):i===5?money(d):percentNumber(d));
 if(i!==3&&i!==4)target.className=d>0?'up':d<0?'down':'';
}
function button(td,text,selected,click){
 const b=el(td,'button',text);b.setAttribute('aria-pressed',selected);
 b.onclick=()=>{click();load();get('account').scrollIntoView({block:'start'})};
}
function summary(){
 const [a,b]=lines;
 get('dates').textContent=active.dates[0]+' 至 '+active.dates.at(-1)+'　·　'+active.dates.length+' 个交易日';
 get('heading').textContent=year.value+' 年 · '+active.source;
 get('training').textContent=b.train_end?'训练截至 '+b.train_end:'';
 get('explain').textContent='基准为'+names.base+'，所选方案为'+names[plan.value]+'。';
 const body=get('totals').tBodies[0];body.replaceChildren();
 metrics.forEach((k,i)=>{
  const tr=body.insertRow(),x=a.summary[k],y=b.summary[k];
  cell(tr,labels[i]);cell(tr,format(i,x));cell(tr,format(i,y));diff(cell(tr),i,x,y);
 });
 get('config').replaceChildren();
 lines.forEach((s,i)=>{
  const p=el(get('config'),'p','');el(p,'strong',i?'所选方案':'基准',i?'after':'before');
  p.append(s.params||names[i?plan.value:'base']);
 });
}
function annual(){
 get('pair').textContent=names[plan.value]+' 与基准';
 const body=get('annual').tBodies[0];body.replaceChildren();
 for(const y of dates){
  const {plans,source}=years[y],a=plans.base.summary,b=plans[plan.value].summary;
  const tr=body.insertRow(),selected=y===year.value,start=cell(tr);
  if(selected)tr.className='active';
  button(start,y+' 年',selected,()=>{year.value=y});el(start,'small',source);
  const kind=cell(tr);el(kind,'span','基准','before');el(kind,'span','所选方案','after');el(kind,'span','差值');
  metrics.forEach((k,i)=>{
   const c=cell(tr);el(c,'span',format(i,a[k]));el(c,'span',format(i,b[k]));diff(el(c,'span',''),i,a[k],b[k]);
  });
 }
}
function allPlans(){
 get('altTitle').textContent=year.value+' 年 · 各方案表现';
 const body=get('alternatives').tBodies[0];body.replaceChildren();
 for(const k of ['base',...alternatives]){
  const tr=body.insertRow(),s=active.plans[k].summary;
  if(k===plan.value)tr.className='active';
  if(k==='base')cell(tr,names[k],'before');
  else button(cell(tr),names[k],k===plan.value,()=>{plan.value=k});
  metrics.forEach((m,i)=>cell(tr,format(i,s[m])));
 }
}
function load(){
 active=years[year.value];lines=[active.plans.base,active.plans[plan.value]];
 summary();annual();allPlans();seek.max=active.dates.length-1;seek.value=seek.max;inspect();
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
  ctx.fillText(k&&k!==ticks&&w<420?dates[j].slice(5):dates[j],x(j),h-5);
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
 const i=+seek.value;get('day').textContent=active.dates[i];
 for(const k of ['nav','dd'])chart(k,active.dates,lines.map(r=>r[k]),i,seek,inspect);
 get('info').replaceChildren();
 lines.forEach((r,j)=>el(get('info'),'span',(j?'所选方案':'基准')+'　净值 '+r.nav[i].toFixed(6)+'　回撤 '+pct(r.dd[i]),j?'dot after':'dot before'));
}
for(const y of dates)year.add(new Option(y+' 年 · '+years[y].source,y));
for(const k of alternatives)plan.add(new Option(names[k],k));
year.value=years['2026']?'2026':dates.at(-1);
plan.value=alternatives.includes('rolling')?'rolling':alternatives[0];
for(const id of ['annual','alternatives']){
 const table=get(id),tr=table.tHead.insertRow();
 for(const header of (id==='annual'?['年度','口径']:['方案']).concat(labels))el(tr,'th',header);
 const controls=document.createElement('div');controls.className='switch';table.parentElement.before(controls);
 ['胜率、收益与回撤','仓位、笔数与资金'].forEach((name,i)=>{
  const b=el(controls,'button',name);b.setAttribute('aria-pressed',i===0);
  b.onclick=()=>{
   table.classList.toggle('more',i===1);
   for(const item of controls.children)item.setAttribute('aria-pressed',b===item);
  };
 });
}
year.onchange=plan.onchange=load;seek.oninput=inspect;window.addEventListener('resize',inspect);load();
</script></html>"""
