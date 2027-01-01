"""策略轮换和原方案的账户对照，图表数据内嵌，离线打开即可。"""
import json
from pathlib import Path

from scripts.reversal_compound_chart import _compact


def render(root: Path, data: dict, *, market: dict | None = None):
    payload = dict(label=data['label'], selected=data['selected'],
                   carry=_compact(data['carry']), test=_compact(data['test']))
    if market is not None:
        filtered = market['cases']['大盘过滤']
        for key in ('carry', 'test'):
            pair = _compact(dict(base=data[key]['base'], opt=filtered[key]))
            payload[key]['market'] = pair['rows'][1]
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = _PAGE.replace('__DATA__', raw.replace('<', r'\u003c'))
    (root/'策略滚动对比.html').write_text(html, encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>策略滚动对比 · 逐季选择与年度验证</title>
<style>
*{box-sizing:border-box}body{background:#f4f6f8;color:#182d43;margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1270px;padding:28px 24px;margin:auto}header{border-top:4px solid #173955;padding-top:12px}
h1{font-size:clamp(23px,3vw,32px);letter-spacing:-.03em;margin:8px 0}h2{margin:0;font-size:17px}
.row,.legend{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.split{display:grid;grid-template-columns:minmax(420px,43fr) 57fr;gap:14px}
section{min-width:0;background:white;border:1px solid #d9e2ea;border-radius:12px;padding:16px 18px;margin-top:15px}
aside{background:#fff5e4;border-left:3px solid #d59427;padding:10px 15px;font-size:13px;color:#77440c;margin:9px 0}
p,footer{font-size:13px;color:#52677c;margin:6px 0}footer{margin-top:12px}
button{background:white;color:#2458ab;font:inherit;max-width:100%;padding:5px 10px;border:1px solid #becddc;border-radius:6px;cursor:pointer}
button:hover,button[aria-pressed=true]{border-color:#295dba;background:#eaf3ff}
.scroll{overflow:auto;margin:10px 0}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}
td,th{padding:8px;border-bottom:1px solid #e5ebf1}th{background:#f3f6fa;color:#50667b;font-size:13px;font-weight:560}
td:first-child,th:first-child{text-align:left}#totals td{padding:9px 6px;font-weight:570}
.before,.after{font-weight:630}.before{color:#295dba}.after{color:#067968}
.dot:before{display:inline-block;content:'';border-radius:50%;background:currentColor;width:9px;height:9px;margin-right:6px}
.legend{font-size:13px;gap:18px}.up{color:#06745e}.down{color:#a74620}
#annual tr.active{background:#f0f6ff}#annual td{padding:7px 9px;line-height:1.8}
#annual span,#annual small{display:block}small{color:#52677c}#annual td:first-child{vertical-align:middle}
canvas{display:block;width:100%;touch-action:pan-y;cursor:crosshair}
output{display:grid;gap:3px;padding:8px 10px;border-radius:6px;background:#f4f7fa;margin-top:6px;font-size:13px}
#info div{display:flex;gap:4px 14px;flex-wrap:wrap}#info span{white-space:nowrap}
input{accent-color:#295dba;min-width:70px;flex:1}time{font-weight:600}#toggle{display:none}
@media(max-width:1000px){.split{grid-template-columns:1fr;gap:0}}
@media(max-width:720px){main{padding:13px 8px}section{padding:12px 10px}td,th,#totals td,#annual td{padding:7px 4px;font-size:12px}
button{padding:4px 6px;font-size:12px}.controls{width:100%;gap:5px}.controls button{flex:auto}
#info div{display:grid;grid-template-columns:1fr 1fr;gap:0 4px}#info div span:first-child{grid-column:1 / -1}
output{font-size:12px;gap:4px;padding:8px}.legend{font-size:12px;gap:6px 12px}.dot:before{margin-right:4px}
#annual td:first-child,#annual th:first-child{background:#f6f8fa;position:sticky;left:0}
#toggle{display:flex}
#annual:not(.amounts) tr>:nth-child(n+6),#annual.amounts tr>:nth-child(n+3):nth-child(-n+5){display:none}
#annual td,#annual th{padding:6px 2px}
#totals td,#totals th{padding:8px 2px}#totals td:first-child{white-space:normal}}

#choice{border-left:3px solid #087768;padding:6px 12px;background:#eff8f7;color:#174c46;overflow-wrap:anywhere}
#rules{color:#284c6b;overflow-wrap:anywhere}
#series{display:flex;gap:6px;margin:4px 0}
#series button{font-size:12px;padding:3px 8px}
#comparison:not([hidden]){display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px}
#comparison button[aria-pressed=true]{background:#ecf7f5;color:#076859;border-color:#087768}
#comparison button{font-size:13px}
@media(max-width:720px){#series button{flex:1}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>策略滚动对比</h1><div class="row controls">
<button id="carry">逐季滚动</button><button id="test">2026 独立</button><button id="jump">年度分解</button></div></div>
<p id="rules"></p>
<p id="choice"><strong>2026 年冻结配置</strong>　<span id="selected"></span></p>
<div id="comparison" hidden><strong>对比版本</strong><button id="locked">原锁定版</button><button id="filtered">额外大盘过滤</button></div>
<aside id="regularNote"><strong>开发验证</strong>　项目此前已查看 2026 年的历史表现。冻结配置和独立起算可以复核规则，仍可能受反复选参影响，尚未经过全新样本验证。</aside>
<aside id="marketNote" hidden><strong>事后对照</strong>　查看 2026 年结果后才加入大盘过滤。沪深 300 低于 60 日均线时，暂停新买，已有持仓仍到期卖出。过滤只作用于新策略，原方案保持不变。该规则尚未前瞻验证。</aside>
</header>
<div class="split"><section id="account"><h2 id="heading"></h2><p id="basis"></p>
<div class="scroll"><table id="totals"><thead><tr><th>指标</th><th class="before">原方案</th><th class="after" id="column"></th><th>差值</th></tr></thead><tbody></tbody></table></div>
<p>原方案持有 10 个交易日，观察期 120 个交易日。复合收益率按每日账户净值计算，包含交易费用和持仓浮盈亏。盈利胜率只计已平仓交易。</p>
<p>差值按新策略减原方案计算后四舍五入。比例差为百分点，回撤差为正表示跌幅缩小。金额和笔数使用原单位。</p>
</section><section id="charts"><div class="row"><h2>逐日净值</h2><div class="legend"><span class="dot before">原方案</span><span class="dot after" id="legend"></span></div></div>
<p>移动指针或拖动滑块逐日查看。近 60 日收益包含当日，交易日不足时显示为“—”。</p>
<canvas id="nav" aria-label="净值对比"></canvas>
<div id="series"><button data-key="dd">回撤</button><button data-key="daily">当日收益</button><button data-key="recent">近 60 日收益</button></div>
<canvas id="detail" aria-label="回撤"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看交易日"></div>
<output id="info"></output></section></div>
<section id="breakdown"><h2 id="yearTitle"></h2>
<p id="yearNote"></p>
<div id="toggle" class="controls"><button aria-pressed="true">胜率、收益与回撤</button><button aria-pressed="false">平仓与账户权益</button></div>
<div class="scroll"><table id="annual"><thead><tr><th>年份</th><th>方案</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th>平仓数</th><th>期初权益（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p id="chain"></p>
</section>
<footer>滚动账户跨年保留持仓与现金。独立账户从 2026 年年初空仓起步，两种口径不能直接相加。历史回测不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),data=JSON.parse(get('data').textContent),seek=get('seek');
const metrics=['win_rate','account_return','max_dd','n','capital_utilization','fees','end_value'];
const labels=['盈利胜率','复合收益率','最大回撤','平仓笔数','平均仓位','费用（元）','期末权益（元）'];
const money=v=>v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const percent=v=>v.toFixed(v!==0&&Math.abs(v)<.01?5:2),pct=v=>v==null?'—':percent(100*v)+'%';
const names=['原方案','新策略'],styles=['before','after'],colors=['#295dba','#067968'];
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

let series='dd',current,filtered=false;
function load(mode){
 const saved=current===mode?seek.value:null,source=data[mode],single=mode==='test';
 current=mode;
 active=filtered?{dates:source.dates,rows:[source.rows[0],source.market]}:source;
 for(const k of ['carry','test'])get(k).setAttribute('aria-pressed',k===mode);
 get('locked').setAttribute('aria-pressed',!filtered);get('filtered').setAttribute('aria-pressed',filtered);
 get('regularNote').hidden=filtered;get('marketNote').hidden=!filtered;
 names[1]=filtered?'大盘过滤':single?'冻结策略':'滚动策略';
 get('column').textContent=get('legend').textContent=names[1];
 const {dates,rows}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('heading').textContent=(single?'2026 年独立账户':'2023–2026 逐季滚动')+(filtered?' · 事后过滤':'');
 get('basis').textContent=single?'两组均以 10 万元空仓起步，全年使用冻结配置，未继承上年末持仓和资金。':
  '两组均以 10 万元空仓起步，跨年不重置。新策略按季度选择，2026 年全年冻结配置。';
 annual(single);
 const body=get('totals').tBodies[0];body.replaceChildren();
 metrics.forEach((k,i)=>{
  const tr=body.insertRow(),x=rows[0].summary[k],y=rows[1].summary[k];
  cell(tr,labels[i]);cell(tr,fmt(k,x));cell(tr,fmt(k,y));diff(cell(tr),k,x,y);
 });
 seek.max=dates.length-1;seek.value=saved??seek.max;inspect();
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

function inspect(){
 const i=+seek.value;get('day').textContent=active.dates[i];
 chart('nav',active.dates,active.rows.map(r=>r.nav),i,seek,inspect);
 chart('detail',active.dates,active.rows.map(r=>r[series]),i,seek,inspect);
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
get('rules').textContent=data.label;get('selected').textContent=data.selected;
get('comparison').hidden=!data.carry.market;
get('locked').onclick=()=>{filtered=false;load(current)};
get('filtered').onclick=()=>{filtered=true;load(current)};
for(const key of ['carry','test']){
 for(const r of [...data[key].rows,data[key].market].filter(Boolean)){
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
