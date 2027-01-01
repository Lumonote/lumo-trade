"""强势反转五因子参数复核，连续复利与独立年度分别展示。"""
import json
from pathlib import Path


def _compact(pair):
    dates = [p['day'] for p in pair['base']['curve']]
    if not dates or dates != [p['day'] for p in pair['opt']['curve']]:
        raise ValueError('原方案与对照方案的交易日未对齐')
    rows = []
    for key in ('base', 'opt'):
        report = pair[key]
        annual = report.get('annual')
        if not annual and dates[0][:4] == dates[-1][:4]:
            annual = [{**report['summary'], 'start_value': 100000, 'year': dates[0][:4]}]
        if not annual:
            raise ValueError('缺少跨年账户的年度分解')
        rows.append(dict(summary=report['summary'],
                         nav=[p['nav'] for p in report['curve']],
                         dd=[p['dd'] for p in report['curve']],
                         annual=annual))
    if [str(y['year']) for y in rows[0]['annual']] != [str(y['year']) for y in rows[1]['annual']]:
        raise ValueError('两组账户的年度分解未对齐')
    return dict(dates=dates, rows=rows)


def render(root: Path, data: dict):
    params = [{k: data[name][k] for k in ('period', 'window', 'weights')} for name in ('base', 'opt')]
    payload = dict(params=params, same=params[0] == params[1], full=_compact(data['continuous']),
                   single=_compact(data['test']))
    if data.get('carry'):
        payload['carry'] = _compact(data['carry'])
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    (root/'滚动复利对比.html').write_text(_PAGE.replace('__DATA__', raw.replace('<', r'\u003c')),
                                      encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势反转 · 滚动复利对比</title>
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
#weights{display:grid;grid-template-columns:1.5fr 1fr 1fr}
#weights thead,#weights tbody{display:contents}#weights tr{display:grid;grid-template-rows:repeat(8,auto)}
#weights th{text-align:left}#weights td{text-align:right}#weights td:first-child{background:#f3f6fa}
#totals td,#totals th{padding:8px 2px}#totals td:first-child{white-space:normal}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>强势反转 · 滚动复利对比</h1><div class="row controls">
<button id="carry" hidden>逐季滚动</button><button id="full">固定参数回放</button><button id="single">2026 独立</button><button id="jump">年度分解</button></div></div>
<aside><strong>历史复演</strong>　2026 年的结果此前已查看。锁定参数后的回测仍使用已知历史，尚未经过全新样本验证。</aside>
<p id="outline"></p>
</header>
<div class="split"><section id="account"><h2 id="heading"></h2><p id="basis"></p>
<div class="scroll"><table id="totals"><thead><tr><th>指标</th><th class="before">原方案</th><th class="after" id="column"></th><th>差值</th></tr></thead><tbody></tbody></table></div>
<p>每日账户权益包含现金及持仓市值，已扣交易费。逐日复合收益率等于期末权益除以期初权益再减 1，与平均单笔收益率口径不同。盈利胜率只计已平仓交易。</p>
<p>差值按所选方案减原方案计算后四舍五入。比例差为百分点，回撤差为正表示跌幅缩小。金额与笔数使用原单位。</p>
</section><section id="charts"><div class="row"><h2>逐日净值与回撤</h2><div class="legend"><span class="dot before">原方案</span><span class="dot after" id="legend"></span></div></div>
<p>移动指针或拖动滑块查看同一天的读数。回撤按日终净值高点计算。近 60 日收益含当日，不足 60 个交易日时显示为“—”。</p>
<canvas id="nav" aria-label="净值曲线"></canvas><canvas id="dd" aria-label="回撤曲线"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看交易日"></div>
<output id="info"></output></section></div>
<section id="parameters"><h2>五因子参数</h2>
<p id="selection"></p>
<div class="scroll"><table id="weights"><thead><tr><th>方案</th><th>到期日</th><th>观察期</th><th>低波动</th><th>风险调整趋势</th><th>净流入占比</th><th>同行强度</th><th>流动性</th></tr></thead><tbody></tbody></table></div>
</section>
<section id="breakdown"><h2 id="yearTitle"></h2>
<p id="yearNote"></p>
<div id="toggle" class="controls"><button aria-pressed="true">胜率、收益与回撤</button><button aria-pressed="false">平仓与账户权益</button></div>
<div class="scroll"><table id="annual"><thead><tr><th>年份</th><th>方案</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th>平仓数</th><th>期初权益（元）</th><th>期末权益（元）</th></tr></thead><tbody></tbody></table></div>
<p id="chain"></p>
</section><footer>2026 年使用截至 2025 年末锁定的参数。独立测试与连续持仓的年初账户状态不同。历史模拟不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),data=JSON.parse(get('data').textContent),seek=get('seek');
const metrics=['win_rate','account_return','max_dd','n','capital_utilization','fees','end_value'];
const labels=['盈利胜率','复合收益率','最大回撤','平仓笔数','平均仓位','费用（元）','期末权益（元）'];
const money=v=>v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const percent=v=>v.toFixed(v!==0&&Math.abs(v)<.01?5:2),pct=v=>v==null?'—':percent(100*v)+'%';
const names=['原方案','锁定方案'],styles=['before','after'],colors=['#295dba','#067968'];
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
function parameters(rolling){
 const body=get('weights').tBodies[0];
 body.replaceChildren();
 const configs=['原方案',rolling?'2026 锁定':'锁定方案'];
 get('outline').textContent=data.params.map((p,i)=>configs[i]+'采用 '+(new Set(p.weights).size===1?'五因子等权':'五因子加权')+'、D+'+p.period+' 到期、观察 '+p.window+' 日').join('。')+'。';
 data.params.forEach((p,i)=>{
  const tr=body.insertRow();cell(tr,configs[i],styles[i]);cell(tr,'D+'+p.period);cell(tr,p.window+' 日');
  p.weights.forEach(w=>cell(tr,w+'%'));
 });
 get('selection').textContent='以买入日为 D。'+(rolling?
  '表中列出原方案与 2026 年锁定的参数。2024–2025 年的参数按季度更新。':
  '锁定方案使用 2023–2025 年数据选参，在当前回测期内保持不变。')+
  (data.same?'2026 年锁定参数与原方案相同。':'');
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
function load(mode){
 const rolling=mode==='carry',single=mode==='single';active=data[mode];
 for(const key of ['carry','full','single'])get(key).setAttribute('aria-pressed',key===mode);
 names[1]=rolling?'滚动方案':'锁定方案';
 get('column').textContent=get('legend').textContent=names[1];
 const {dates,rows}=active;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('heading').textContent=rolling?'2023–2026 逐季滚动':single?'2026 年独立账户':'2023–2026 固定参数回放';
 get('basis').textContent=rolling?
  '2023 年以 10 万元空仓按原方案起步，2024–2025 年每季更新参数，2026 年使用 2025 年末锁定的参数。跨年保留持仓与资金。':
  single?'2026 年以 10 万元空仓起步，未继承 2025 年末持仓与资金。':
  '2023 年以 10 万元空仓起步，跨年不重置。将 2025 年末选出的参数用于整个区间，因此 2023–2025 年包含事后选择。';
 parameters(rolling);annual(single);
 const body=get('totals').tBodies[0];body.replaceChildren();
 metrics.forEach((k,i)=>{
  const tr=body.insertRow(),x=rows[0].summary[k],y=rows[1].summary[k];
  cell(tr,labels[i]);cell(tr,fmt(k,x));cell(tr,fmt(k,y));diff(cell(tr),k,x,y);
 });
 seek.max=dates.length-1;seek.value=seek.max;inspect();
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
 const i=+seek.value;get('day').textContent=active.dates[i];
 for(const k of ['nav','dd'])chart(k,active.dates,active.rows.map(r=>r[k]),i,seek,inspect);
 get('info').replaceChildren();
 active.rows.forEach((r,j)=>{
  const daily=r.nav[i]/(i?r.nav[i-1]:1)-1;
  const recent=i<59?null:r.nav[i]/(i===59?1:r.nav[i-60])-1;
  const line=el(get('info'),'div','',styles[j]);
  el(line,'span',names[j],'dot');el(line,'span','净值 '+r.nav[i].toFixed(6));
  el(line,'span','当日 '+pct(daily));el(line,'span','近 60 日 '+pct(recent));el(line,'span','回撤 '+pct(r.dd[i]));
 });
}
get('carry').hidden=!data.carry;
for(const key of ['carry','full','single'])get(key).onclick=()=>load(key);
get('jump').onclick=()=>get('breakdown').scrollIntoView({block:'start'});
Array.from(get('toggle').children).forEach((button,i)=>{
 button.onclick=()=>{
  get('annual').classList.toggle('amounts',i===1);
  for(const option of get('toggle').children)option.setAttribute('aria-pressed',option===button);
 };
});
seek.oninput=inspect;window.addEventListener('resize',inspect);load(data.carry?'carry':'full');
</script></html>"""
