/* The server owns all run state. This UI never simulates hardware or authorizes a run locally. */
const $ = id => document.getElementById(id);
const client = globalThis.crypto?.randomUUID?.() || 'browser-'+Array.from(crypto.getRandomValues(new Uint32Array(4)), n=>n.toString(16)).join('-');
let state, busy = false, online = false, chartRun, finalChart = false, renderKey = '', formRevision = '', chartReady = false, shownReport = '', pagePath = '';
const fixtureNames = {none:'無負荷 / アームなし',symmetric:'左右対称おもり',single:'右側おもり'};
const stateNames = {COMMISSIONING:'00：機器確認待ち',HARDWARE_PENDING:'実機エンジン待ち',SETUP:'調整・確認待ち',READY:'開始できます',RUNNING:'模擬計測中',SAVING:'保存・解析中',RESULT:'計測完了',ABORTED:'中断',SAVE_FAILED:'保存失敗',COMPLETE:'全工程完了'};
const phaseIndex = {SETUP:0,READY:1,RUNNING:2,SAVING:3,RESULT:4,ABORTED:4,SAVE_FAILED:3,COMPLETE:5};
const esc = value => String(value).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Explicit local tools only: do not expose Plotly's external sharing action.
const chartConfig = {responsive:true,displaylogo:false,modeBarButtons:[['zoom2d','pan2d','zoomIn2d','zoomOut2d','autoScale2d','resetScale2d','toImage']]};

