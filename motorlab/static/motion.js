function motionEditor(h,s){
  const container=$('motion-editor'), c=h.motion_candidate;
  if(h.kind!==2||h.series||s.hardware_state!=='SETUP'||h.blocked||!online||!s.can_control)return;
  if(!c||c.error){
    if(h.session_hold){
      container.hidden=false;
      container.innerHTML=`<summary>工程03の移動準備</summary><p>${esc(c?.error||'今回の分解能または保持結果を取得できません。工程00のスキャン値と機器設定を確認してください。')}</p>`;
      container.open=true;
    }
    return;
  }
  const p=h.session_motion?{...h.profile,...h.envelope}:c.values;
  const fields={move_pulses:'相対移動量（正負）pulse',max_travel_pulses:'開始位置からの移動上限 pulse',
    max_velocity_pps:'実速度上限 pulse/s',max_following_pulses:'偏差上限 pulse',
    min_position_pulses:'絶対位置下限 pulse',max_position_pulses:'絶対位置上限 pulse',
    max_acceleration_pps2:'指令加減速度上限 pulse/s²'};
  container.hidden=false;
  container.innerHTML=`<summary>工程03以降の移動条件を${h.session_motion?'変更':'確認'}する</summary>
    <div class="hold-guide">
    <p>今回の読取値　1回転 ${c.rev} pulse ／ エンコーダ ${c.encoder} counts/rev。工程01・02の位置幅は最大 ${c.noise} pulse、保持終了位置は ${c.center} pulse です。</p>
    <p>移動候補は静止幅を超え、エンコーダ1カウント以上になる最小の整数です。移動・速度は02で使用した上限、絶対位置は保持終了位置からその移動上限までの計算値です。偏差は移動候補と振れ幅から絞り、加速度は1秒の移動指令から算出します。</p>
    <p><strong>計算値は機械の可動限界を保証しません。</strong> 原点・正方向・停止距離を含めた余裕を確認してください。03は移動後に元の位置に戻りません。</p>
    <form id="motion-form">${Object.entries(fields).map(([key,label])=>`<label>${label}<input type="number" required step="1" name="${key}" value="${p[key]}"></label>`).join('')}
    <p id="motion-preview" aria-live="polite"></p>
    <label><input type="checkbox" name="extended" ${h.session_motion&&h.extended_allowed?'checked':''}> 同じ上限内で工程04〜18の準備も許可する（各点で別途確認）</label>
    <label><input type="checkbox" name="approved" required> 現場で軸の可動範囲・固定・独立停止と全上限を確認し、今回の移動を承認する</label>
    <button class="button primary">今回の移動条件に反映</button></form></div>`;
  const form=$('motion-form'), inputs=form.elements;
  function preview(){
    const d=inputs.move_pulses.valueAsNumber;
    $('motion-preview').textContent=Number.isFinite(d)?
      `移動角度 ${(d*360/c.rev).toFixed(4)}° ／ 保持終了位置を基準とした目標 ${c.center+d} pulse ／ 必要な指令加速度 ${6*Math.abs(d)} pulse/s²`:'移動量を入力してください。';
  }
  form.oninput=e=>{if(e.target!==inputs.approved)inputs.approved.checked=false;preview();};
  preview();
  form.onsubmit=e=>{
    e.preventDefault();
    const motion=Object.fromEntries(Object.keys(fields).map(k=>[k,inputs[k].valueAsNumber]));
    action('apply_motion',{motion:{...motion,approved:inputs.approved.checked,allow_characterization:inputs.extended.checked}});
  };
  container.ontoggle=()=>{$('hw-controls').hidden=container.open||!!$('extend')?.open;};
  container.open=!h.session_motion;
  if(container.open)$('hw-controls').hidden=true;
}
