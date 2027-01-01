"""双方案滚动样本外复核，生成不依赖网络的交互页面。"""
import json
from pathlib import Path


def _pair(item):
    dates = [p['day'] for p in item['before']['curve']]
    reports = [('优化前', item['before']), ('优化后', item['after'])]
    reports.extend(item.get('variants', {}).items())
    rows = []
    for name, report in reports:
        curve = report['curve']
        if not dates or dates != [p['day'] for p in curve]:
            raise ValueError('同一测试区间的交易日未对齐')
        rows.append(dict(name=name, summary=report['summary'],
                         nav=[p['nav'] for p in curve], dd=[p['dd'] for p in curve]))
    return dict(dates=dates, rows=rows)


def _plan(plan):
    years = [dict(year=str(y['year']), start=y['train_start'], end=y['train_end'],
                  params=y['params'], **_pair(y)) for y in plan['years']]
    item = dict(name=plan['name'], period=plan['period'], full=_pair(plan), years=years)
    if plan.get('exploration'):
        exploration = plan['exploration']
        run = exploration['runs']['仅观察账户']
        if item['full']['dates'] != [p['day'] for p in run['account']['curve']]:
            raise ValueError('观察规则与原策略的交易日未对齐')
        nearby = {str(k): v for k, v in exploration['sensitivity'].items()}
        item['observation'] = dict(paired=run['paired'], rows=[
            nearby['100'], run['account']['summary'], nearby['140']])
    return item


def render(root: Path, studies: list):
    data = [dict(label=s['label'], note=s['note'], plans=[_plan(p) for p in s['plans']])
            for s in studies]
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    html = _PAGE.replace('__DATA__', payload.replace('<', r'\u003c'))
    (root/'滚动样本外对比.html').write_text(html, encoding='utf-8')