async function api(path, data) {
  const response = await fetch(path, {method:data ? 'POST':'GET', headers:{'X-MotorLab-Client':client,...(data?{'Content-Type':'application/json'}:{})}, body:data?JSON.stringify(data):undefined, signal:AbortSignal.timeout(data?30000:4000)});
  if(!response.ok){const body=await response.json();throw new Error(typeof body.detail==='string'?body.detail:'条件の範囲・入力値を確認してください。');}
  return response.json();
}
function error(message){$('error').textContent=message;$('error').hidden=false;}
async function action(name, extra={}) {
  if(busy || (!online&&!['stop','auto_stop'].includes(name)) || !state) return;
  busy=true;renderCommissioning(state);document.querySelectorAll('#actions button, #save-config').forEach(b=>b.disabled=true);
  try{state=await api('/api/actions/'+name,{revision:state.revision,...extra});$('error').hidden=true;renderKey='';render();}
  catch(e){error(e.message);$('error').scrollIntoView({block:'center'});}finally{busy=false;refresh=true;renderKey='';render();}
}
function button(label,name,cls='primary',extra={}){
  const b=document.createElement('button');b.className='button '+cls;b.textContent=label;b.disabled=busy||!online||!state.can_control;b.addEventListener('click',()=>action(name,extra));$('actions').appendChild(b);
}
function setupCopy(){
  const f=state.test.fixture;
  return [
    ['模擬接続を確認してください','デモエンジンと模擬軸の接続を確認します。画面右上の「接続済み」を確認してOKを押してください。実機への接続・励磁は行いません。'],
    [f==='none'?'無負荷の状態に調整してください':f==='symmetric'?'左右のおもりを調整してください':'右側だけにおもりを取り付けてください',f==='none'?'実機では回転アームを取り外し、残存部品と固定状態を確認する工程です。デモでは作業を想定し、完了後にOKを押してください。':`実機での停止・物理的隔離・落下防止を想定した調整工程です。${f==='symmetric'?'左右それぞれ':'右側に'} ${state.config.mass_g} g、半径 ${state.config.radius_mm} mm の構成を確認してください。これは運転許容値ではありません。`],
    ['原点・可動範囲を確認してください','原点、正方向、回転部のクリアランスと停止手段を確認する工程です。調整が終わるまでOKを押さず、この画面で待機してください。'],
    ['今回の試験条件を確認してください',`「${state.test.name}」、指令値 ${state.config.target} ${state.test.unit}、計測時間 ${state.config.duration_s} s。条件変更が必要な場合は下の設定を適用してください。すべてのOKが解除されます。`]
  ][state.acknowledgements.length];
}
// The demo's fixture drawing: none / symmetric (one weight each side) / single.
let diagramCount=0;
function loadDiagram(f,mass,radius){
  const load=f!=='none',left=f==='symmetric',g='grid'+(++diagramCount),r=radius||'r';
  return `<svg viewBox="0 0 300 145" role="img" aria-label="${fixtureNames[f]}の概念図"><defs><pattern id="${g}" width="15" height="15" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".6" fill="#d9e3d8"/></pattern></defs><rect width="300" height="145" rx="5" fill="#f8faf6"/><rect width="300" height="145" fill="url(#${g})"/><path d="M107 106h86l10 16H97Z" fill="#d7e1d5"/><rect x="123" y="45" width="54" height="61" rx="8" fill="#c5d1c1" stroke="#97ac98"/><circle cx="150" cy="70" r="25" fill="#edf2e9" stroke="#9fb49d"/>${load?'<rect x="49" y="62" width="202" height="16" rx="6" fill="#bccab7" stroke="#8ea68a"/>':''}<circle cx="150" cy="70" r="11" fill="#4b7160"/><circle cx="150" cy="70" r="4" fill="#d9e5d1"/>${load?'<circle cx="226" cy="70" r="17" fill="#e6c48d" stroke="#bf9c62"/><circle cx="226" cy="70" r="3" fill="#8c754e"/>':''}${left?'<circle cx="74" cy="70" r="17" fill="#e6c48d" stroke="#bf9c62"/><circle cx="74" cy="70" r="3" fill="#8c754e"/>':''}${load?`<path d="M150 30h76m-76-4v8m76-8v8" stroke="#89a17e"/><text x="188" y="22" text-anchor="middle" font-size="10" fill="#6a8060">${esc(String(r))} mm</text>`:''}${load&&mass?`<text x="226" y="104" text-anchor="middle" font-size="10" fill="#8c754e">${esc(String(mass))} g</text>`:''}${left&&mass?`<text x="74" y="104" text-anchor="middle" font-size="10" fill="#8c754e">${esc(String(mass))} g</text>`:''}<text x="150" y="138" text-anchor="middle" font-size="9" fill="#8a9b85">水平軸・正面図 / 寸法は概念表示</text></svg>`;
}
function fixture(){
  const f=state.test.fixture,load=f!=='none',left=f==='symmetric';
  $('fixture-diagram').innerHTML=loadDiagram(f,null,state.config.radius_mm);
  $('fixture-caption').innerHTML=`<strong>${fixtureNames[f]}</strong><br>${load?`${left?'左右各':'右側'} ${state.config.mass_g} g / 半径 ${state.config.radius_mm} mm`:'回転アーム・追加おもりなし'}<br>実物の適合性・固定状態は別途確認が必要です。`;
}
// 負荷試験の流れ: 無負荷 試験→結果, 左右対称 準備→試験→結果, 片側 準備→試験→結果.
const LOAD_STAGES=[['none','無負荷',['試験','結果']],['symmetric','左右対称おもり',['準備・入力','試験','結果']],['single','片側おもり',['準備・入力','試験','結果']]];
function savedLoad(kind){return JSON.parse(localStorage.getItem('motorlab-load-'+kind)||'null')||{};}
// at: [kind, step name]; done: kinds with a saved result.
function loadFlow(at,done=[]){
  let n=0;
  return '<ol class="load-flow">'+LOAD_STAGES.map(([kind,name,steps])=>{
    const v=savedLoad(kind);
    return `<li class="${at[0]===kind?'here':done.includes(kind)?'done':''}"><div class="load-flow-art">${loadDiagram(kind,v.mass,v.radius)}</div>
      <b>${esc(name)}${done.includes(kind)?' ✓':''}</b><span class="load-flow-steps">${steps.map(x=>`<span class="${at[0]===kind&&at[1]===x?'now':''}">${++n} ${esc(x)}</span>`).join('<i>→</i>')}</span></li>`;
  }).join('<li class="load-flow-arrow" aria-hidden="true">›</li>')+'</ol>';
}
// What to do before the weighted runs, with the drawing of this load.
function loadPrep(kind,mass,radius){
  const sym=kind==='symmetric';
  return `<div class="load-prep"><div class="load-prep-art">${loadDiagram(kind,mass,radius)}</div><ol>
    <li>モーターを止めます（計測終了後は停止しています）。</li>
    <li>${sym?'左右に同じおもりを1個ずつ、回転中心から同じ距離':'片側だけにおもりを1個'}で取り付けます。${sym?'':'アームは水平で止めると重力トルクが最大になります。'}</li>
    <li>${sym?'片側1個あたりの':'おもりの'}質量（g）と、回転中心からおもり中心までの半径（mm）を入力します${mass&&radius?`（今：${esc(String(mass))} g ／ ${esc(String(radius))} mm）`:''}。</li>
    <li>00でスキャン → 「計測開始」。01〜13を全部行います。</li></ol></div>`;
}
// 14: the same drive under each load stage, and the next stage to run.
function drawLoadComparison(id){
  const box=$('results-loads');
  fetch('/api/runs/'+id+'/loads.json').then(r=>{if(!r.ok)throw Error(r.status);return r.json();}).then(c=>{
    if(box.dataset.batch!==id)return;
    const n=c.next;
    const v=n?savedLoad(n.kind):{};
    const next=n?`<div class="next-load"><div><b>次：${esc(n.label)}の準備</b>${loadPrep(n.kind,v.mass,v.radius)}</div>
      <button class="button primary" id="next-load">${esc(n.label)}の準備へ ›</button></div>`
      :'<p class="next-load done"><b>3つの負荷の計測がそろいました。</b></p>';
    const cell=v=>v==null?'—':v;
    const table=c.columns.length>1?`<div class="report-table-wrap"><table class="model-table load-table"><thead><tr><th>項目</th>${c.columns.map(x=>`<th>${esc(x.label)}${x.completed===false?'（中断）':''}</th>`).join('')}</tr></thead>
      <tbody>${c.rows.map(r=>`<tr><td>${esc(r.name)}${r.unit?` <small>${esc(r.unit)}</small>`:''}</td>${r.values.map(v=>`<td>${cell(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`
      :'<p class="tiny">ほかの負荷の結果はまだありません。'+esc(c.missing.join('・'))+' を計測すると、ここに並べて比べます。</p>';
    const derived=c.derived.length?`<table class="model-table"><tbody>${c.derived.map(d=>`<tr><td>${esc(d.name)}</td><td>${cell(d.value)} <small>${esc(d.unit)}</small></td><td><small class="model-why">${esc(d.note)}</small></td></tr>`).join('')}</tbody></table>`:'';
    const file=`<p class="tiny"><a href="/api/runs/${id}/load_model.json" download="load_model_${id}.json">負荷モデルJSON（3段の結果・慣性の推定）↓</a></p>`;
    const here=c.columns.find(x=>x.id===id)?.kind||'none';
    const flow=loadFlow([here,'結果'],c.columns.filter(x=>x.completed!==false).map(x=>x.kind));
    box.innerHTML=`<h3>負荷による違い</h3>${flow}${next}${table}${derived}${file}`;
    if(n)$('next-load').onclick=()=>{
      localStorage.setItem('motorlab-next-load',n.kind);chooseLoad(n.kind);
      if(savedResult)closeSavedResult();
      action('setup_reset');
    };
  }).catch(()=>{box.innerHTML='<h3>負荷による違い</h3><p class="tiny">比較を取得できません。</p>';});
}

// 14: print or save as PDF through the browser. Plotly charts keep their
// on-screen pixel size, so size them for an A4 page (two per row) first.
function printResults(){
  const boxes=[...document.querySelectorAll('#result-plots .plot-box')].filter(b=>b.data);
  const fit=(w,h)=>boxes.forEach(b=>Plotly.relayout(b,w?{width:w,height:h}:{width:null,height:null,autosize:true}));
  document.body.classList.add('printing-results');
  fit(330,230);
  const done=()=>{document.body.classList.remove('printing-results');fit();window.removeEventListener('afterprint',done);};
  window.addEventListener('afterprint',done);
  setTimeout(()=>window.print(),300);
}

// A saved batch (results/AUTO-*/summary.json) shown as its 14 page.
let savedResult=null;
function viewState(){
  if(!savedResult||state.automatic?.active)return state;
  return {...state,setup_complete:true,backend:'igh',automatic:savedResult,hardware_state:'RESULT',state:'HARDWARE_PENDING',
    hardware:state.hardware||{kind:2,names:[],message:'',stop:'',problem:''}};
}
function openSavedResult(id){
  return fetch('/api/runs/'+id+'/summary.json').then(r=>{if(!r.ok)throw Error(r.status);return r.json();}).then(data=>{
    savedResult={...data,saved:true};hardwareKey='';render();window.scrollTo(0,0);
  }).catch(()=>error('保存済みの結果を開けません：'+id));
}
function closeSavedResult(){savedResult=null;hardwareKey='';pagePath='';render();window.scrollTo(0,0);}
function renderArchive(){
  const list=$('auto-archive-list');
  fetch('/api/auto-results').then(r=>r.json()).then(items=>{
    if(!items.length){list.innerHTML='<p class="tiny">保存済みのAUTO結果はありません。</p>';return;}
    const verdict={VALIDATED:'一致度 良好',REJECTED:'一致度 ずれあり'};
    list.innerHTML='<div class="report-table-wrap"><table class="model-table archive-table"><thead><tr><th>保存日時</th><th>検証</th><th>内容</th><th></th></tr></thead><tbody>'+items.map(x=>`<tr>
      <td>${esc(x.saved_at.replace('T',' '))}</td><td>${esc(verdict[x.identification]||'未検証')}${x.completed?'':'（中断）'}</td>
      <td>${x.simulated?'<b class="demo-tag">デモ</b> ':''}${esc(x.message||'')}<small class="model-why">細かさ ${esc(x.level||'—')} ／ ${x.tests} 試験 ／ ${x.runs??'—'} 走</small></td>
      <td class="archive-actions"><button class="button secondary" data-open="${esc(x.id)}">14 結果を開く</button>
        ${x.has_model?`<a href="/api/runs/${x.id}/motor_model.json" download="motor_model_${x.id}.json">モデルJSON</a> · `:''}<a href="/api/runs/${x.id}/report.html" target="_blank" rel="noopener">レポート</a></td></tr>`).join('')+'</tbody></table></div>';
    list.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>openSavedResult(b.dataset.open));
  }).catch(()=>{list.innerHTML='<p class="tiny">一覧を取得できません。</p>';});
}
$('auto-archive').addEventListener('toggle',()=>{if($('auto-archive').open)renderArchive();});
{const m=location.pathname.match(/^\/results\/(AUTO-[0-9a-f]{32})$/);if(m)openSavedResult(m[1]);}

function render(){
  if(!state)return;
  const s=viewState();
  renderCommissioning(s);
  renderPage(s);
  $('report-summary').hidden = s.state !== 'COMPLETE' || !s.report;
  if(s.state==='COMPLETE' && s.report && shownReport!==s.report.report_id){
    shownReport=s.report.report_id;
    const r=s.report;
    $('report-summary').innerHTML=`<div class="report-overview-header"><div><div class="eyebrow">SESSION REPORT · SIMULATED</div><h2>全工程の結果レポート</h2><p>${r.completed_tests}工程完了 / 全${r.total_attempts}試行 / 中断${r.aborted_attempts}件</p></div><div class="report-links"><a class="button primary" href="/reports/${r.report_id}" target="_blank" rel="noopener">詳細レポートを開く →</a>${r.pdf_available?`<a class="button secondary" href="/api/reports/${r.report_id}/report.pdf">PDFをダウンロード ↓</a>`:'<span>PDF未作成。詳細レポートから再試行できます。</span>'}</div></div><div class="report-table-wrap"><table class="report-overview-table"><thead><tr><th>試験</th><th>状態 / 試行</th><th>取得パラメータ</th></tr></thead><tbody>${r.summary.map(row=>`<tr><td><strong>${row.test_id}</strong> ${esc(row.name)}</td><td>模擬計測済み / ${row.attempts}回</td><td>${row.metrics.map(m=>`${esc(m.label)}: <strong>${m.value==null?'算出不可':Number(m.value).toPrecision(4)}</strong> ${esc(m.unit)}`).join('<br>')}</td></tr>`).join('')}</tbody></table></div><p class="report-note">${esc(r.acceptance)} 実機の測定値ではありません。</p>`;
    $('report-summary').scrollIntoView({behavior:'smooth',block:'start'});
  }
  $('connection').textContent=online?(s.can_control?'● 接続済み':'○ 閲覧モード'):'接続が切れました';
  $('test-code').textContent=s.test.id;$('test-progress').textContent=`試験 ${s.test_index+1} / ${s.tests.length}`;
  $('test-name').textContent=s.test.name;$('test-purpose').textContent=s.test.purpose;
  $('phase-badge').textContent=stateNames[s.state];$('mode-label').textContent=s.test.mode==='position'?'位置 / CSP相当':'速度 / CSV相当';
  $('duration-label').textContent=`${s.config.duration_s.toFixed(1)} s`;$('fixture-label').textContent=fixtureNames[s.test.fixture];
  $('run-id').textContent=s.run_id||'RUN —';$('sample-count').textContent=s.sample_count.toLocaleString()+' samples';
  $('phase-list').innerHTML=['準備・調整','開始','計測中','保存・解析','結果',s.state==='COMPLETE'?'レポート':'次の試験'].map((n,i)=>`<div class="phase ${i===phaseIndex[s.state]?'active':i<phaseIndex[s.state]?'done':''}"><b>${i<phaseIndex[s.state]?'✓':i+1}</b>${n}</div>`).join('');
  $('test-list').innerHTML=`<li class="${!s.setup_complete?'active':''}"><span class="test-number">${s.setup_complete?'✓':'00'}</span><div><strong>セットアップ・機器確認</strong><small>${s.simulated?'デモ / 模擬軸':s.backend==='igh'?'IgH / EtherCAT':'デモ / 模擬機器'}</small></div></li>`+s.tests.map((t,i)=>`<li class="${s.setup_complete&&i===s.test_index?'active':''}"><span class="test-number">${i<s.test_index||s.state==='COMPLETE'?'✓':String(i+1).padStart(2,'0')}</span><div><strong>${esc(t.name)}</strong><small>${t.id} · ${s.state==='COMPLETE'?'完了':s.setup_complete&&i===s.test_index?'現在の試験':i<s.test_index?'完了':'待機'}</small></div></li>`).join('');
  document.querySelector('.section-label').firstChild.textContent=s.backend==='igh'?'ETHERCAT TEST SEQUENCE ':'DEMO TEST SEQUENCE ';
  $('suite-count').textContent=s.backend==='igh'?3+(s.hardware?.experiments?.length||0):s.tests.length;
  if(s.backend==='igh'){
    const h=s.hardware;
    $('test-list').innerHTML='<li class="'+(h?'':'active')+'"><span class="test-number">00</span>機器確認</li>'+
      (h?.names||['PDO通信（励磁指令なし）','無負荷・現在位置保持','無負荷・相対位置移動']).map((name,i)=>
        `<li class="${!h?.series&&h?.kind===i?'active':''}"><span class="test-number">${h?.passed>=i?'✓':'0'+(i+1)}</span>${esc(name)}</li>`).join('');
    if(h?.experiments)$('test-list').innerHTML+=`<li class="${h.series?'active':''}"><span class="test-number">04+</span><div>${h.series?esc(experimentTitle(h)):'起動・動作範囲・動特性'}<small>拡張試験 ${h.experiments.length} 項目</small></div></li>`;
  }
  if(s.automatic){
    const a=s.automatic;
    const n=a.step;
    const index=!a.active?6:n<=2?1:n<=5?2:n<=8?3:n<=10?4:5;
    const phases=['スキャン','準備 01–02','静特性 03–05','速度 06–08','動特性 09–10','モデル 11–13','結果 14'];
    $('phase-list').innerHTML=phases.map((t,i)=>`<div class="phase ${i===index?'active':i<index?'done':''}"><b>${i<index?'✓':i+1}</b>${t}</div>`).join('');
    const keys=['comm','hold',...a.tests];
    $('suite-count').textContent=keys.length;
    const mark={done:'✓',failed:'△',skipped:'–',interrupted:'■'};
    $('test-list').innerHTML='<li><span class="test-number">✓</span><strong>00 スキャン・全SDO読取</strong></li>'+keys.map(k=>{
      const st=a.status[k];
      return `<li class="${a.key===k&&a.active?'active':''}"><span class="test-number">${mark[st]||a.names[k].slice(0,2)}</span><div><strong>${esc(a.names[k])}</strong><small>${st==='failed'?'完了・目安に届かず':st==='skipped'?'省略':st==='done'?'完了':st==='running'?'実行中':'待機'}</small></div></li>`;}).join('')+`<li class="${a.active?'':'active'}"><span class="test-number">14</span><div><strong>14 結果</strong><small>${a.active?'計測後に表示':'グラフ・モデル・ダウンロード'}</small></div></li>`;
    const current=$('test-list').querySelector('.active');
    if(current)$('test-list').scrollTop=current.offsetTop-$('test-list').offsetTop-84;
  }
  $('chart-kind').textContent=s.state==='RUNNING'?'LIVE · 模擬':s.result?'保存済み波形':'計測待機';
  $('chart-subtitle').textContent=s.result?'自動保存されたCSVから再読込した確定波形':s.state==='RUNNING'?'合成データを経過時間に合わせて追記しています':'計測開始後に指令とフィードバックを表示します';
  $('metrics').innerHTML=(s.metrics.length?s.metrics:[{label:'追従誤差 RMS'},{label:'立上り時間'},{label:'整定時間'},{label:'定常偏差'}]).map(m=>`<div class="metric"><div class="metric-label">${esc(m.label)}</div><div class="metric-value">${m.value==null?'—':Number(m.value).toPrecision(4)}<small>${esc(m.unit||'')}</small></div><div class="metric-note">${esc(m.reason||(s.result?'模擬データから算出':'計測完了後に算出'))}</div></div>`).join('');
  $('history').innerHTML=s.history.length?s.history.slice().reverse().map(h=>`<div class="history-row"><span>${h.test_id} ${esc(h.name)}<br><small>${h.status==='MEASURED'?'模擬計測済み':'中断'} · ${h.count} samples</small></span><a href="/api/runs/${h.run_id}/samples.csv">CSV ↓</a><a href="/api/runs/${h.run_id}/result.json">JSON ↓</a></div>`).join(''):'<div class="history-empty">計測結果はここに追加されます。実測値との混同を防ぐため、すべて模擬データとして保存します。</div>';
  if(formRevision!==s.revision){formRevision=s.revision;$('target').value=s.config.target;$('duration').value=s.config.duration_s;$('mass').value=s.config.mass_g;$('radius').value=s.config.radius_mm;fixture();}
  $('target-unit').textContent=s.test.unit;
  $('config-form').querySelectorAll('input,select,button').forEach(e=>e.disabled=busy||!online||!s.can_control||!['SETUP','READY'].includes(s.state));
  const key=[s.state,s.revision,s.acknowledgements.length,s.can_control,online,busy].join('|');
  if(key!==renderKey){renderKey=key;renderActions();}
  if(s.state==='RUNNING'){
    if($('elapsed'))$('elapsed').textContent=s.elapsed_s.toFixed(1);
    if($('progress-bar'))$('progress-bar').style.width=(100*s.elapsed_s/s.config.duration_s)+'%';
  }
}
function renderActions(){
  const s=state,body=$('action-body');$('actions').replaceChildren();$('check-count').textContent=`${s.acknowledgements.length} / 4`;
  $('action-title').textContent=s.state==='SETUP'?'調整・準備':stateNames[s.state];
  if(s.state==='COMMISSIONING'||s.state==='HARDWARE_PENDING'){
    body.innerHTML=`<p class="task-copy">${esc(s.message)}</p>`;
  }else if(s.state==='SETUP'){
    const [title,copy]=setupCopy();
    body.innerHTML=`<div class="task-caption">OPERATOR CHECK ${String(s.acknowledgements.length+1).padStart(2,'0')}</div><h4 class="task-title">${esc(title)}</h4><p class="task-copy">${esc(copy)}</p><ol class="check-list">${s.steps.map((step,i)=>`<li class="${i<s.acknowledgements.length?'checked':i===s.acknowledgements.length?'current':''}"><i>${i<s.acknowledgements.length?'✓':i+1}</i>${esc(step)}</li>`).join('')}</ol>`;
    button('調整完了・OK →','confirm','primary',{step:s.acknowledgements.length});
    const note=document.createElement('p');note.className='wait-note';note.textContent='OKを押すまで、この工程で待機します';$('actions').appendChild(note);
  }else if(s.state==='READY'){
    body.innerHTML='<div class="task-caption">READY TO MEASURE</div><h4 class="task-title">すべての確認が完了しました</h4><p class="task-copy">開始ボタンで今回の模擬試験を開始します。条件を変更する場合は、調整確認をやり直してください。</p>';
    button('▶ 計測開始','start');
  }else if(s.state==='RUNNING'){
    body.innerHTML=`<div class="task-caption">SIMULATED MEASUREMENT</div><h4 class="task-title">応答を記録しています</h4><div class="big-count"><span id="elapsed">${s.elapsed_s.toFixed(1)}</span> <small>/ ${s.config.duration_s.toFixed(1)} s</small></div><div class="progress-track"><div id="progress-bar"></div></div><p class="task-copy">計測終了後に模擬停止を確認し、原波形と解析結果を自動保存します。</p>`;
    button('■ 計測を停止する','stop','danger');button('通信断を模擬する','fault','quiet');
  }else if(s.state==='RESULT'||s.state==='ABORTED'){
    body.innerHTML=`<div class="task-caption">${s.state==='RESULT'?'MEASUREMENT SAVED':'MEASUREMENT INTERRUPTED'}</div><h4 class="task-title">${s.state==='RESULT'?'波形とパラメータを確認':'中断したデータを保存しました'}</h4><p class="task-copy">${esc(s.message)}</p><div class="state-detail">✓ 模擬停止を確認<br>✓ 原波形CSV・結果JSONを保存<br>${s.state==='RESULT'?'✓ 合成データの解析完了':'! 中断データは正常結果に含めません'}</div><div class="result-links"><a href="/api/runs/${s.run_id}/samples.csv">CSV ↓</a><a href="/api/runs/${s.run_id}/result.json">JSON ↓</a></div>`;
    if(s.state==='RESULT')button(s.test_index===s.tests.length-1?'全工程の結果を確認 →':'次の試験の準備へ →','next');
    button('調整からやり直す・再試験','retry','secondary');
  }else if(s.state==='COMPLETE'){
    body.innerHTML='<div class="task-caption">REPORT SAVED</div><h4 class="task-title">総合レポートを保存しました</h4><p class="task-copy">画面上部に全工程の結果を一覧表示しています。詳細レポートとPDFには、条件・指標・各試験の応答波形を掲載します。</p>';
  }else if(s.state==='SAVE_FAILED'){
    body.innerHTML=`<h4 class="task-title">保存を完了できませんでした</h4><p class="task-copy">${esc(s.message)}</p>`;button('保存を再試行','resave');
  }else{body.innerHTML='<p class="task-copy">停止確認・保存・解析を行っています。</p>';}
  if(!s.can_control){const note=document.createElement('p');note.className='wait-note';note.textContent='別の画面が操作中です。この画面は閲覧専用です。';$('actions').appendChild(note);}
}
function layout(){return {paper_bgcolor:'transparent',plot_bgcolor:'#fff',margin:{l:60,r:20,t:18,b:43},font:{family:'Segoe UI, Meiryo, sans-serif',size:10,color:'#839387'},showlegend:false,xaxis:{title:{text:'経過時間 [s]',font:{size:10}},gridcolor:'#edf1eb',zeroline:false,range:[0,state?.config.duration_s||4]},yaxis:{title:{text:state?.test.unit||'rad',font:{size:10}},gridcolor:'#edf1eb',zerolinecolor:'#e1e7df'},hovermode:'x unified',uirevision:state?.run_id||state?.revision};}
$('config-form').addEventListener('submit',e=>{e.preventDefault();action('configure',{config:{target:Number($('target').value),duration_s:Number($('duration').value),mass_g:Number($('mass').value),radius_mm:Number($('radius').value)}});});
function traces(rows){
  return ['指令','フィードバック','偏差'].map((name,i)=>({
    x:rows.map(r=>r[1]),y:rows.map(r=>r[i+2]),name,mode:'lines',
    yaxis:i===2?'y2':'y',line:{color:['#d99a43','#167565','#8058b4'][i],width:1.6,dash:i===0?'dash':'solid'}
  }));
}
function plotLayout(hw){
  const l=layout();
  l.margin.r=65;
  l.yaxis2={title:{text:'偏差'},overlaying:'y',side:'right',showgrid:false,zeroline:false};
  if(hw){
    l.yaxis.title.text='位置 [pulse]';l.xaxis.range=[0,(state.hardware?.target_count||4000)/1000];l.showlegend=true;
    l.legend={orientation:'h',y:1.16};l.margin.t=55;
  }
  return l;
}

let liveRun=null, buffer=[], plotted=0, plotNode, drawing=false, redraw=false;
let refresh=true, socket, reconnects=0, gaps=0, lastFrame=0;
function requestDraw(){
  redraw=true;
  if(drawing)return;
  drawing=true;
  requestAnimationFrame(async()=>{
    try{
      while(redraw){
        redraw=false;
        const hw=state.hardware, run=liveRun, rows=buffer;
        if(hw&&state.hardware_state!=='RUNNING')continue;
        const node=$(hw?'hw-plot':'chart');
        if(!node||!state.setup_complete||state.state==='COMPLETE')continue;
        if(!hw&&state.result&&!finalChart){
          const response=await fetch('/api/runs/'+run+'/samples.csv');
          if(!response.ok)throw Error('保存波形の取得に失敗しました。');
          const csv=(await response.text()).trim().split(/\r?\n/).slice(1).filter(Boolean).map(line=>line.split(',').map(Number));
          if(run!==liveRun||state.run_id!==run)continue;
          await Plotly.react(node,traces(csv),plotLayout(false),chartConfig);
          chartRun=run;plotNode=node;finalChart=true;chartReady=true;continue;
        }
        if(chartRun!==run||plotNode!==node||(!run&&node.layout?.uirevision!==state.revision)){
          chartRun=run;plotNode=node;plotted=0;finalChart=false;
          await Plotly.react(node,traces([]),plotLayout(hw),chartConfig);
          if(!hw)chartReady=true;
        }
        if(finalChart||rows!==buffer||plotted>=rows.length)continue;
        const batch=rows.slice(plotted);
        const data=traces(batch);
        await Plotly.extendTraces(node,{x:data.map(t=>t.x),y:data.map(t=>t.y)},[0,1,2]);
        plotted+=batch.length;
      }
    }catch(e){error(e.message);plotNode=null;}
    finally{drawing=false;}
  });
}
let lastReconnect=0;
function connectLive(){
  const ws=socket=new WebSocket((location.protocol==='https:'?'wss://':'ws://')+location.host+'/api/live');
  lastFrame=performance.now();
  function ack(){
    if(ws.readyState!==WebSocket.OPEN)return;
    ws.send(JSON.stringify({client,run:liveRun,after:buffer.length-1,refresh:refresh||busy}));
    refresh=false;
  }
  ws.onopen=()=>{refresh=true;ack();};
  ws.onmessage=event=>{
    if(socket!==ws)return;
    lastFrame=performance.now();
    const f=JSON.parse(event.data);
    if(busy){refresh=true;ack();return;}
    if(f.state){state=f.state;online=true;}
    if(!state||!online||f.run!==(state.hardware?.run_id??state.run_id)){
      refresh=true;ack();return;
    }
    if(liveRun!==f.run){
      liveRun=f.run;buffer=[];finalChart=false;gaps=0;
    }
    if(f.start!==buffer.length){
      gaps+=Math.abs(f.start-buffer.length);
      if(f.start===0){buffer=[];plotNode=null;}
      else{refresh=true;ack();return;}
    }
    for(const row of f.rows){
      if(row[0]!==buffer.length){gaps++;ws.close();return;}
      buffer.push(row);
    }
    ack();
    if(f.state)render();
    if(f.running&&state.hardware){
      state.hardware.count=f.total;state.hardware.last=f.last;renderHardware(state);
    }else if(f.running){
      $('sample-count').textContent=f.total.toLocaleString()+' samples';
      if($('elapsed'))$('elapsed').textContent=(f.total/1000).toFixed(1);
      if($('progress-bar'))$('progress-bar').style.width=100*f.total/(1000*state.config.duration_s)+'%';
    }
    $('stream-status').textContent='WebSocket · 往復 '+(f.rtt_ms??'—')+' ms · 未受信 '+(f.total-buffer.length)+' 点 · 欠番 '+gaps+' · 再接続 '+reconnects;
    if(f.state||f.rows.length)requestDraw();
  };
  ws.onclose=()=>{
    if(socket!==ws)return;
    online=false;renderKey='';render();
    $('stream-status').textContent='通信切断 · 再接続中';
    reconnects++;
    // Hidden tabs throttle timers (up to a minute), which AUTO would read as
    // the screen being gone: reconnect at once there.
    const now=performance.now(),quick=now-lastReconnect<1000;lastReconnect=now;
    if(document.hidden&&!quick)connectLive();else setTimeout(connectLive,250);
  };
}
// Close a silent socket; in a hidden tab only after 10 s, so a slow server
// step does not cost a reconnect that the browser may delay.
setInterval(()=>{if(socket&&performance.now()-lastFrame>(document.hidden?10000:1400)&&socket.readyState===WebSocket.OPEN)socket.close();},300);
document.addEventListener('visibilitychange',()=>{
  if(!document.hidden&&socket&&socket.readyState===WebSocket.CLOSED)connectLive();
});
connectLive();
function scanTable(r){
  const objects=Object.entries(r.details?.sdo_objects||{});
  if(!objects.length)return '<p>設定値は未取得です。下の読取エラーと機種の対応状況を確認してください。</p>';
  const count=objects.filter(([,x])=>x.raw_number!=null).length;
  return `<h4>今回の設定・リミット読取　${count} / ${objects.length} 件</h4>
    <p>「生値」は単位未確認です。未取得の項目は前回値で補いません。PP/PVの設定値はCSPの上限とは異なります。治具の安全上限は別途確認してください。</p>
    <div class="report-table-wrap"><table><thead><tr><th>設定項目</th><th>実機読取値</th><th>SDO</th></tr></thead>
    <tbody>${objects.map(([addr,x])=>`<tr><td>${esc(x.name)}</td><td>${x.value!=null?esc(x.value)+' '+esc(x.unit):x.raw_number!=null?esc(x.raw_number)+'（生値）':'未取得'}</td><td><code>${esc(addr)}</code></td></tr>`).join('')}</tbody></table></div>`;
}
function diagnostics(d){
  if(d.simulated)return '<p>'+esc(d.message)+'</p>';
  const hex=n=>'0x'+Number(n).toString(16).padStart(8,'0');
  const cells=o=>['vendor_id','product_code','revision'].map(k=>'<td>'+esc(o[k]??'—')+'</td>').join('');
  const expected=Object.fromEntries(Object.entries(d.expected||{}).map(([k,v])=>[k,hex(v)]));
  return `<details ${d.ok?'':'open'}><summary>${d.ok?'スキャン詳細・リミット・診断JSON':'機器の確認が必要です'}</summary><div class="diagnosis ${d.ok?'passed':'failed'}">
    <strong>${d.ok?'確認済み':'00で停止'} [${esc(d.code)}] ${esc(d.message)}</strong>
    <p>${esc(d.hint||'')}</p>
    <div>設定　${esc(d.profile)} ／ 検出 ${d.devices.length} 台</div>
    <div class="report-table-wrap"><table><thead><tr><th>照合</th><th>Vendor ID</th><th>Product Code</th><th>Revision</th><th>AL / Flag</th></tr></thead>
    <tbody><tr><td>期待値</td>${cells(expected)}<td>PREOP 等 / +</td></tr>
    ${d.devices.map(x=>`<tr><td>検出 ${esc(x.master)}:${esc(x.position)}</td>${cells(x)}<td>${esc(x.state)} / ${esc(x.flag)}</td></tr>`).join('')}</tbody></table></div>
    ${(d.inventory||[]).map(r=>`<section><h3>${esc(r.name)} ／ ${esc(r.asset)}</h3>
      <code>${esc(r.key)}</code>　${esc(r.details?.reader||"IgH CLI")}　<a href="/api/scans/${r.scan}">個体スキャンJSON ↓</a>
      <p>${r.known?'登録済み':'新規モデル生成・試験非対応'}　${d.ok?'':'現在は開始不可'}</p>
      <p>${['01 通信','02 保持','03 相対移動'].map((n,i)=>n+' '+(r.tests.includes(['communication','hold','relative_move'][i])?(i?'条件確認が必要':'対応'):'非対応')).join(' ／ ')}</p>
      ${scanTable(r)}
      <details><summary>機種共通値との差分 ${r.differences.length} 件・取得値・読取エラー ${r.read_errors.length} 件</summary>
      <pre>${esc(JSON.stringify({差分:r.differences,詳細:r.details,読取エラー:r.read_errors},null,2))}</pre></details></section>`).join('')}
    <details ${d.ok?'':'open'}><summary>機器一覧の診断ログ ／ slaves 終了コード ${esc(d.exit_code??'—')}</summary>
    <pre>${esc([d.host,d.checked_at,d.executable,d.command,d.raw||'出力なし'].join('\n'))}</pre></details>
    <button class="button secondary" id="diagnostic-download">診断JSONを保存</button></div></details>`;
}

// The demo runs the same IgH path on a simulated axis: backend 'igh', simulated true.
const runMode=s=>s.simulated?'demo':s.backend;
function renderCommissioning(s){
  if($('backend').dataset.current!==runMode(s)){$('backend').value=runMode(s);$('backend').dataset.current=runMode(s);}
  const fixtures=$('fixture-id');
  const fixtureKey=JSON.stringify(s.fixtures);
  if(fixtures.dataset.key!==fixtureKey){
    fixtures.dataset.key=fixtureKey;
    fixtures.innerHTML='<option value="">無負荷・アームなし</option>'+s.fixtures.map(f=>`<option value="${esc(f.id)}">${esc(f.name)}</option>`).join('');
  }
  if($('expert').dataset.mode!==s.backend){
    $('expert').dataset.mode=s.backend;
    $('expert').open=s.backend==='demo';
    $('expert').querySelector('summary').hidden=s.backend==='demo';
  }
  const locked=!!s.turn_start||busy||!online||!s.can_control||['RUNNING','SAVING','SAVE_FAILED'].includes(s.state);
  $('apply-backend').disabled=locked;$('backend').disabled=locked;
  $('discover').disabled=$('backend').value!==runMode(s)||locked||s.setup_complete;
  $('setup-confirm').textContent=s.backend==='demo'?'確認完了・OK → 01へ':'任意 · 01の通信確認へ';
  $('setup-confirm').disabled=$('backend').value!==runMode(s)||locked||s.setup_complete||(s.backend==='igh'&&!s.discovery?.ok);
  $('scan-options').hidden=s.backend==='demo'||s.setup_complete;
  $('fixture-select').hidden=!s.fixtures.length;
  $('feedback-rpm').disabled=$('min-rpm').disabled=$('discover').disabled;
  $('speed-settings').hidden=!s.discovery?.ok||!!fixtures.value;
  const feedbackDirty=!!s.auto_offer&&($('feedback-rpm').value!==s.auto_offer.feedback_rpm||$('min-rpm').value!==(s.auto_offer.min_rpm||'')||!s.auto_offer.characterize);
  fixtures.disabled=$('discover').disabled;
  const f=s.fixtures.find(item=>item.id===fixtures.value);
  $('scan-target').textContent=(f?f.name:'無負荷')+' · 01–13 自動計測';
  $('fixture-guide').hidden=!f;
  $('fixture-guide').textContent=f?`交換時は停止・電源隔離を確認。アーム ${f.arm} ／ ハブ ${f.hub} ／ ${f.mass_g} g・半径 ${f.radius_mm} mm ／ ${f.mounting} ／ 許容 ${f.max_load_g} g・${f.max_velocity_pps} pulse/s`:'アーム・おもりなし。交換時は停止と電源隔離を確認してください。';
  const scanned=s.discovery?.inventory?.[0];
  if(scanned && s.discovery.devices.length===1 && s.backend==='igh'){
    const disabledBeforeEdit=$('setup-confirm').disabled;
    const checkScan=()=>{
      const dirty=feedbackDirty||!!s.auto_offer&&fixtures.value!==(s.auto_offer.fixture?.id||'');
      $('setup-confirm').disabled=disabledBeforeEdit||dirty;
      $('auto-start').disabled=$('setup-confirm').disabled;
      $('discover').textContent=dirty?'変更を反映して再スキャン':busy?'処理中…':'スキャン';
    };

    checkScan();
  }else{
    $('discover').textContent=busy?'処理中…':'スキャン';

  }
  if(!s.discovery&&s.backend==='igh'&&$('scan-options').dataset.reset!=='yes'){
    fixtures.value=$('feedback-rpm').value=$('min-rpm').value='';
    $('scan-options').dataset.reset='yes';
  }
  if(s.discovery)$('scan-options').dataset.reset='';
  $('discover').hidden=s.backend==='demo'||!!s.turn_start;
  $('backend').querySelector('[value=igh]').disabled=!s.igh?.available;
  $('backend').querySelector('[value=igh]').hidden=!s.igh?.available;
  $('backend-availability').textContent=s.igh?.reason||'';
  $('setup-guide').hidden=s.backend==='demo'||!!s.simulated||!!s.turn_start;
  $('setup-confirm').hidden=!!s.turn_start;
  $('setup-reset').hidden=!s.setup_complete;
  if(s.turn_start)$('scan-options').hidden=true;
  $('setup-reset').disabled=locked||!s.setup_complete;
  $('setup-status').textContent=s.setup_complete?'確認完了':'未完了';
  if($('setup-guide').dataset.completed!==String(s.setup_complete)){$('setup-guide').open=false;$('setup-guide').dataset.completed=String(s.setup_complete);}
  const d=s.discovery;
  const key=JSON.stringify([s.backend,d]);
  if($('discovery-result').dataset.key!==key){
    $('discovery-result').dataset.key=key;
    $('discovery-result').innerHTML=d?diagnostics(d):s.backend==='demo'?'<p>デモでは機器確認を省略できます。「確認完了・OK」で01へ進んでください。</p>':'<p>「停止を確認してスキャン」を押してMaster 0を読み取ってください。</p>';
    if($('diagnostic-download'))$('diagnostic-download').onclick=()=>{
      const link=document.createElement('a');
      link.href=URL.createObjectURL(new Blob([JSON.stringify(d,null,2)],{type:'application/json'}));
      link.download='MotorLab-00.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
  }
  const pending=$('backend').value!==runMode(s);
  $('apply-backend').hidden=!pending;
  $('apply-backend').closest('.backend-controls').nextElementSibling.hidden=!pending;
  $('backend-availability').hidden=!pending&&s.igh?.available;
  $('setup-status').textContent=!online?'通信切断':!s.can_control?'閲覧専用':pending?'「モードを適用」を押してください':busy?'確認中…':s.setup_complete?'確認完了':d?.ok?'OK待ち':d?'確認失敗 · '+d.code:'未確認';
  $('discovery-result').hidden=pending||!!s.turn_start;
  $('profile-options').hidden=pending||!!s.turn_start||!s.hold_setup||!d?.ok;
  if($('profile-options').hidden)$('profile-options').open=false;
  if(s.turn_start)$('setup-status').textContent='手回し測定中';
  else if(d?.ok&&s.backend==='igh')$('setup-status').textContent='スキャン完了';
  else if(d&&!d.ok&&!pending&&!busy&&online)$('setup-status').textContent='00で停止 · '+d.code;
  handTurn(s,pending);
  $('turn-panel').hidden=!s.turn_start;
  $('expert').hidden=s.backend==='igh';
  if(s.turn_start||s.turn_result)$('turn-panel').open=true;
  const plan=s.auto_offer;
  $('auto-plan').hidden=!plan||pending||s.setup_complete||!!s.turn_start;
  $('setup-card').classList.toggle('has-scan',!$('auto-plan').hidden);
  if(plan){
    const m=plan.motion;
    const v=plan.motor_velocity;
    $('motor-velocity').textContent='';
    const ready=!!(plan.characterize&&m);
    $('auto-start').hidden=!ready;
    $('auto-title').textContent=ready?'おまかせ計測 · 準備完了':'おまかせ計測 · 開始できません';
    $('auto-plan').classList.toggle('communication-only',!m);
    $('auto-start').disabled=$('setup-confirm').disabled;
    const rpm=n=>(n*60/m.pulses_per_rev).toFixed(1)+' rpm';
    $('auto-range').innerHTML=ready?`
      <div class="spec-strip">
        <div>最低rpm<strong>${rpm(plan.min_rpm_pps)}</strong></div>
        <div>最高rpm<strong>${rpm(plan.max_rpm_pps)}</strong></div>
        <div>分解能<strong>${m.pulses_per_rev} pulse/rev ／ エンコーダ ${m.encoder_per_rev} count/rev</strong></div>
        <div>リミッタ<strong>解除</strong></div>
      </div>
      <p>01 通信 → 02 保持 → 静特性 03–05 → 速度 06–08 → 動特性 09–10 → 同定・検証 11–13。動いた試験は元の位置に戻ります。不合格の試験は記録して次へ進みます。停止は画面の停止ボタンか非常停止で。</p>`:
      esc(plan.characterize?[plan.reason,plan.guidance].filter(Boolean).join(" ／ "):'今回の条件で再スキャンしてください。');
    $('auto-start').textContent='計測開始';
    renderTestBoxes(plan);
    $('test-select').hidden=!ready;
    $('level-select').hidden=$('auto-estimate').hidden=!ready;
    $('load-choice').hidden=!ready;
    if(!$('load-inputs').dataset.init){$('load-inputs').dataset.init=1;showLoadInputs();}
    $('auto-start').onclick=()=>{
      const load=selectedLoad(); if(!load)return;
      localStorage.removeItem('motorlab-next-load');
      action('auto_start',{auto_token:plan.token,tests:selectedTests(),level:selectedLevel(),load});
    };
  }
  setupProfile(s,pending||!!s.turn_start);
  if(pending)$('backend-availability').textContent='選択したモードはまだ適用されていません。上の「モードを適用」を押してください。';
  document.querySelector('.content-grid').hidden=!s.setup_complete||s.backend==='igh';
  $('phase-list').hidden=!s.setup_complete||(s.backend==='igh'&&!s.automatic);
  const real=s.backend==='igh'&&!s.simulated;
  document.querySelector('.demo-badge').textContent=real?'IgH · EtherCAT':'SIMULATED';
  document.querySelector('.demo-notice').textContent=real?(s.setup_complete?s.message:'IgHモード：CM4上の機器情報を読み取ります。機器確認が完了するまで01へ進めません。'):'DEMO：実機と同じ自動計測（00 スキャン → 01〜13 → 14 結果 → おもり2段）を模擬軸で行います。結果は合成データで、実機の検出・運転は行いません。';
  document.querySelector('.device-id').innerHTML=real?`<span>DUT / 接続確認対象</span><strong>${esc(d?.devices?.[0]?.name||'未識別')}</strong><small>CM4 / 単軸 CSP</small>`:'<span>DUT / 模擬軸</span><strong>TLC57-E 相当 · DEMO</strong><small>40 Hz・減衰比0.7・むだ時間2 ms の模擬位置ループ</small>';
  document.querySelector('.page-footer').lastElementChild.textContent=real?'IgH · CSP':'SIMULATED · NO PHYSICAL I/O';
  document.querySelector('.sidebar-bottom').textContent=real?'IgH EtherCAT / 実機試験':'デモ / 模擬軸・合成データ';
}
$('backend').addEventListener('change',()=>{if(state)renderCommissioning(state);});
$('apply-backend').addEventListener('click',()=>action('backend',{backend:$('backend').value}));
$('fixture-id').onchange=()=>{
  $('feedback-rpm').value='';
  renderCommissioning(state);
};
$('feedback-rpm').oninput=$('min-rpm').oninput=()=>renderCommissioning(state);
$('discover').addEventListener('click',()=>$('feedback-rpm').reportValidity()&&$('min-rpm').reportValidity()&&action('discover',{characterize:true,one_rev:true,feedback_rpm:$('feedback-rpm').value,min_rpm:$('min-rpm').value,fixture_id:$('fixture-id').value}));
$('setup-confirm').addEventListener('click',()=>action('setup_confirm'));
let autoPlan=null;
function renderTestBoxes(plan){
  const box=$('test-boxes');
  autoPlan=plan;
  if(box.dataset.token!==plan.token){
    box.dataset.token=plan.token;
    const chosen=document.querySelector('#level-select input:checked')?.value||plan.level;
    $('level-select').innerHTML=(plan.levels||[]).map(l=>`<label><input type="radio" name="auto-level" value="${esc(l.key)}" ${l.key===chosen?'checked':''}><span>${esc(l.label)}</span></label>`).join('');
    $('level-select').querySelectorAll('input').forEach(x=>x.onchange=countTests);
    box.innerHTML=(plan.test_options||[]).map(o=>`<label><input type="checkbox" value="${esc(o.key)}" ${(plan.tests||[]).includes(o.key)?'checked':''}> ${esc(o.name)}</label>`).join('');
    box.querySelectorAll('input').forEach(x=>x.onchange=countTests);
  }
  countTests();
}
function selectedTests(){return [...$('test-boxes').querySelectorAll('input:checked')].map(x=>x.value);}
function selectedLevel(){return document.querySelector('#level-select input:checked')?.value;}
// 負荷: 無負荷 → 左右対称おもり → 片側おもり (the demo's order). Mass and radius are typed by the operator.
function selectedLoad(){
  const kind=document.querySelector('#load-select input:checked')?.value||'none';
  if(kind==='none')return {kind};
  for(const id of ['load-mass','load-radius'])if(!$(id).reportValidity())return null;
  localStorage.setItem('motorlab-load-'+kind,JSON.stringify({mass:$('load-mass').value,radius:$('load-radius').value}));
  return {kind,mass_g:Number($('load-mass').value),radius_mm:Number($('load-radius').value)};
}
function showLoadInputs(){
  const kind=document.querySelector('#load-select input:checked')?.value||'none';
  $('load-inputs').hidden=kind==='none';
  $('load-mass').required=$('load-radius').required=kind!=='none';
  $('load-mass-label').textContent=kind==='symmetric'?'おもり質量（片側1個あたり）':'おもり質量';
  const saved=JSON.parse(localStorage.getItem('motorlab-load-'+kind)||'null');
  if(saved){$('load-mass').value=saved.mass;$('load-radius').value=saved.radius;}
  drawLoadGuide();
}
function drawLoadGuide(){
  const kind=document.querySelector('#load-select input:checked')?.value||'none';
  $('load-flow').innerHTML=loadFlow([kind,kind==='none'?'試験':'準備・入力']);
  $('load-figure').innerHTML=kind==='none'?`<div class="load-prep"><div class="load-prep-art">${loadDiagram('none')}</div><ol><li>アーム・おもりを外した無負荷で始めます。</li><li>「計測開始」で01〜13を全部行い、14 結果へ進みます。</li><li>結果を見たら、14 の「次：左右対称おもり」で準備に進みます。</li></ol></div>`
    :loadPrep(kind,$('load-mass').value,$('load-radius').value);
}
['load-mass','load-radius'].forEach(id=>$(id).addEventListener('input',drawLoadGuide));
function chooseLoad(kind){
  const input=document.querySelector(`#load-select input[value="${kind}"]`);
  if(input){input.checked=true;showLoadInputs();}
}
document.querySelectorAll('#load-select input').forEach(x=>x.addEventListener('change',showLoadInputs));
{const next=localStorage.getItem('motorlab-next-load');if(next)chooseLoad(next);}
function countTests(){
  $('test-count').textContent=`${selectedTests().length} / ${$('test-boxes').querySelectorAll('input').length}`;
  const lv=(autoPlan?.levels||[]).find(l=>l.key===selectedLevel());
  if(!lv){$('auto-estimate').textContent='';return;}
  let runs=0,sec=autoPlan.fixed_seconds||0;
  for(const k of selectedTests()){const e=lv.estimate[k];if(e){runs+=e[0];sec+=e[1];}}
  $('auto-estimate').textContent=`${lv.label}：約 ${runs} 走・約 ${Math.max(1,Math.round(sec/60))} 分（08は最大で計算。1走あたり起動・保存の約4秒を含む）`;
}
$('tests-all').onclick=()=>{$('test-boxes').querySelectorAll('input').forEach(x=>x.checked=true);countTests();};
$('tests-none').onclick=()=>{$('test-boxes').querySelectorAll('input').forEach(x=>x.checked=false);countTests();};
$('setup-reset').addEventListener('click',()=>action('setup_reset'));

function renderPage(s){
  const setup=!s.setup_complete, complete=s.state==='COMPLETE';
  const results=!!s.automatic&&!s.automatic.active;
  const path=results?(s.automatic.saved?'/results/'+s.automatic.id:'/results'):s.hardware?'/hardware':setup?'/setup':complete?'/summary':'/tests/'+s.test.id;
  const title=s.automatic?(s.automatic.active?'自動計測 · '+s.automatic.label:'14 · 結果'+(s.automatic.load&&s.automatic.load.kind!=='none'?'（'+({symmetric:'左右対称おもり',single:'片側おもり'})[s.automatic.load.kind]+'）':'')+(s.automatic.completed?'':'（中断）')):s.hardware?(s.hardware.series?experimentTitle(s.hardware):'0'+(s.hardware.kind+1)+' · 実機 · '+s.hardware.names[s.hardware.kind]):setup?'00 · セットアップ・機器確認':complete?'全工程の結果一覧':String(s.test_index+1).padStart(2,'0')+' · '+s.test.name;
  if(location.pathname!==path)history.replaceState(null,'',path);
  if(pagePath!==path||document.title!==title+' | MotorLab'){
    pagePath=path;
    document.title=title+' | MotorLab';
    document.querySelector('.page-heading h1').textContent=title;
    document.querySelector('.page-heading p').textContent=results?'グラフ・同定モデル・システムモデルを確認し、JSONをダウンロードできます。':s.automatic?'承認した範囲で計測します。停止後の自動再始動はありません。':s.hardware?'無負荷で通信・保持・位置応答を確認します。':setup?'実行モードを選択し、試験を準備します。':complete?'各試験の結果を確認し、レポートを保存できます。':s.test.purpose;
    $('page-breadcrumb').textContent=title;
    if(!s.automatic?.active||s.automatic.step===1||results)window.scrollTo(0,0);
    if(chartReady&&!setup&&!complete&&!s.hardware)requestAnimationFrame(()=>Plotly.Plots.resize('chart'));
  }
  document.querySelector('.commissioning-panel').hidden=!setup;
  document.querySelector('.content-grid').hidden=setup||complete||s.backend==='igh';
  document.body.classList.toggle('auto-mode',!!s.automatic);
  $('phase-list').hidden=setup||complete||(s.backend==='igh'&&!s.automatic);
  $('summary-actions').hidden=!complete;
  $('summary-restart').disabled=busy||!online||!s.can_control;
  $('page-navigation').hidden=setup||complete;
  $('return-setup').disabled=s.automatic?.active||s.hardware_state==='RUNNING'||busy||!online||!s.can_control||['RUNNING','SAVING','SAVE_FAILED'].includes(s.state);
  $('hardware-pending').hidden=s.state!=='HARDWARE_PENDING';
  $('auto-archive').hidden=!!state.automatic?.active;
  renderHardware(s);
}
$('return-setup').addEventListener('click',()=>action('setup_reset'));
$('summary-restart').addEventListener('click',()=>action('restart'));
window.addEventListener('popstate',()=>{if(state)render();});
let hardwareKey = '';
function renderHardware(s){
  const h=s.hardware, panel=$('hardware-pending');
  if(!h){hardwareKey='';panel.replaceChildren();return;}
  panel.classList.toggle('auto-console',!!s.automatic);
  const running=s.hardware_state==='RUNNING';
  const key=[s.revision,s.hardware_state,s.can_control,busy,online,h.message,h.problem,h.socket_path,s.discovery?.profile,h.blocked].join('|');
  if(s.automatic){
    const a=s.automatic;
    if(key!==hardwareKey){
      hardwareKey=key;
      const failed=!a.active&&!a.completed;
      const c=a.conditions||{};
      const rev=a.pulses_per_rev;
      const rpm=x=>rev?(x*60/rev).toPrecision(4)+' rpm':x+' pulse/s';
      const params=[c.amplitude&&`振幅 ${c.amplitude} pulse`,c.rate&&`速度 ${rpm(c.rate)}`,c.f0_mhz&&`${c.f0_mhz/1000}${c.f1_mhz!==c.f0_mhz?' → '+c.f1_mhz/1000:''} Hz`,c.duration&&`信号 ${c.duration} ms`,c.samples&&`${c.samples} 点`].filter(Boolean).join(' ／ ');
      const done=a.route.filter(n=>{const k=Object.keys(a.names).find(k=>a.names[k].startsWith(String(n).padStart(2,'0')));return ['done','failed','skipped'].includes(a.status[k]);}).length;
      const labels={ethercat:'EtherCAT',measured:'計測',derived:'導出',identified:'同定・検証済',candidate:'同定（一致度は目安未満・参考）',unknown:'未取得',not_derivable:'算出不可',load_test:'おもり試験から推定',none:'検出なし',not_applicable:'該当なし'};
      const show=v=>v==null?'—':typeof v==='number'?Number(v.toPrecision(5)):typeof v==='object'?JSON.stringify(v).slice(0,90)+(JSON.stringify(v).length>90?'…':''):v;
      const model=(a.system_model||[]).filter(x=>!x.key.startsWith('sdo:')&&x.key!=='object_dictionary'&&x.source!=='not_derivable');
      const modelTable=`<section class="panel auto-results"><h3>システムモデル（計測・導出・同定）</h3>
        <div class="report-table-wrap"><table class="model-table"><thead><tr><th>項目</th><th>値</th><th>単位</th><th>取得元</th></tr></thead><tbody>
        ${model.map(x=>`<tr><td>${esc(x.name)}</td><td>${esc(show(x.value))}</td><td>${esc(x.unit||'')}</td><td>${labels[x.source]||esc(x.source)}${['none','not_applicable','unknown'].includes(x.source)&&x.detail?'<small class="model-why">'+esc(x.detail)+'</small>':''}</td></tr>`).join('')}
        </tbody></table></div>
        ${a.failures.length?'<details><summary>アラーム・目安に届かなかった走行 '+a.failures.length+' 件（値は記録済み）</summary>'+a.failures.map(f=>'<p>'+esc(f.label)+' ／ '+esc(f.reason)+'</p>').join('')+'</details>':''}
        ${a.skipped.length?'<details><summary>省略・注記</summary>'+a.skipped.map(x=>'<p>'+esc(x)+'</p>').join('')+'</details>':''}
        </section>`;
      const historyList=`<details class="panel auto-history"><summary>全走行・データ出力　${a.history.length} 件</summary>
        ${a.history.map((item,i)=>{
          const url='/api/runs/'+item.run+'/';
          return `<p>${i+1}. <strong>${esc(item.label)}</strong> ${item.ok?'':'（NG）'}　位置幅 ${item.summary?.span??'—'} pulse ／ 最大偏差 ${item.summary?.error??'—'} pulse
            <a href="${url}samples.csv">CSV</a> · <a href="${url}result.json">JSON</a></p>`;
        }).join('')}</details>`;
      const wave=`<section class="panel chart-panel"><div class="panel-title"><h3>応答波形</h3><span class="counter">${running?'LIVE':'記録波形'}</span></div>
        <div id="hw-plot"></div><div class="chart-footer" id="hw-data"></div></section>
        <section class="metrics" id="axis-values"></section>`;
      if(a.active){
        panel.innerHTML=`<div class="auto-grid"><aside class="panel auto-controls">
        <div class="panel-title"><h3>計測中</h3><span class="counter">AUTO</span></div>
        <button class="button danger full" id="auto-stop">■　計測を停止</button>
        <p id="drive-status"></p>
        <h2>${esc(a.message)}</h2>
        <div class="auto-progress"><span>試験</span><progress value="${done}" max="${a.route.length}"></progress><b>${done} / ${a.route.length}</b></div>
        ${a.runs_planned?`<div class="auto-progress"><span>走行</span><progress value="${a.runs_in_test}" max="${a.runs_planned}"></progress><b>${a.runs_in_test} / ${a.runs_exact?'':'最大 '}${a.runs_planned}</b></div>`:''}
        ${a.batch_planned?`<div class="auto-progress"><span>全体</span><progress value="${a.batch_runs}" max="${a.batch_planned}"></progress><b>${a.batch_runs} / ${a.batch_planned} 走</b></div>`:''}
        <p><strong>${esc(a.label)}</strong><br>${esc(params)}</p>
        <p>細かさ ${esc(a.level||'')} ／ 最低 ${rpm(a.min_rpm_pps)} ／ 最高 ${rpm(a.max_rpm_pps)}</p>
        ${a.failures.length?`<p>アラーム・注意の走行 ${a.failures.length} 件（記録して続行）</p>`:''}
        </aside><div class="auto-main">${wave}</div></div>${modelTable}${historyList}`;
      }else{
        // 14: results page after 13 (or after an interruption).
        const item=k=>(a.system_model||[]).find(x=>x.key===k)||{};
        const num=(k,d=3)=>{const v=item(k).value;return typeof v==='number'?Number(v.toPrecision(d)):'—';};
        // 12 as information: how well the model predicts unseen runs.
        const vr=a.summaries?.validate?.min_r2, thr=a.summaries?.validate?.threshold_r2??.9;
        const verdict=vr==null?['未検証','—','none']:vr<thr?[`目安 ${thr} 未満・参考値`,vr.toFixed(3),'warn']:vr>=.95?['良い',vr.toFixed(3),'ok']:['おおむね合う',vr.toFixed(3),'ok'];
        const mark={done:'✓',failed:'△',skipped:'–',interrupted:'■'};
        const keys=['comm','hold',...a.tests];
        const when=a.finished_at||a.saved_at||new Date().toISOString();
        const device=(h&&h.names&&h.names.length)?h.names.join('・'):'';
        panel.innerHTML=`<header class="print-only print-head"><div><b>MotorLab 計測結果</b>（14 結果）</div>
          <div>${esc(String(when).replace('T',' ').slice(0,19))}${device?' ／ '+esc(device):''} ／ ${esc(a.id)}</div></header>
        <section class="panel results-head">
          <div class="results-verdict ${verdict[2]}"><span>モデル一致度 R²</span><strong>${verdict[1]}</strong><small>${verdict[0]}</small></div>
          <div class="results-summary">
            ${failed?'<div class="auto-failure" role="alert">'+esc([a.failure_class,a.message].filter(Boolean).join(" ／ "))+'</div>':'<h2>'+esc(a.message)+'</h2>'}
            ${a.simulated?'<p class="results-demo">デモ（模擬軸）の合成データです。実測値ではありません。</p>':''}<p class="results-load">負荷：<b>${esc(a.load_label||'無負荷')}</b></p>
            <p class="results-tf">${esc(item('transfer_function').value||'同定モデルなし')}</p>
            <p>細かさ ${esc(a.level||'')} ／ 最低 ${rpm(a.min_rpm_pps)} ／ 最高 ${rpm(a.max_rpm_pps)} ／ 走行 ${a.batch_runs} 本${a.failures.length?' ／ アラーム・注意の走行 '+a.failures.length+' 件':''}</p>
            <p id="drive-status"></p>
          </div>
          <div class="downloads">
            ${a.saved?'<button class="button secondary" id="results-close">× 閉じる（現在の画面へ）</button>':''}
            <a class="button secondary" href="/api/runs/${a.id}/results.pdf" download="MotorLab_${a.id}.pdf">PDF（グラフ付き）↓</a>
            <button class="button secondary" id="results-print">印刷 ⎙</button>
            <a class="button primary" href="/api/runs/${a.id}/motor_model.json" download="motor_model_${a.id}.json">モデルJSON（制御設計用）↓</a>
            <a class="button secondary" href="/api/runs/${a.id}/System_Model.json" download="System_Model_${a.id}.json">System_Model.json ↓</a>
            <a class="button secondary" href="/api/runs/${a.id}/plots.json" download="plots_${a.id}.json">グラフデータ ↓</a>
            <a class="button secondary" href="/api/runs/${a.id}/report.html" target="_blank" rel="noopener">レポート ↗</a>
          </div></section>
        <section class="metrics results-metrics">
          ${[['位置制御帯域',num('bandwidth'),'Hz'],['むだ時間',num('delay')==='—'?'—':Number((item('delay').value*1000).toPrecision(3)),'ms'],
             ['最高安定速度',num('max_stable_speed',4),'rpm'],['最大加速度',num('max_acceleration'),'rev/s²'],
             ['固有周波数',num('natural_frequency'),'Hz'],['減衰比',num('damping_ratio'),''],
             ['検証 R²',num('validation',4),''],['再現性',num('repeatability'),'pulse']]
            .map(([n,v,u])=>`<div class="metric"><div class="metric-label">${n}</div><div class="metric-value">${v}<small>${u}</small></div></div>`).join('')}
        </section>
        <section class="panel results-tests"><h3>試験の結果</h3><p class="tiny">△ は目安に届かなかった試験です。値はすべて記録・表示しています。</p><ul>${keys.map(k=>{const st=a.status[k];
          const notes=a.failures.filter(f=>f.test===k).length;
          return `<li class="st-${st||'none'}"><b>${mark[st]||'·'}</b><div><strong>${esc(a.names[k])}</strong>
            <small>${esc((a.briefs||{})[k]||(st==='skipped'?'省略':''))}${notes?` ／ アラーム・注意の走行 ${notes} 件`:''}</small></div></li>`;}).join('')}</ul></section>
        <section class="panel results-loads" id="results-loads" data-batch="${a.id}"><h3>負荷による違い</h3><p class="tiny">読み込み中…</p></section>
        <section class="panel auto-plots"><div class="panel-title"><h3>結果グラフ</h3></div>
          <div class="plot-grid" id="result-plots" data-batch="${a.id}"><p class="tiny">グラフを読み込み中…</p></div></section>
        ${modelTable}
        <details class="panel results-wave"><summary>最後の走行の波形</summary>${wave}</details>
        ${historyList}`;
      }
      if(!a.active){drawResultPlots(a.id);drawLoadComparison(a.id);}
      if(a.saved)$('results-close').onclick=closeSavedResult;
      if(!a.active)$('results-print').onclick=printResults;
      if(!running&&h.run_id&&h.count&&!h.save_error)showSavedWave(h.run_id);
      else if(!running)$('hw-plot').textContent='記録波形はありません';
      if(a.active){
        $('auto-stop').disabled=!s.can_control;
        $('auto-stop').onclick=()=>action('auto_stop');
      }
    }
    let diagnostic=a.drive_status?.label??'未取得';
    if(running){
      const frame=h.last;
      diagnostic='有効なPDO待ち';
      if(online&&frame&&frame[8]>0){
        const sw=frame[5],err=frame[7];
        const hex=n=>'0x'+n.toString(16).toUpperCase().padStart(4,'0');
        diagnostic=((sw&8)||err?'異常検出':'最新サンプルに異常なし')+((sw&128)?'（警告あり）':'')+
          ' ／ 6041h='+hex(sw)+'・603Fh='+hex(err);
      }
    }
    $('drive-status').textContent='スレーブ診断　'+diagnostic;
    const row=h.last;
    $('axis-values').innerHTML=[['指令位置',row?.[2],'pulse'],['実位置',row?.[3],'pulse'],['実速度',row?.[4],'pulse/s'],['偏差',row?row[2]-row[3]:null,'pulse']].map(([name,v,unit])=>`<div class="metric"><div class="metric-label">${name}</div><div class="metric-value">${v??'—'}<small>${unit}</small></div></div>`).join('');
    $('hw-data').textContent=running?`${h.count} / ${h.target_count} samples　${h.last?'位置 '+h.last[3]+' pulse':'通信確立待ち'}`:h.stop;
    return;
  }
  if(key!==hardwareKey){
    const blocked=!online?'WebSocket切断中。自動再接続を待っています。':
      !s.can_control?'閲覧専用です。操作中の別タブを閉じると、試験停止中は約5秒で操作可能になります。':h.problem;
    const guide=h.kind===1 && s.hardware_state==='SETUP' && !h.blocked && online && s.can_control &&
      /allow_enable|pulses_per_rev|max_/.test(h.problem);
    const hold=h.kind===1, seconds=h.target_count/1000;
    const more=hold && s.hardware_state==='RESULT' && h.hold_index<h.hold_counts.length-1;
    const next=h.kind===0&&s.hardware_state==='SETUP'&&!blocked?'無負荷・固定・独立停止を確認して、通信試験を開始してください。':h.kind===2&&h.session_hold&&h.motion_candidate?.values&&s.hardware_state==='SETUP'?'移動条件の候補を確認してください。まだ運転しません。':guide?'下の4つの手順で機器設定を準備してください。':blocked|| (busy?'処理中…':s.hardware_state==='SETUP'?'下の条件を確認し、OKを押してください。':
      s.hardware_state==='READY'?'確認完了。下の開始ボタンで試験を開始します。':
      more?'停止確認済み。実機と波形を確認して03へ進めます。保持時間の延長は任意です。':
      s.hardware_state==='RESULT'&&h.kind<h.names.length-1?'計測完了。次の試験を選択できます。':h.message);
    hardwareKey=key;
    panel.innerHTML=`<div class="eyebrow">${esc(h.model_ref?.asset||'DUT')} · IgH / CSP</div>
    <h2>実機試験 · ${esc(experimentTitle(h))}</h2>
    <div id="hw-select" class="backend-controls"></div>
    <div class="diagnosis ${blocked?'failed':'passed'}" role="status">
      <strong>${esc(next)}</strong>
      ${h.rejection?`<p role="alert">${esc(h.rejection)}</p>`:''}
      ${h.hold_candidate?'<p>保持ファイルの数値は転記しません。今回の実機値と設備の上限を確認してください。</p>':''}
      <div>機器設定　<code>${h.session_motion?'今回の移動条件を反映済み':h.session_hold?'今回の工程02に反映済み':esc(s.discovery?.profile||'未指定')}</code></div>
      ${h.kind===2&&h.session_hold?'<p>移動条件の確認と承認が必要です。</p>':''}
      <div>Pythonの接続先　<code>${esc(h.socket_path)}</code></div>
      ${!guide&&!running&&blocked&&!h.blocked?'<button type="button" id="hw-refresh" class="button secondary">状態を再確認</button>':''}
    </div>
    ${h.kind===1 && !running && !h.blocked?`<p class="diagnosis">工程02は SW=0x0231 からも励磁します。軸を無負荷にし、固定・保護・独立停止を確認してください。現在位置を保ち、保持中のデータを${seconds}秒分記録します。終了時の運転許可OFFは電源遮断を意味しません。</p>`:''}
    ${hold&&!guide&&s.hardware_state==="SETUP"?restReference(h.rest_reference):""}
    ${hold&&!guide?`<ol class="hold-steps" aria-label="保持時間">${h.hold_counts.map((n,i)=>
        `<li ${i===h.hold_index?'aria-current="step"':''}>${i<h.hold_index || (i===h.hold_index&&s.hardware_state==='RESULT')?'✓ ':''}${n/1000} 秒</li>`).join('')}</ol>
      <p>各段階で停止します。時間を延ばしても移動指令はゼロのままです。${h.staged?'確認済みの最大値まで、段階ごとに監視上限が変わります。次の値を確認してからOKを押してください。':'監視上限は固定です。'}</p>
      ${h.summary?`<p class="diagnosis">記録 ${h.count}点 ／ 位置の振れ幅 ${h.summary.span} pulse ／ 最大偏差 ${h.summary.error} pulse ／ 最大速度 ${h.summary.speed} pulse/s</p>`:''}`:''}
    <details id="hold-editor" hidden><summary>今回の工程02の設定を変更する</summary><div id="hold-guide" class="hold-guide"></div></details>
    <p>無負荷専用。通信試験ではOPへ移行し、制御語をゼロに保ちます。電圧がかかっている場合があります。独立した非常停止を用意してください。</p>
    ${hold&&!guide&&h.effective_limits?holdTable(h.profile,h.staged,h.hold_index):''}
    ${h.kind&&!guide&&!(h.kind===2&&h.session_hold)?`<p>${h.kind===2&&!h.series?'移動量 '+esc(h.profile.move_pulses??'未設定')+' pulse ／ ':''}1回転 ${esc(h.profile.pulses_per_rev??'未設定')} pulse<br>
    ${hold&&h.staged?'設定ファイルの最大値 ／ ':''}移動上限 ${esc(h.profile.max_travel_pulses??'—')} pulse ／ 速度上限 ${esc(h.profile.max_velocity_pps??'—')} pulse/s ／ 偏差上限 ${esc(h.profile.max_following_pulses??'—')} pulse</p>` : ''}
    ${h.run_id&&!h.blocked?`<p>${esc(h.message)} · ${esc(h.stop)}</p>`:''}
    <details id="motion-editor" hidden></details>
    <div id="experiment"></div><div id="hw-data" class="state-detail"></div><div id="hw-controls" class="backend-controls"></div>
    <p id="hw-links"></p><div id="hw-plot"></div>`;
    experimentPanel(h,s);
    motionEditor(h,s);
    if(hold&&s.hardware_state==='SETUP'&&!h.blocked&&online&&s.can_control){
      const editor=$('hold-editor');
      editor.hidden=false;
      editor.open=guide;
      if(guide)editor.querySelector('summary').textContent='今回の工程02を設定する';
      holdGuide($('hold-guide'),h);
      editor.ontoggle=()=>{if(!guide)$('hw-controls').hidden=editor.open;};
    }
    if($('hw-refresh'))$('hw-refresh').onclick=()=>{
      if(!online){location.reload();return;}
      $('hw-refresh').textContent='確認中…';
      hardwareKey='';
      refresh=true;
    };
    function add(parent,label,name,disabled,extra={},cls='primary'){
      const b=document.createElement('button');b.textContent=label;b.className='button '+cls;
      b.disabled=disabled||busy||(!online&&!['stop','auto_stop'].includes(name))||!s.can_control;
      b.onclick=()=>action(name,extra);$(parent).append(b);
    }
    h.names.forEach((name,i)=>{
      const label='0'+(i+1)+' '+name;
      if(i===h.kind&&!h.series){
        const current=document.createElement('strong');
        current.textContent=label+'（選択中）';
        $('hw-select').append(current);
      }else add('hw-select',label+(i>h.passed+1?'（前工程待ち）':''),'hw_select',
                running||h.blocked||i>h.passed+1,{step:i},'secondary');
    });
    if(guide)$('hw-controls').hidden=true;
    else if(running)add('hw-controls','■ 停止を要求','stop',false,{},'danger');
    else if(s.hardware_state==='SETUP'&&h.kind===0)add('hw-controls','無負荷・固定・独立停止を確認し、PDO通信試験開始（励磁指令なし）','start_communication',!!h.problem);
    else if(s.hardware_state==='SETUP')add('hw-controls','無負荷・固定・独立停止・試験条件を確認しました・OK','hw_confirm',!!h.problem);
    else if(s.hardware_state==='READY')add('hw-controls',hold?`励磁して現在位置を保持・${seconds}秒の試験開始`:h.kind?'励磁して実機試験開始':'PDO通信試験開始（励磁指令なし）','hw_start',!!h.problem);
    else {
      if(more)add('hw-controls','保持結果を確認・03の移動準備へ','finish_hold',!!h.problem);
      if(more)add('hw-controls',`任意・次の${h.hold_counts[h.hold_index+1]/1000}秒を準備`,'next_hold',!!h.problem);
      if(h.series){
        if(s.hardware_state==='RESULT'&&h.series.index+1<h.series.plans.length&&(h.series.recipe!=='identify'||h.series.candidate))
          add('hw-controls','停止・結果を確認して次の点を準備','next_point',!!h.problem);
      }else add('hw-controls',hold?'同じ時間で再試験の準備':'再試験の準備','hw_select',!!h.problem,{step:h.kind},'secondary');
    }
    if(h.kind===0&&s.hardware_state==='RESULT'){
      $('hw-data').insertAdjacentHTML('beforebegin',`<div class="hold-baseline"><strong>通信確認が完了しました。</strong>
        ${s.turn_result?'手回しの測定結果は1回転 '+esc(s.turn_result.feedback_per_turn.value)+' pulse です。':''}
        設備の上限が分からない場合は、ここで終了してください。工程02からは励磁します。</div>`);
    }
    if(h.run_id&&!h.save_error&&!running&&['RESULT','ABORTED'].includes(s.hardware_state)){
      const url='/api/runs/'+h.run_id+'/';
      $('hw-links').innerHTML=`<a href="${url}samples.csv">実測CSV ↓</a>${h.stop_trace?`　<a href="${url}stop_trace.csv">停止波形 CSV ↓</a>`:''}　<a href="${url}result.json">結果JSON ↓</a>　<a href="${url}identified_model.json">個体同定JSON ↓</a>　<a href="${url}merged_model.json">統合モデル ↓</a><br>${esc(h.analysis||"")}`;
      showSavedWave(h.run_id);
    }
  }
  $('hw-data').textContent=h.last?`${h.count} samples ／ 位置 ${h.last[3]} pulse ／ 速度 ${h.last[4]} pulse/s ／ 状態 0x${h.last[5].toString(16)} ／ WKC ${h.last[8]}`:running?'サンプル待ち':'';
}

// Result graphs from the batch's plots.json, side by side.
function drawResultPlots(id){
  const grid=$('result-plots');
  if(!grid)return;
  fetch('/api/runs/'+id+'/plots.json').then(r=>{if(!r.ok)throw Error(r.status);return r.json();}).then(p=>{
    if(!grid.isConnected)return;
    if(p.error){grid.innerHTML='<p class="tiny">グラフを作れませんでした：'+esc(p.error)+'</p>';return;}
    const cards=[];
    const card=(title,note)=>{const d=document.createElement('div');d.className='plot-card';d.innerHTML=`<h4>${esc(title)}</h4><div class="plot-box"></div><p class="tiny">${esc(note||'')}</p>`;cards.push(d);return d.querySelector('.plot-box');};
    const base=(x,y,extra={})=>({...layout(),height:260,margin:{l:52,r:16,t:8,b:40},showlegend:true,legend:{orientation:'h',y:-.25,font:{size:10}},
      xaxis:{title:{text:x},...(extra.xaxis||{})},yaxis:{title:{text:y},...(extra.yaxis||{})},...(extra.rest||{})});
    const cfg={...chartConfig,displayModeBar:false};
    const jobs=[];
    const colors=['#177668','#bb631e','#4a6fa5','#8a5a9e','#6b8e23','#c0392b'];
    if(p.step?.length){
      const box=card('09 ステップ応答（振幅で正規化）','実線＝実測、点線＝同定モデル。1.0が指令値');
      const tr=[];p.step.forEach((s,i)=>{const c=colors[i%colors.length],n=`${s.size} pulse ${s.dir>0?'正':'逆'}`;
        tr.push({x:s.t,y:s.pos,name:n,mode:'lines',line:{color:c,width:1.5}});
        if(s.model)tr.push({x:s.t,y:s.model,name:n+' モデル',mode:'lines',line:{color:c,dash:'dot',width:1},showlegend:false});});
      tr.push({x:p.step[0].t,y:p.step[0].cmd,name:'指令',mode:'lines',line:{color:'#999',width:1}});
      jobs.push([box,tr,base('時間 (s)','位置 / 振幅')]);
    }
    if(p.freq?.f?.length){
      const m=p.freq.model;
      const g=card('10 周波数応答・ゲイン',p.freq.bandwidth_hz?`−3 dB帯域 ${p.freq.bandwidth_hz.toPrecision(3)} Hz`:'');
      const rep=p.freq.repeats>1?`実測（${p.freq.repeats}巡の平均 ±1σ）`:'実測';
      const bar=v=>v&&v.some(x=>x!=null)?{type:'data',array:v.map(x=>x??0),visible:true,thickness:1.2,width:4}:undefined;
      jobs.push([g,[{x:p.freq.f,y:p.freq.gain_db,name:rep,mode:'markers+lines',line:{color:colors[0]},error_y:bar(p.freq.gain_std_db)},
        ...(m?[{x:m.f,y:m.gain_db,name:'モデル',mode:'lines',line:{color:colors[1],dash:'dot'}}]:[])],
        base('周波数 (Hz)','ゲイン (dB)',{xaxis:{type:'log'}})]);
      const ph=card('10 周波数応答・位相','位相遅れはむだ時間と帯域で決まります');
      jobs.push([ph,[{x:p.freq.f,y:p.freq.phase,name:rep,mode:'markers+lines',line:{color:colors[0]},error_y:bar(p.freq.phase_std_deg)},
        ...(m?[{x:m.f,y:m.phase,name:'モデル',mode:'lines',line:{color:colors[1],dash:'dot'}}]:[])],
        base('周波数 (Hz)','位相 (deg)',{xaxis:{type:'log'}})]);
    }
    if(p.validate?.length){
      const v=p.validate[0];
      const box=card(`12 独立検証（${v.kind}）`,p.validate.map(x=>`${x.kind} R² ${x.r2==null?'—':x.r2.toFixed(3)}`).join(' ／ '));
      jobs.push([box,[{x:v.t,y:v.cmd,name:'指令',mode:'lines',line:{color:'#999',width:1}},
        {x:v.t,y:v.pos,name:'実測',mode:'lines',line:{color:colors[0],width:1.5}},
        {x:v.t,y:v.model,name:'モデル予測',mode:'lines',line:{color:colors[1],dash:'dot',width:1.2}}],base('時間 (s)','位置 (pulse)')]);
    }
    if(p.sweep?.length){
      const box=card('06 速度スイープ','実測速度（正・逆）と速度リップル');
      const x=p.sweep.map(s=>s.rpm);
      jobs.push([box,[{x,y:x,name:'指令',mode:'lines',line:{color:'#999',dash:'dot'}},
        {x,y:p.sweep.map(s=>s.measured_rpm[0]),name:'実測 正',mode:'markers+lines',line:{color:colors[0]}},
        {x,y:p.sweep.map(s=>s.measured_rpm[1]==null?null:-s.measured_rpm[1]),name:'実測 逆（符号反転）',mode:'markers',marker:{color:colors[2]}},
        {x,y:p.sweep.map(s=>s.ripple_pct),name:'リップル (%)',mode:'markers+lines',yaxis:'y2',line:{color:colors[1],width:1}}],
        base('指令速度 (rpm)','実測速度 (rpm)',{xaxis:{type:'log'},yaxis:{type:'log'},rest:{yaxis2:{overlaying:'y',side:'right',showgrid:false,title:{text:'%'}}}})]);
    }
    if(p.accel?.length){
      const box=card('08 加速度限界','速度ごとに問題なく出せた最大加速度と、最初に限界を超えた加速度');
      const x=p.accel.map(a=>a.rpm.toPrecision(4)+' rpm');
      jobs.push([box,[{type:'bar',x,y:p.accel.map(a=>a.max_ok_rev_s2),name:'出せた最大',marker:{color:colors[0]}},
        {type:'bar',x,y:p.accel.map(a=>a.first_fail_rev_s2),name:'最初に限界を超えた',marker:{color:colors[1]}}],
        base('速度','加速度 (rev/s²)',{yaxis:{type:'log'}})]);
    }
    if(p.deadband?.length){
      const box=card('04 分解能・不感帯','指令量に対する実移動量（正・逆）。点線が指令どおり');
      const x=p.deadband.map(d=>d.size);
      jobs.push([box,[{x,y:x,name:'指令どおり',mode:'lines',line:{color:'#999',dash:'dot'}},
        {x,y:p.deadband.map(d=>d.plus),name:'正',mode:'markers+lines',line:{color:colors[0]}},
        {x,y:p.deadband.map(d=>d.minus==null?null:-d.minus),name:'逆（符号反転）',mode:'markers+lines',line:{color:colors[2]}}],
        base('指令 (pulse)','実移動 (pulse)')]);
    }
    grid.replaceChildren(...cards);
    if(!cards.length)grid.innerHTML='<p class="tiny">表示できる試験結果がありません。</p>';
    jobs.forEach(([box,tr,l])=>Plotly.newPlot(box,tr,l,cfg));
  }).catch(()=>{if(grid.isConnected)grid.innerHTML='<p class="tiny">グラフデータを取得できません。</p>';});
}

function showSavedWave(run){
      const plot=$('hw-plot');
      fetch('/api/runs/'+run+'/samples.csv').then(r=>{if(!r.ok)throw Error();return r.text()}).then(csv=>{
        if(!plot.isConnected)return;
        const rows=csv.trim().split(/\r?\n/).slice(1).map(line=>line.split(',').map(Number));
        if(rows.length)Plotly.newPlot(plot,traces(rows.map(r=>[r[0],r[1]/1e9,r[2],r[3],r[2]-r[3]])),plotLayout(true),chartConfig);
      }).catch(()=>{plot.textContent='保存波形を取得できません。'});
}
