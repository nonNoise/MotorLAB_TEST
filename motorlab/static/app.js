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
function fixture(){
  const f=state.test.fixture,load=f!=='none',left=f==='symmetric';
  $('fixture-diagram').innerHTML=`<svg viewBox="0 0 300 145" role="img" aria-label="${fixtureNames[f]}の概念図"><defs><pattern id="grid" width="15" height="15" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".6" fill="#d9e3d8"/></pattern></defs><rect width="300" height="145" rx="5" fill="#f8faf6"/><rect width="300" height="145" fill="url(#grid)"/><path d="M107 106h86l10 16H97Z" fill="#d7e1d5"/><rect x="123" y="45" width="54" height="61" rx="8" fill="#c5d1c1" stroke="#97ac98"/><circle cx="150" cy="70" r="25" fill="#edf2e9" stroke="#9fb49d"/>${load?'<rect x="49" y="62" width="202" height="16" rx="6" fill="#bccab7" stroke="#8ea68a"/>':''}<circle cx="150" cy="70" r="11" fill="#4b7160"/><circle cx="150" cy="70" r="4" fill="#d9e5d1"/>${load?'<circle cx="226" cy="70" r="17" fill="#e6c48d" stroke="#bf9c62"/><circle cx="226" cy="70" r="3" fill="#8c754e"/>':''}${left?'<circle cx="74" cy="70" r="17" fill="#e6c48d" stroke="#bf9c62"/><circle cx="74" cy="70" r="3" fill="#8c754e"/>':''}${load?`<path d="M150 30h76m-76-4v8m76-8v8" stroke="#89a17e"/><text x="188" y="22" text-anchor="middle" font-size="10" fill="#6a8060">${state.config.radius_mm} mm</text>`:''}<text x="150" y="138" text-anchor="middle" font-size="9" fill="#8a9b85">水平軸・正面図 / 寸法は概念表示</text></svg>`;
  $('fixture-caption').innerHTML=`<strong>${fixtureNames[f]}</strong><br>${load?`${left?'左右各':'右側'} ${state.config.mass_g} g / 半径 ${state.config.radius_mm} mm`:'回転アーム・追加おもりなし'}<br>実物の適合性・固定状態は別途確認が必要です。`;
}
function render(){
  if(!state)return;
  const s=state;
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
  $('test-list').innerHTML=`<li class="${!s.setup_complete?'active':''}"><span class="test-number">${s.setup_complete?'✓':'00'}</span><div><strong>セットアップ・機器確認</strong><small>${s.backend==='igh'?'IgH / EtherCAT':'デモ / 模擬機器'}</small></div></li>`+s.tests.map((t,i)=>`<li class="${s.setup_complete&&i===s.test_index?'active':''}"><span class="test-number">${i<s.test_index||s.state==='COMPLETE'?'✓':String(i+1).padStart(2,'0')}</span><div><strong>${esc(t.name)}</strong><small>${t.id} · ${s.state==='COMPLETE'?'完了':s.setup_complete&&i===s.test_index?'現在の試験':i<s.test_index?'完了':'待機'}</small></div></li>`).join('');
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
    const index=a.active?(a.step<=2?1:a.step<=11?2:a.step<18?3:4):5;
    const phases=['スキャン','初期確認','予備計測','応答計測','同定・検証','結果'];
    $('phase-list').innerHTML=phases.map((n,i)=>`<div class="phase ${i===index?'active':i<index&&a.active?'done':''}"><b>${i<index&&a.active?'✓':i+1}</b>${n}</div>`).join('');
    const tasks=['機器確認','通信確認','保持・予備計測','微小移動',...(s.hardware.experiments||[]).map(x=>x.name)];
    $('suite-count').textContent=a.route?.length??tasks.length-1;
    $('test-list').innerHTML=tasks.map((n,i)=>i&&a.route&&!a.route.includes(i)?'':`<li class="${a.step===i?'active':''}"><span class="test-number">${String(i).padStart(2,'0')}</span><strong>${esc(n)}</strong></li>`).join('');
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
    reconnects++;setTimeout(connectLive,250);
  };
}
setInterval(()=>{if(socket&&performance.now()-lastFrame>1400&&socket.readyState===WebSocket.OPEN)socket.close();},300);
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

