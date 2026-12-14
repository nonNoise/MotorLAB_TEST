function experimentTitle(h){
  const i=h.experiments.findIndex(x=>x.key===h.series?.recipe);
  return i<0?h.names[h.kind]:String(i+4).padStart(2,'0')+' '+h.experiments[i].name;
}

function experimentPanel(h,s){
  const seq=h.series;
  const running=s.hardware_state==='RUNNING';
  const node=$('experiment');
  if(seq){
    const plan=seq.plans[seq.index], p=plan.signal;
    const show={enable_peak_pulse:'励磁時最大変位 pulse',threshold_pulse:'検出閾値 pulse',
      rotation_detected:'起動検出',start_delay_s:'起動遅延 s',stable:'定速判定',mean_pps:'平均 pulse/s',
      speed_std_pps:'速度標準偏差 pulse/s',command_accel_pps2:'指令加減速度 pulse/s²',
      measured_accel_pps2:'実速度の加速勾配 pulse/s²',measured_decel_pps2:'実速度の減速勾配 pulse/s²',
      minimum_confirmed:'確認済み最小値',lower_points_resolved:'下位点の判定完了',
      peak_error_pulse:'最大偏差 pulse',tracking_rmse_pulse:'追従 RMSE pulse',
      settling_after_stop_s:'終端整定 s',stop_travel_pulse:'停止後変位 pulse',
      peak_span_pulse:'折り返し位置幅 pulse',return_span_pulse:'復帰位置幅 pulse',
      reverse_delays_s:'反転遅延 s',frequency_hz:'周波数 Hz',gain:'ゲイン',phase_deg:'位相 °',
      validation_r2:'独立検証 R²',timing_valid:'周期精度'};
    const fmt=v=>v==null?'未判定':Array.isArray(v)?v.map(fmt).join(' / '):
      typeof v==='boolean'?(v?'はい':'いいえ'):Number(v.toPrecision(6));
    const last=seq.results[seq.index];
    node.innerHTML=`<div class="diagnosis"><strong>${esc(seq.shape)}　${seq.index+1} / ${seq.plans.length} 点</strong>
      <p>開始位置基準・静止 ${p.pre} ms ／ 信号 ${p.duration} ms ／ 終端保持 ${p.post} ms
      ${p.amplitude?' ／ 振幅 '+p.amplitude+' pulse':''}${p.rate?' ／ 速度 '+p.rate+' pulse/s':''}
      ${p.f0_mhz?' ／ '+p.f0_mhz/1000+' → '+p.f1_mhz/1000+' Hz':''}
      ${seq.shape==='Triangle'?' ／ '+p.cycles+' 往復':''}
      ${seq.shape==='Hold'?'':' ／ 立上り '+p.rise+' ms'}</p>
      <p>絶対位置 ${p.lower} ～ ${p.upper} pulse ／ 指令加速度上限 ${p.accel} pulse/s²</p>
      <p>指令速度の上界 ${Math.ceil(plan.peak_velocity_bound)} pulse/s ／ 指令加速度の上界 ${Math.ceil(plan.peak_acceleration_bound)} pulse/s²</p>
      ${last?`<strong>${esc(h.analysis)}</strong><div class="report-table-wrap"><table><tbody>${Object.entries(show).filter(([k])=>k in last).map(([k,v])=>`<tr><th>${v}</th><td>${fmt(last[k])} ${k==='minimum_confirmed'?esc(last.minimum_unit):''}</td></tr>`).join('')}</tbody></table></div>`:''}
      ${seq.results.length>1?`<details><summary>この系列の計測結果</summary>${seq.results.map((r,i)=>`<p><a href="/api/runs/${r.run_id}/result.json">${i+1} 点目 JSON</a>　条件 ${r.point??'—'} ／ 起動 ${fmt(r.rotation_detected)} ／ ゲイン ${fmt(r.gain)} ／ 位相 ${fmt(r.phase_deg)}</p>`).join('')}</details>`:''}</div>`;
  }
  if(running||s.hardware_state==='READY'||h.blocked||!s.can_control||!online)return;
  node.insertAdjacentHTML('beforeend',`<details id="extend" class="hold-guide"><summary>04〜18　起動・動作範囲・動特性試験</summary>
    <p>${esc(h.experiment_problem||'信号ごとに停止します。移動後に位置が累積するため、各点で可動範囲を再確認してください。')}</p>
    <label>試験項目<select id="recipe">${h.experiments.map((x,i)=>`<option value="${x.key}" ${x.supported?'':'disabled'}>${String(i+4).padStart(2,'0')} ${esc(x.name)} ／ ${x.supported?x.shape:'非対応'}</option>`).join('')}</select></label>
    <form id="conditions"></form></details>`);
  const form=$('conditions'), select=$('recipe');
  if(seq)select.value=seq.recipe;
  function change(){
    const x=h.experiments.find(c=>c.key===select.value);
    form.innerHTML=`<p>全体60秒以内。判定窓は静止・終端の各時間以下に設定してください。周波数は1,000 mHzで1 Hzです。</p>
      ${Object.entries(x.fields).map(([k,title])=>`<label>${title}${x.sweep===k?'（昇順、カンマ区切り）':''}<input required name="${k}" ${k===x.sweep?'type="text"':'type="number" min="1" step="1"'}></label>`).join('')}
      <label><input type="checkbox" required> 指令範囲、固定、停止手段と実機の安全限界を確認し、今回の信号を承認する</label>
      <button class="button secondary" ${busy||h.experiment_problem?'disabled':''}>条件を検証して準備</button>`;
    const draft=h.suggestions?.[x.key];
    if(draft){
      for(const [key,value] of Object.entries(draft))form.elements.namedItem(key).value=value;
      form.insertAdjacentHTML('afterbegin','<p>工程03で確認した指令と上限から算出した候補です。実測済みの性能ではありません。方向・位置・周波数を確認し、判定基準は別途入力してください。</p>');
    }
    form.oninput=e=>{if(e.target.type!=='checkbox')form.querySelector('[type=checkbox]').checked=false;};
    form.onsubmit=e=>{
      e.preventDefault();
      const experiment={key:x.key,approved:true};
      for(const [k,v] of new FormData(form)){
        if(k===x.sweep)experiment.points=v.split(/[,、]/).map(Number);
        else experiment[k]=Number(v);
      }
      action('experiment',{experiment});
    };
  }
  select.onchange=change;
  change();
  $('extend').ontoggle=()=>{if(!running)$('hw-controls').hidden=$('extend').open||$('hold-editor').open||$('motion-editor').open;};
}