_PAGE = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>强势反转 · 滚动样本外对比</title>
<style>
*{box-sizing:border-box}body{background:#f4f6f8;color:#182d43;margin:0;font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1176px;padding:28px 24px;margin:auto}header{border-top:4px solid #173955;padding-top:12px}
h1{font-size:clamp(22px,3vw,32px);letter-spacing:-.03em;margin:8px 0}h2{margin:0;font-size:17px}
.row,.legend{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
section{min-width:0;background:white;border:1px solid #d9e2ea;border-radius:12px;padding:16px 20px;margin-top:15px}
aside{background:#fff5e4;border-left:3px solid #d59427;padding:10px 15px;font-size:13px;color:#77440c;margin:9px 0}
p,footer{font-size:13px;color:#52677c;margin:6px 0}footer{margin-top:12px}
select,button{background:white;color:#203f63;font:inherit;max-width:100%;padding:6px 9px;border:1px solid #becddc;border-radius:6px;cursor:pointer}
button{color:#2458ab;padding:3px 8px;font-weight:600;font-size:13px}
button:hover,button[aria-pressed=true]{border-color:#295dba;background:#eaf3ff}
#note{color:#284c6b;font-size:14px}#mode{color:#194787}
.scroll{overflow:auto;margin-top:10px}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:right}
td,th{padding:8px 10px;border-bottom:1px solid #e5ebf1}th{background:#f3f6fa;color:#50667b;font-size:13px;font-weight:560}
td:first-child,th:first-child{text-align:left}#totals td{font-size:17px;font-weight:620}
#totals tr:last-child td{font-size:13px;font-weight:530}
.before,.after,.variant{font-weight:630}.before{color:#295dba}.after{color:#067968}.variant{color:#a65019}
.dot:before{display:inline-block;content:'';border-radius:50%;background:currentColor;width:9px;height:9px;margin-right:6px}
.legend{font-size:13px;gap:18px}.up{color:#06745e}.down{color:#a74620}
#annual td{padding:6px 10px;line-height:1.8}#annual td span{display:block}#annual td:first-child{vertical-align:top}
#annual .train{white-space:normal;text-align:left;width:33%}.train small{display:block;color:#52677c}
#annual tr.active,#variants tr.active{background:#f0f6ff}
#observation tr.active{background:#fff5e4;font-weight:630}
#explore small{color:#77501c}#jump{color:#2458ab}#explore{scroll-margin-top:12px}
canvas{display:block;width:100%;touch-action:pan-y;cursor:crosshair}
output{display:flex;gap:10px 24px;flex-wrap:wrap;padding:9px 12px;border-radius:6px;background:#f4f7fa;margin-top:6px;font-size:13px}
input{accent-color:#295dba;min-width:70px;flex:1}time{font-weight:600}
#strategy{color:#214562;font-weight:570}#stability{color:#284c6b}
@media(max-width:720px){main{padding:13px 8px}section{padding:12px 10px}td,th{padding:7px 5px;font-size:12px}
#totals td,#totals tr:last-child td{font-size:12px}button{padding:3px 5px;font-size:12px}
select{width:100%}output{font-size:12px;gap:4px;padding:8px}
output span{width:100%}.legend{font-size:12px;gap:6px 12px}.dot:before{margin-right:4px}
header .row .row{width:100%}
#annual,#annual thead,#annual tbody{display:block}
#annual tr{display:grid;grid-template-columns:46px 45px repeat(3,1fr)}
#annual td,#annual th{padding:6px 3px}#annual th.train{display:none}
#annual .train{width:100%;grid-column:1 / -1;line-height:1.5;padding:5px 4px;overflow-wrap:anywhere}
#annual .train small:before{content:'训练期　'}
#stability{font-size:12px}
#observation td,#observation th{padding:7px 2px}
#variants td:first-child,#variants th:first-child{position:sticky;left:0;background:#f8fafc}}
</style>
<main><header>
<div class="row"><strong>Lumo Trade　/　组合研究</strong><span id="dates"></span></div>
<div class="row"><h1>强势反转 · 滚动样本外对比</h1><div class="row">
<select id="study" aria-label="数据区间"></select><select id="plan" aria-label="买卖方案"></select></div></div>
<p id="note"></p>
<aside><strong>历史演练</strong>　每年使用此前训练区间选定的参数进行测试。代理数据无法完整还原当时的资金流和可用信息，两个数据段分别回测。重复检验同一段历史仍有过拟合风险。</aside>
</header>
<section id="account"><div class="row"><h2>账户表现</h2><select id="mode" aria-label="连续账户或年度独立测试"></select></div>
<p id="basis"></p>
<div class="scroll"><table id="totals"><thead><tr><th>账户</th><th>盈利胜率</th><th>累计收益率</th><th>最大回撤</th><th>盈利 / 平仓</th></tr></thead><tbody></tbody></table></div>
<p>差值按优化后减优化前计算，先相减再四舍五入，单位为百分点。回撤差为正表示跌幅缩小。胜率仅统计已平仓交易，账户收益包含未实现盈亏。</p>
<a id="jump" href="#explore" hidden>另看 120 日观察规则的探索性对照</a></section>
<section><h2>年度独立测试</h2>
<p>各年空仓起步。点击年份可查看该年账户曲线和单项对照。绿色表示改善，橙色表示退步。</p>
<div class="scroll"><table id="annual"><thead><tr><th>测试年</th><th>口径</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th class="train">训练区间与所选参数</th></tr></thead><tbody></tbody></table></div>
<p id="stability"></p></section>
<section id="curves"><div class="row"><h2 id="chartTitle"></h2><div class="legend" id="legend"></div></div>
<p>移动指针或拖动滑块核对同一交易日。净值起点为 1，回撤按当前账户的日终净值高点计算。</p>
<canvas id="nav" aria-label="净值曲线"></canvas><canvas id="dd" aria-label="回撤曲线"></canvas>
<div class="row"><time id="day"></time><input id="seek" type="range" min="0" step="1" aria-label="查看日期"></div>
<output id="info"></output></section>
<section><div class="row"><h2>单项规则对照</h2><select id="year" aria-label="单项规则测试年"></select></div>
<p id="strategy"></p>
<p>单项对照均从当年空仓账户起步。点击规则名称可将对应曲线叠加到该年的优化前后曲线上，再次点击可取消。各项差异不能相加。</p>
<div class="scroll"><table id="variants"><thead><tr><th>规则</th><th>盈利胜率</th><th>收益率</th><th>最大回撤</th><th>盈利 / 平仓</th><th>平均仓位</th><th>费用（元）</th></tr></thead><tbody></tbody></table></div>
</section>
<section id="explore" hidden><div class="row"><h2>120 日观察规则 · 探索性对照</h2><small id="scope"></small></div>
<aside><strong>事后提出，尚未前瞻验证。</strong> 本表单独比较全期连续账户，不参与上方年度选参和单项规则测试。</aside>
<p>同一持有周期的原策略在观察账户中持续运行。仅当该账户最近 120 个交易日扣费后收益为正时才允许新买。候选排序与到期卖出沿用原规则。100 日和 140 日用于检查相邻窗口的表现。</p>
<div class="scroll"><table id="observation"><thead><tr><th>观察期</th><th>胜率</th><th>收益率</th><th>最大回撤</th><th>平仓数</th><th>平均仓位</th></tr></thead><tbody></tbody></table></div>
<p id="paired"></p></section>
<footer>最多同时持有 5 只。两组均收盘买入，6 日方案开盘卖出，10 日方案收盘卖出。提前退出在收盘触发，下一交易日按各方案对应时点执行。未模拟委托排队，历史结果不构成投资建议。</footer></main>
<script type="application/json" id="data">__DATA__</script><script>
const get=id=>document.getElementById(id),studies=JSON.parse(get('data').textContent);
const study=get('study'),plan=get('plan'),mode=get('mode'),year=get('year'),seek=get('seek');
const keys=['win_rate','account_return','max_dd'],names=['胜率','收益率','回撤'];
const colors=['#295dba','#067968','#a65019'],styles=['before','after','variant'];
const pct=v=>v==null?'—':(v*100).toFixed(2)+'%',count=r=>r.wins+' / '+r.n;
const money=v=>v==null?'—':v.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
let active,account,lines,overlay=null;
function cell(tr,value='',cls=''){
 const c=tr.insertCell();c.textContent=value;c.className=cls;return c;
}
function span(parent,value,cls=''){
 const el=document.createElement('span');el.className=cls;el.textContent=value;parent.append(el);return el;
}
function button(parent,title,selected,fn){
 const b=document.createElement('button');b.textContent=title;b.setAttribute('aria-pressed',selected);b.onclick=fn;parent.append(b);
}
function change(el,a,b){
 if(a==null||b==null){el.textContent='—';return}
 const d=100*(b-a),v=Math.abs(d)<.005?0:d;
 el.textContent=(v>0?'+':'')+v.toFixed(2);el.className=v>0?'up':v<0?'down':'';
}
function summary(){
 const body=get('totals').tBodies[0];body.replaceChildren();
 const rows=account.rows.slice(0,2);
 rows.forEach((r,j)=>{
  const tr=body.insertRow();cell(tr,r.name,styles[j]+' dot');
  keys.forEach(k=>cell(tr,pct(r.summary[k])));cell(tr,count(r.summary));
 });
 const tr=body.insertRow();cell(tr,'差值');
 keys.forEach(k=>change(cell(tr),rows[0].summary[k],rows[1].summary[k]));
 cell(tr,'—');
}
function annual(){
 const body=get('annual').tBodies[0];body.replaceChildren();
 for(const y of active.years){
  const tr=body.insertRow(),selected=y.year===mode.value;
  if(selected)tr.className='active';
  button(cell(tr),y.year,selected,()=>{mode.value=y.year;view();get('curves').scrollIntoView({block:'nearest'})});
  const labels=cell(tr);span(labels,'优化前','before');span(labels,'优化后','after');span(labels,'差值');
  const [a,b]=y.rows.map(r=>r.summary);
  for(const k of keys){
   const c=cell(tr);span(c,pct(a[k]));span(c,pct(b[k]));change(span(c,''),a[k],b[k]);
  }
  const train=cell(tr,'','train'),dates=document.createElement('small');
  dates.textContent=y.start+' 至 '+y.end;train.append(dates);span(train,y.params);
 }
 get('stability').textContent=keys.map((k,j)=>{
  const valid=active.years.filter(y=>y.rows.slice(0,2).every(r=>r.summary[k]!=null));
  const better=valid.filter(y=>y.rows[1].summary[k]>y.rows[0].summary[k]).length;
  return names[j]+'改善 '+better+' / '+valid.length+' 年';
 }).join('　');
}
function variants(){
 const y=active.years.find(a=>a.year===year.value);
 get('strategy').textContent=y.year+' 年测试　训练期 '+y.start+' 至 '+y.end+'　'+y.params;
 const body=get('variants').tBodies[0];body.replaceChildren();
 y.rows.forEach((r,j)=>{
  const tr=body.insertRow(),s=r.summary,first=cell(tr);
  if(j<2)span(first,r.name,styles[j]+' dot');
  else{
   if(overlay===j)tr.className='active';
   button(first,r.name,overlay===j,()=>{
    mode.value=y.year;view(overlay===j?null:j);get('curves').scrollIntoView({block:'nearest'});
   });
  }
  keys.forEach(k=>cell(tr,pct(s[k])));cell(tr,count(s));cell(tr,pct(s.capital_utilization));cell(tr,money(s.fees));
 });
}
function view(extra=null){
 overlay=extra;
 const reset=mode.value!=='full';
 if(reset)year.value=mode.value;
 account=reset?active.years.find(y=>y.year===mode.value):active.full;
 const {dates,rows}=account;
 get('dates').textContent=dates[0]+' 至 '+dates.at(-1)+'　·　'+dates.length+' 个交易日';
 get('basis').textContent=reset?'仅显示所选年度独立空仓测试。训练期 '+account.start+' 至 '+account.end+'，所选参数为 '+account.params+'。':
 '样本外全期连续运行，保留跨年持仓和现金。逐年独立测试会重置账户，各年收益不能直接连乘为连续账户收益。';
 get('chartTitle').textContent=(reset?account.year+' 年独立测试':'连续账户')+' · 净值与回撤';
 lines=rows.slice(0,2);if(overlay!=null)lines.push(rows[overlay]);
 get('legend').replaceChildren();lines.forEach((r,j)=>span(get('legend'),r.name,styles[j]+' dot'));
 summary();annual();variants();seek.max=dates.length-1;seek.value=seek.max;inspect();
}
function observation(){
 const trial=active.observation;
 get('explore').hidden=get('jump').hidden=!trial;
 if(!trial)return;
 const {dates,rows}=active.full;
 get('scope').textContent=active.name+'　'+dates[0]+' 至 '+dates.at(-1);
 const body=get('observation').tBodies[0];body.replaceChildren();
 [rows[0].summary,...trial.rows].forEach((s,i)=>{
  const tr=body.insertRow();
  if(i===2)tr.className='active';
  cell(tr,['原策略','100 日','120 日','140 日'][i]);
  keys.forEach(k=>cell(tr,pct(s[k])));cell(tr,s.n);cell(tr,pct(s.capital_utilization));
 });
 const bp=n=>(n>0?'+':'')+n.toFixed(2),{mean,low,high}=trial.paired;
 get('paired').textContent='120 日规则相对原策略的日均对数收益差为 '+bp(mean)+' 基点。按 20 个交易日分块配对重采样，95% 区间为 '+bp(low)+' 至 '+bp(high)+' 基点。该区间未校正多次选参的影响。';
}
function choosePlan(){
 const prev=mode.value,prevYear=year.value;
 active=studies[+study.value].plans[+plan.value];
 mode.replaceChildren(new Option('连续账户 · 全期','full'));year.replaceChildren();
 for(const y of active.years){
  mode.add(new Option('年度独立测试 · '+y.year+' 年',y.year));
  year.add(new Option(y.year+' 年',y.year));
 }
 if(active.years.some(y=>y.year===prev))mode.value=prev;
 year.value=active.years.some(y=>y.year===prevYear)?prevYear:active.years.at(-1).year;
 view();observation();
}
function chooseStudy(){
 const c=studies[+study.value],last=active?.period;
 get('note').textContent=c.note;plan.replaceChildren();
 c.plans.forEach((p,j)=>plan.add(new Option(p.name,j,false,p.period===last)));
 choosePlan();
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
 const i=+seek.value;get('day').textContent=account.dates[i];
 for(const k of ['nav','dd'])chart(k,account.dates,lines.map(r=>r[k]),i,seek,inspect);
 get('info').replaceChildren();
 lines.forEach((r,j)=>span(get('info'),r.name+'　净值 '+r.nav[i].toFixed(6)+'　回撤 '+pct(r.dd[i]),styles[j]+' dot'));
}
studies.forEach((s,i)=>study.add(new Option(s.label,i)));
study.onchange=chooseStudy;plan.onchange=choosePlan;mode.onchange=()=>view();
year.onchange=()=>{mode.value=year.value;view()};seek.oninput=inspect;
window.addEventListener('resize',inspect);chooseStudy();
</script></html>"""