function renderCommissioning(s){
  if($('backend').dataset.current!==s.backend){$('backend').value=s.backend;$('backend').dataset.current=s.backend;}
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
  $('discover').disabled=$('backend').value!==s.backend||locked||s.setup_complete;
  $('setup-confirm').textContent=s.backend==='demo'?'確認完了・OK → 01へ':'任意 · 01の通信確認へ';
  $('setup-confirm').disabled=$('backend').value!==s.backend||locked||s.setup_complete||(s.backend==='igh'&&!s.discovery?.ok);
  $('scan-options').hidden=s.backend==='demo'||s.setup_complete;
  $('fixture-select').hidden=!s.fixtures.length;
  $('feedback-rpm').disabled=$('discover').disabled;
  $('speed-settings').hidden=!s.discovery?.ok||!!fixtures.value;
  const feedbackDirty=!!s.auto_offer&&($('feedback-rpm').value!==s.auto_offer.feedback_rpm||$('one-rev').checked!==!!s.auto_offer.one_rev||!s.auto_offer.characterize);
  fixtures.disabled=$('discover').disabled;
  const f=s.fixtures.find(item=>item.id===fixtures.value);
  $('scan-target').textContent=(f?f.name:'無負荷')+' · 02B 予備計測 → 本計測 → 同定';
  $('fixture-guide').hidden=!f;
  $('fixture-guide').textContent=f?`交換時は停止・電源隔離を確認。アーム ${f.arm} ／ ハブ ${f.hub} ／ ${f.mass_g} g・半径 ${f.radius_mm} mm ／ ${f.mounting} ／ 許容 ${f.max_load_g} g・${f.max_velocity_pps} pulse/s`:'アーム・おもりなし。交換時は停止と電源隔離を確認してください。';
  const scanned=s.discovery?.inventory?.[0];
  if(scanned && s.discovery.devices.length===1 && s.backend==='igh'){
    const disabledBeforeEdit=$('setup-confirm').disabled;
    const checkScan=()=>{
      const dirty=feedbackDirty||!!s.auto_offer&&fixtures.value!==(s.auto_offer.fixture?.id||'');
      if(dirty)$('turn-ok').checked=$('physical-ok').checked=$('isolation-ok').checked=$('feedback-ok').checked=$('sweep-ok').checked=false;
      $('setup-confirm').disabled=disabledBeforeEdit||dirty;
      $('auto-start').disabled=$('setup-confirm').disabled||!!s.auto_offer?.turn&&!$('turn-ok').checked||!$('physical-ok').checked||!!s.auto_offer?.fixture&&!$('isolation-ok').checked||!!s.auto_offer?.feedback_peak_pps&&!$('feedback-ok').checked||!!s.auto_offer?.sweep&&!$('sweep-ok').checked;
      $('discover').textContent=dirty?'変更を反映して再スキャン':busy?'処理中…':'停止を確認してスキャン';
    };

    checkScan();
  }else{
    $('discover').textContent=busy?'処理中…':'停止を確認してスキャン';

  }
  if(!s.discovery&&s.backend==='igh'&&$('scan-options').dataset.reset!=='yes'){
    fixtures.value=$('feedback-rpm').value='';
    $('turn-ok').checked=$('physical-ok').checked=$('isolation-ok').checked=$('feedback-ok').checked=$('sweep-ok').checked=false;
    $('scan-options').dataset.reset='yes';
  }
  if(s.discovery)$('scan-options').dataset.reset='';
  $('discover').hidden=s.backend==='demo'||!!s.turn_start;
  $('backend').querySelector('[value=igh]').disabled=!s.igh?.available;
  $('backend').querySelector('[value=igh]').hidden=!s.igh?.available;
  $('backend-availability').textContent=s.igh?.reason||'';
  $('setup-guide').hidden=s.backend==='demo'||!!s.turn_start;
  $('setup-confirm').hidden=!!s.turn_start;
  $('setup-reset').hidden=!s.setup_complete;
  if(s.turn_start)$('scan-options').hidden=true;
  $('setup-reset').disabled=locked||!s.setup_complete;
  $('setup-status').textContent=s.setup_complete?'確認完了':'未完了';
  if($('setup-guide').dataset.completed!==String(s.setup_complete)){$('setup-guide').open=false;$('setup-guide').dataset.completed=String(s.setup_complete);}
  document.querySelector('.page-footer').lastElementChild.textContent=s.backend==='igh'?'IgH · CSP':'SIMULATED · NO PHYSICAL I/O';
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
  const pending=$('backend').value!==s.backend;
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
    $('motor-velocity').textContent=v?.pps!=null?
      `今回の実機設定　${v.sdo} 最大速度 ${v.value} ${v.unit}（${v.pps} pulse/s）。${m?(v.applied?'設備との照合・承認後に移動中の瞬時監視へ反映します。':'設備側の低い上限を優先します。'):''}`:
      `実機の最大速度は未確認です。6080h（最高速度候補）${v?.raw_6080??'未取得'} ／ 607Fh（プロファイル速度）${v?.raw_607f??'未取得'}。生値は監視上限に使いません。${m&&!plan.feedback_peak_pps?'移動中の監視値は分解能から計算した '+m.max_velocity_pps+' pulse/s です。':''}`;
    const ready=!!(plan.characterize&&m&&plan.feedback_peak_pps);
    $('turn-approval').hidden=!ready||!plan.turn;
    $('physical-row').hidden=$('auto-start').hidden=!ready;
    $('auto-title').textContent=ready?'02B · 移動前の確認':'02B · 開始条件を確認してください';
    $('auto-plan').classList.toggle('communication-only',!m);
    if($('auto-plan').dataset.token!==plan.token){
      $('auto-plan').dataset.token=plan.token;
      $('turn-ok').checked=$('physical-ok').checked=$('isolation-ok').checked=$('feedback-ok').checked=$('sweep-ok').checked=false;
    }
    $('sweep-row').hidden=!ready||!plan.sweep;
    $('feedback-row').hidden=!ready;
    $('isolation-row').hidden=!ready||!plan.fixture;
    $('auto-start').disabled=$('setup-confirm').disabled||!!s.auto_offer?.turn&&!$('turn-ok').checked||!$('physical-ok').checked||!!s.auto_offer?.fixture&&!$('isolation-ok').checked||!!s.auto_offer?.feedback_peak_pps&&!$('feedback-ok').checked||!!s.auto_offer?.sweep&&!$('sweep-ok').checked;
    const peak=plan.feedback_peak_pps??m?.max_velocity_pps;
    const sweep=plan.sweep;
    $('auto-range').innerHTML=ready?`
      <div class="spec-strip">
        <div>02B 初回指令<strong>+${plan.probe_steps?.[0]??plan.probe_pulses} pulse</strong></div>
        <div>微小試験の移動上限<strong>${m.max_travel_pulses} pulse</strong></div>
        <div>通常の指令速度上限<strong>${m.max_velocity_pps} pulse/s</strong></div>
        <div>追従偏差上限<strong>${m.max_following_pulses} pulse</strong>${plan.following_caps?esc(Object.entries(plan.following_caps).map(([k,v])=>k+' '+v).join(' ／ ')):''}</div>
      </div>
      ${plan.turn?`<p><strong>初回 +1回転（360°）、移動 ${plan.turn_rise_ms/1000} 秒、指令ピーク ${(90000/plan.turn_rise_ms).toFixed(2)} rpm。</strong>各走行で停止し、同方向に約2回転分の指令を出します。1回転探索の監視枠は移動 ${plan.turn.max_travel_pulses} pulse、指令速度 ${plan.turn.max_velocity_pps} pulse/s、加減速 ${plan.turn.max_acceleration_pps2} pulse/s²。</p>`:''}
      ${plan.probe_steps?`<p>02B 正方向の指令候補（最後の中間点は低応答時のみ）　${plan.probe_steps.join(' → ')} pulse</p>`:''}
      <p>スキャン位置 ${m.center} pulse から ±${m.budget} pulse（±${(360*m.budget/m.pulses_per_rev).toFixed(3)}°）。微小試験の指令加速度上限 ${m.max_acceleration_pps2} pulse/s²。</p>
      <p>606Ch 瞬時監視　保持試験 ${m.max_velocity_pps} pulse/s ／ 移動中 ${peak} pulse/s（${(peak*60/m.pulses_per_rev).toFixed(5)} rpm）</p>
      <p>定速試験の指令上限 ${plan.speed_ceiling_rpm.toFixed(5)} rpm、各段階2走。</p>
      ${sweep?`<p>02B 定速試験専用　指令上限 ${sweep.top} pulse/s ／ 移動上限 ${sweep.travel} pulse/走 ／ 加減速上限 ${sweep.accel} pulse/s² ／ 最大${sweep.stages}段階 ／ ±${(m.budget/m.pulses_per_rev).toFixed(4)} 回転。前後静止区間は通常指令上限と各段階の指令速度の大きい方で監視。制約　${esc(sweep.constraint)}</p>`:''}
      <p>01 通信 → 02 保持 → 02B ${plan.upper_first?'1回転 → 最高安定速度探索（上端から各2走） → 微小動作・起動・安定速度 → 加減速':'移動・起動・安定速度・段階昇速・加減速'} → 03 本計測 → 同定・独立検証</p>
      <p><strong>正逆に動き、励磁と停止を繰り返します。</strong> 設備の許容範囲を確認できない場合は開始しないでください。画面を開いたまま監視してください。</p>`:
      esc(plan.characterize?[plan.reason,plan.guidance].filter(Boolean).join(" ／ "):'今回の条件で再スキャンしてください。');
    $('auto-start').textContent='表示範囲を承認して計測開始';
    $('auto-start').onclick=()=>action('auto_start',{auto_token:plan.token,turn_confirmed:$('turn-ok').checked,sweep_confirmed:$('sweep-ok').checked,feedback_confirmed:$('feedback-ok').checked,fixture_confirmed:$('physical-ok').checked,isolation_confirmed:$('isolation-ok').checked,limits_confirmed:!!m});
  }
  setupProfile(s,pending||!!s.turn_start);
  if(pending)$('backend-availability').textContent='選択したモードはまだ適用されていません。上の「モードを適用」を押してください。';
  document.querySelector('.content-grid').hidden=!s.setup_complete||s.backend==='igh';
  $('phase-list').hidden=!s.setup_complete||(s.backend==='igh'&&!s.automatic);
  document.querySelector('.demo-badge').textContent=s.backend==='igh'?'IgH · EtherCAT':'SIMULATED';
  document.querySelector('.demo-notice').textContent=s.backend==='igh'?(s.setup_complete?s.message:'IgHモード：CM4上の機器情報を読み取ります。機器確認が完了するまで01へ進めません。'):'DEMO：画面・操作確認用の合成データです。実機の検出・運転は行いません。';
  document.querySelector('.device-id').innerHTML=s.backend==='igh'?`<span>DUT / 接続確認対象</span><strong>${esc(d?.devices?.[0]?.name||'未識別')}</strong><small>CM4 / 単軸 CSP</small>`:'<span>DUT / 模擬個体</span><strong>TLC57E · DEMO-001</strong><small>CSP・CSV相当の模擬応答</small>';
  document.querySelector('.sidebar-bottom').textContent=s.backend==='igh'?'IgH EtherCAT / 実機試験':'Python デモエンジン / 合成データ';
}
$('backend').addEventListener('change',()=>{if(state)renderCommissioning(state);});
$('apply-backend').addEventListener('click',()=>action('backend',{backend:$('backend').value}));
$('fixture-id').onchange=()=>{
  $('feedback-rpm').value='';
  $('turn-ok').checked=$('physical-ok').checked=$('isolation-ok').checked=$('feedback-ok').checked=$('sweep-ok').checked=false;
  renderCommissioning(state);
};
$('feedback-rpm').oninput=()=>renderCommissioning(state);
for(const id of ['one-rev','turn-ok','physical-ok','isolation-ok','feedback-ok','sweep-ok'])$(id).onchange=()=>renderCommissioning(state);
$('discover').addEventListener('click',()=>$('feedback-rpm').reportValidity()&&action('discover',{characterize:true,one_rev:$('one-rev').checked,feedback_rpm:$('feedback-rpm').value,fixture_id:$('fixture-id').value}));
$('setup-confirm').addEventListener('click',()=>action('setup_confirm'));
$('setup-reset').addEventListener('click',()=>action('setup_reset'));

function renderPage(s){
  const setup=!s.setup_complete, complete=s.state==='COMPLETE';
  const path=s.hardware?'/hardware':setup?'/setup':complete?'/summary':'/tests/'+s.test.id;
  const title=s.automatic?(s.automatic.active?'自動計測 · '+s.automatic.label:'自動計測 · 結果一覧'):s.hardware?(s.hardware.series?experimentTitle(s.hardware):'0'+(s.hardware.kind+1)+' · 実機 · '+s.hardware.names[s.hardware.kind]):setup?'00 · セットアップ・機器確認':complete?'全工程の結果一覧':String(s.test_index+1).padStart(2,'0')+' · '+s.test.name;
  if(location.pathname!==path)history.replaceState(null,'',path);
  if(pagePath!==path||document.title!==title+' | MotorLab'){
    pagePath=path;
    document.title=title+' | MotorLab';
    document.querySelector('.page-heading h1').textContent=title;
    document.querySelector('.page-heading p').textContent=s.automatic?'承認した範囲で計測します。停止後の自動再始動はありません。':s.hardware?'無負荷で通信・保持・位置応答を確認します。':setup?'実行モードを選択し、試験を準備します。':complete?'各試験の結果を確認し、レポートを保存できます。':s.test.purpose;
    $('page-breadcrumb').textContent=title;
    if(!s.automatic?.active||s.automatic.step===1)window.scrollTo(0,0);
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
      const limited=a.termination==='communication_only';
      const c=a.conditions||{};
      const params=[c.amplitude&&`振幅 ${c.amplitude} pulse`,c.rate&&`指令 ${c.rate} pulse/s`,c.f0_mhz&&`${c.f0_mhz} → ${c.f1_mhz} mHz`,c.duration&&`信号 ${c.duration} ms`,c.samples&&`${c.samples} 点`].filter(Boolean).join(' ／ ');
      const rpm=c.rate&&c.resolution?(c.rate*60/c.resolution).toFixed(5):null;
      const next=h.series&&h.series.index+1<h.series.plans.length?'同じ試験の次の点':a.next;
      const failed=!a.active&&!a.completed;
      const ordinal=a.route.indexOf(a.step)+1;
      const partial=failed&&a.partial_report;
      panel.innerHTML=`<div class="auto-grid"><aside class="panel auto-controls">
        <div class="panel-title"><h3>${a.active?'計測中':failed?'中断':'計測結果'}</h3><span class="counter">AUTO</span></div>
        ${a.active?'<button class="button danger full" id="auto-stop">■　計測を停止</button>':''}
        ${a.turn_phase?`<div class="hold-baseline">
          ${a.turn_phase==='ready'?`<p>まだ軸に触れないでください。無負荷で動力を隔離し、再投入を防止してください。通信とエンコーダを維持できない場合は中止してください。</p>
          <button id="manual-action" class="button primary full">動力隔離・停止確認 → 読取開始</button>`:
          `<p>隔離を維持し、軸の目印を基準にゆっくり一方向に1回転してください。静止して手を離すまで動力は戻さないでください。</p>
          <button id="manual-action" class="button primary full">1回転完了・静止・手を離した → 保存</button>`}
          <p>手回し中は励磁指令を送りません。停止操作や通信断で測定を中止します。</p></div>`:''}
        ${a.manual_result?`<div class="hold-baseline"><strong>02A 手回しの結果</strong>
          <p>1回転 ${a.manual_result.turn.feedback_per_turn.value} pulse ／ スキャンとの差 ${a.manual_result.turn.difference.value} pulse</p>
          <p>最小位置変化 ${a.manual_result.observed_min_delta_pulse} pulse ／ スキャン換算 ${a.manual_result.pulse_per_count} pulse/count</p>
          <p>速度絶対値（ゼロ除外） ${a.manual_result.min_nonzero_pps??'未観測'} ～ ${a.manual_result.peak_abs_pps??'未観測'} pulse/s ／ 最大読取間隔 ${a.manual_result.max_interval_ms.toFixed(1)} ms</p>
          <p>${esc(a.manual_result.note)}</p><a href="/api/runs/${a.id}/handturn.csv">手回し CSV</a> · <a href="/api/runs/${a.id}/handturn.json">解析 JSON</a>
          <p>退避と設備の復旧を確認し、再スキャン後に新しい位置で範囲を承認してください。次回は02Aを外すと01・02の後に02Bへ進みます。</p>
          <button id="manual-rescan" class="button secondary full">退避・復旧確認 → 00で再スキャン</button></div>`:''}
        ${partial?`<div role="status"><h2>02Bで運転停止 · 途中解析完了</h2><p>${esc(a.coarse.partial.summary)}</p>
          <p>${esc(a.skipped[0])}</p><a class="button secondary" href="/api/runs/${a.id}/report.html" target="_blank" rel="noopener">途中結果を見る ↗</a></div>`:''}
        <p id="drive-status"></p>
        ${failed?'<div class="auto-failure" role="alert">MotorLab　'+esc([a.failure_class,a.message].filter(Boolean).join(" ／ "))+'</div>':'<h2>'+esc(a.message)+'</h2>'}
        ${limited?`<div class="hold-baseline communication-only" role="status"><strong>02〜18を実行しなかった理由</strong>
          <p>${esc(a.motion_block_reason)}</p><p>${esc(a.guidance||'工程00で条件を確認し、停止を確認してから再スキャンしてください。')}</p>
          <button class="button secondary" id="review-setup">工程00に戻って設定を確認</button></div>`:
        a.characterize?`<progress value="${ordinal-(a.completed?0:1)}" max="${a.route.length}"></progress> ${ordinal} / ${a.route.length} · ${esc(a.fixture?.name||'無負荷')}`:
        a.speed_only?`<progress value="${a.route.indexOf(a.step)+(a.completed?1:0)}" max="${a.route.length}"></progress> 段階昇速　${a.route.indexOf(a.step)+1} / ${a.route.length}`:
        `<progress value="${a.completed?a.step:a.step-1}" max="18"></progress> 工程 ${a.step} / 18 · ${esc(a.fixture?.name||'無負荷')}`}
        ${a.active&&!a.turn_phase?'<p>'+esc(params)+'　'+esc(a.decision)+'<br>次の予定　'+esc(next)+'</p>':''}
        <p>周期監視　${running?'Cエンジンへ要求中':esc(h.stop)} ／ 電流・温度・トルクは監視対象外</p>
        <p>${esc(a.label)} ${h.series?((h.series.index+1)+' / '+h.series.plans.length):''} · 保存済み ${a.history.length} 点</p>
        ${a.active?'':'<p id="auto-final">モデル検証　'+esc(({VALIDATED:'合格',REJECTED:'不合格'})[a.identification]||'未検証')+'<br><a href="/api/runs/'+a.id+'/summary.json">結果一覧 JSON ↓</a> · <a href="/api/runs/'+a.id+'/report.html" target="_blank" rel="noopener">レポート ↗</a></p>'}
        ${!a.active&&!a.completed&&h.run_id&&h.exit_code!=null&&!h.save_error?`<p>中断時の記録　<a href="/api/runs/${h.run_id}/result.json">診断 JSON</a> · <a href="/api/runs/${h.run_id}/samples.csv">波形 CSV</a>${h.stop_trace?` · <a href="/api/runs/${h.run_id}/stop_trace.csv">停止波形 CSV</a>`:''}</p>`:''}
        </aside><div class="auto-main">
        <section class="panel chart-panel"><div class="panel-title"><h3>応答波形</h3><span class="counter">${running?'LIVE':'記録波形'}</span></div>
        <div id="hw-plot"></div><div class="chart-footer" id="hw-data"></div></section>
        <section class="metrics" id="axis-values"></section>
        </div></div>
        <section class="panel auto-results"><h3>試験結果</h3>
        ${!a.active?`<p class="result-links">${['Preliminary_Model','Fixture_Model','operating_envelope','identified_model','validation'].map((file,i)=>`<a href="/api/runs/${a.id}/${file}.json">${['予備計測','治具','動作範囲','同定モデル','検証'][i]} ↓</a>`).join('　')}</p>`:''}
        ${a.probe_results?.length?`<p>02B 探索履歴　${a.probe_results.map(c=>esc(c.target_pulse)+' pulse（'+esc(c.reason)+'）').join(' → ')}<br>試行中の最小合格指令　${esc(a.min_passing_probe_pulse??'未取得')} pulse</p>`:''}
        ${a.coarse?`<p><strong>02B 粗チェック　${esc(a.coarse.reason)}</strong><br>指令 ${a.coarse.target_pulse} pulse ／ 位置差 ${a.coarse.delta_pulse??'未確定'} pulse ／ 速度積分 ${a.coarse.integral_pulse?.toFixed(3)??'未確定'} pulse ／ 速度ピーク ${a.coarse.peak_pps??'未取得'} pulse/s</p>`:''}

        ${a.coarse?.first_change?`<p>最初の指令変化から位置変化まで　${a.coarse.first_change.estimated?'約':''}${a.coarse.first_change.elapsed_ms.toFixed(2)} ms ／ ${a.coarse.first_change.delta_pulse} pulse（継続回転は別判定）</p>`:''}
        ${a.ladder?.length?`<p>${a.upper_first?"定速計画・上端から":"昇速計画"}（rpm）　${a.ladder.map((n,i)=>`<strong>${a.speed_trials.some(t=>t.target_pps===n.pps&&t.confirmed)?'✓ ':a.active&&a.conditions?.rate===n.pps?'▶ ':''}${n.rpm.toFixed(5)}</strong>`).join(' → ')}</p>`:''}
        ${h.series?.recipe==='speed'&&rpm?`<p>速度指令 ${rpm} rpm ／ 同一速度で ${h.series.index%2+1} 走目</p>`:''}
        ${a.coarse?.speed_trip?`<p>02Bで観測した瞬時速度 ${a.coarse.speed_trip.raw_rpm.toFixed(5)} rpm ／ 監視上限 ${a.coarse.speed_trip.limit_rpm.toFixed(5)} rpm。瞬時値から設備の許容速度は決定できません。</p>`:''}
        ${a.ladder?.length&&a.speed_ceiling_rpm!=null?`<p>定速試験の探索上限　${a.speed_ceiling_rpm.toFixed(5)} rpm ／ モーターの限界速度は未確定</p>`:''}
        ${a.speed_guard?`<p><strong>位置の追従偏差が監視範囲を超えました。</strong> この走行の目標 ${a.speed_guard.target_pps} pulse/s ／ 初発の指令位置 − 実位置 ${a.speed_guard.tracking_error_pulse} pulse。途中停止のため、この速度での安定性は未判定です。</p>`:''}
        ${a.tracking_loss?`<p><strong>追従不足を検出</strong>　指令 ${a.tracking_loss.target_rpm.toFixed(5)} rpm ／ 実測 ${a.tracking_loss.measured_rpm.toFixed(5)} rpm（${a.tracking_loss.deviation_pct.toFixed(1)}%）<br>直前に2走確認した指令　${a.tracking_loss.last_stable_target_rpm?.toFixed(5)??'未確認'} ${a.tracking_loss.last_stable_target_rpm!=null?'rpm':''}</p>`:''}
        ${a.speed_trials?.length?`<details open><summary>定速試験の実測判定 ／ 最大位置変化 ${a.stable_increment} pulse/周期</summary>
        <table><thead><tr><th>指令<br>pulse/s</th><th>位置差からの速度<br>pulse/s</th><th>指令との差</th><th>606Chピーク<br>pulse/s</th><th>観測 / 必要<br>秒</th><th>2走確認</th></tr></thead>
        <tbody>${a.speed_trials.map(t=>`<tr><td>${t.target_pps}</td><td>${t.measured_pps.toFixed(3)}</td><td>${(Math.abs(t.deviation_pct)<0.05?0:t.deviation_pct).toFixed(1)}%</td><td>${t.peak_pps}</td><td>${t.observation_s.toFixed(3)} / ${t.required_s.toFixed(3)}</td><td>${t.confirmed?'確認済み':'未確定'}</td></tr>`).join('')}</tbody></table></details>`:''}
        ${limited||a.speed_only&&a.step<10?'':`<p><strong>確認済み最高安定回転数　${a.best_speed?a.best_speed.measured_rpm.toFixed(5)+' rpm':'未確定'}</strong>
        ${a.best_speed?'（指令 '+a.best_speed.target_rpm.toFixed(5)+' rpm・定速部2走平均）':''} ${esc(a.speed_end||'')}</p>
        <p>実測ピーク　区間平均速度 ${a.measured_peaks.mean_pps?.toFixed(2)??'未取得'} pulse/s ／ 加速 ${a.measured_peaks.measured_accel_pps2?.toFixed(2)??'未取得'} ／ 減速 ${a.measured_peaks.measured_decel_pps2?.toFixed(2)??'未取得'} pulse/s²</p>
        <p>再現した最小値　移動 ${a.minimum.step??'未確定'} pulse ／ 起動 ${a.minimum.start??'未確定'} pulse/s ／ 安定 ${a.minimum.stable??'未確定'} pulse/s</p>`}
        ${!a.active&&a.identification==='VALIDATED'?'<p>'+ (a.required.validation?.selected==='second_order'?'二次':'一次')+'モデル ／ R² '+Number(a.required.validation.r2).toFixed(4)+' ／ ゲイン '+esc(a.required.gain)+' ／ 時定数 '+(a.required.time_constant==null?'未取得':esc(a.required.time_constant)+' s')+' ／ むだ時間 '+esc(a.required.delay)+' s</p>':''}
        ${!limited&&!a.speed_only&&!a.active&&a.missing.length?'<p>未検証のモデル項目　'+esc(a.missing.join('、'))+'</p>':''}
        ${!limited&&!a.active&&a.completed&&s.fixtures.length?'<p>治具を交換する場合は停止と電源隔離を現場で確認し、交換完了後に00で治具を選び再スキャンしてください。</p>':''}
        ${limited?'':a.skipped.map(x=>'<p>省略　'+esc(x)+'</p>').join('')}
        </section><details class="panel auto-history"><summary>計測履歴・データ出力　${a.history.length} 件</summary>
        ${a.history.map((item,i)=>{
          const url='/api/runs/'+item.run+'/';
          return `<p>${i+1}. <strong>${esc(item.label)}</strong>　位置変動 ${item.summary.span} pulse ／ 最大偏差 ${item.summary.error} pulse　${esc(item.analysis)}
            <a href="${url}samples.csv">CSV</a> · <a href="${url}result.json">JSON</a> · <a href="${url}identified_model.json">モデル</a></p>`;
        }).join('')}</details>`;
      if(a.turn_phase||a.manual_result){
        $('hw-plot').innerHTML='<h2>02A　手回し測定</h2><p id="manual-readout"></p><div id="manual-graph"></div><p>6064h 位置・606Ch 速度 ／ SDO 逐次読取</p>';
        const btn=$('manual-action')||$('manual-rescan');
        btn.disabled=busy||!online||!s.can_control;
        btn.onclick=async()=>{
          if(a.turn_phase)return action(a.turn_phase==='ready'?'manual_begin':'manual_end',{manual_confirmed:true});
          await action('setup_reset');
          if(state.state==='COMMISSIONING'&&state.backend==='igh')await action('discover',{characterize:true,one_rev:$('one-rev').checked});
        };
      }else if(!running&&h.run_id&&h.count&&!h.save_error)showSavedWave(h.run_id);
      else if(!running)$('hw-plot').textContent='記録波形はありません';
      if(limited){
        $('review-setup').disabled=busy||!online||!s.can_control;
        $('review-setup').onclick=()=>action('setup_reset');
      }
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
    if(a.turn_phase||a.manual_result){
      const live=a.manual_live;
      const graph=$('manual-graph');
      if(graph&&live?.points?.length&&graph.dataset.count!==String(live.count)){
        graph.dataset.count=String(live.count);
        Plotly.react(graph,[
          {name:'位置差 (pulse)',x:live.points.map(p=>p[0]),y:live.points.map(p=>p[1]),mode:'lines+markers',line:{color:'#177668'}},
          {name:'速度 (pulse/s)',x:live.points.map(p=>p[2]),y:live.points.map(p=>p[3]),yaxis:'y2',mode:'lines+markers',line:{color:'#bb631e'}}
        ],{...layout(),height:250,margin:{l:55,r:58,t:10,b:40},showlegend:true,legend:{orientation:'h'},
          xaxis:{title:{text:'経過時間 (s)'}},yaxis2:{overlaying:'y',side:'right',showgrid:false}},
          {...chartConfig,displayModeBar:false});
      }
      $('manual-readout').textContent=live?.count?`位置差 ${live.delta} pulse ／ 速度 ${live.speed} pulse/s ／ ${live.count} 点`:a.manual_result?`記録 ${a.manual_result.count} 点`:'読取待ち';
      $('axis-values').replaceChildren();
      $('hw-data').textContent='手回しの値は運転上限に使用しません。';
      return;
    }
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

function showSavedWave(run){
      const plot=$('hw-plot');
      fetch('/api/runs/'+run+'/samples.csv').then(r=>{if(!r.ok)throw Error();return r.text()}).then(csv=>{
        if(!plot.isConnected)return;
        const rows=csv.trim().split(/\r?\n/).slice(1).map(line=>line.split(',').map(Number));
        if(rows.length)Plotly.newPlot(plot,traces(rows.map(r=>[r[0],r[1]/1e9,r[2],r[3],r[2]-r[3]])),plotLayout(true),chartConfig);
      }).catch(()=>{plot.textContent='保存波形を取得できません。'});
}
