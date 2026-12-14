// Preparation only. Activation remains a separate CM4 operator action.
function holdGuide(node,h) {
  const draft=h.hold_draft;
  if(draft){
    const v=draft.values;
    node.innerHTML=`<h3>設定案をCM4に保存しました（未適用）</h3>
    <p>1回転 ${v.pulses_per_rev} pulse ／ 移動上限 ${v.max_travel_pulses} pulse ／ 速度上限 ${v.max_velocity_pps} pulse/s ／ 偏差上限 ${v.max_following_pulses} pulse</p>
    ${holdTable(v,draft.staged)}
    <p>このファイルは励磁許可あり、相対移動量は未設定です。内容を照合し、下の2つのコマンド欄を手元に控えてください。再起動するとこの画面は閉じます。</p>
    <p>① 停止を現場で確認して両端末をCtrl+Cで終了します。同じ一般ユーザーで、プロジェクトのフォルダから実行します。</p>
    <strong>② C端末</strong><pre>${esc(draft.export)}
sh scripts/start-igh.sh</pre>
    <strong>③ Python端末</strong><pre>${esc(draft.export)}
.venv/bin/python -m motorlab --host ${esc(location.hostname)}</pre>
    <p>④ C端末で「指定あり」と「IDLE」を確認し、ブラウザで00の機器確認 → 01の通信試験 → 02の条件確認と進みます。保持試験の開始は別操作です。</p>
    <button type="button" class="button secondary">別の設定案を作る</button>`;
    node.querySelector('button').onclick=()=>holdGuide(node,{...h,hold_draft:null});
    return;
  }
  node.innerHTML=`<h3>現在位置保持の準備</h3>
    <form id="hold-form">
    <fieldset><legend>1 / 4　機械と停止手段</legend>
    <p>軸を停止し、電源を隔離してからアームと負荷を外してください。台座の固定、回転部の保護、可動範囲、独立した非常停止を確認します。ブラウザの停止ボタンは非常停止に使えません。</p>
    <label><input type="checkbox" name="fixture_checked" required> 無負荷、固定、保護、停止手段を確認した</label></fieldset>
    <fieldset hidden><legend>2 / 4　TLC57-Eの設定を読む</legend>
    <p>メーカーの手順に従い、PCとドライバをUSB接続します。力川の調整ソフトでEtherCAT機種とCOMポートを選択し、パラメータを読み取ってください。MotorLabから設定の書き換えは行いません。</p>
    <label>PA_002　運転モード<select name="pa002" required><option value="">実機の値を選択</option><option value="1">1　開ループ</option><option value="2">2　閉ループ</option></select></label>
    <p id="hold-mode" role="status"></p>
    <label>PA_003　1回転の指令パルス数（400～51200）<input name="pulses_per_rev" type="number" step="1" min="400" max="51200" required></label>
    <p>PA_014はエンコーダ分解能です。PA_003とは別の値です。読み取れない場合はここで中断してください。</p></fieldset>
    <fieldset hidden><legend>3 / 4　設備で確認済みの監視上限</legend>
    <p>監視上限はモーターを動かす指令値ではありません。次の3つは、異常な動きを検出して中断するための値です。試験が止まったときは上限を広げる前に原因を確認してください。</p>
    <p>軸・治具の許容範囲と指令・実位置の単位や向き、通信ウォッチドッグを確認します。01の静止データから上限は決められません。不明な場合は空欄のまま進めず、設備の仕様を確認してください。</p>
    <label>入力単位（変更すると下の3項目をクリアします）<select name="unit"><option value="pulse">パルス・パルス毎秒</option><option value="angle">モーター軸の角度・毎分回転数</option></select></label>
    ${[['max_travel_pulses','開始位置からどこまで動いたら中断するか'],['max_velocity_pps','どれだけ速くなったら中断するか'],['max_following_pulses','目標位置と実際の位置のずれをどこまで許すか']].map(([key,label],i)=>`<label>${label}（<span data-unit>${i===1?'pulse/s':'pulse'}</span>）<input type="number" name="${key}" min="1" step="1" max="2147483647" required></label>`).join('')}
    <p id="hold-units" class="diagnosis" aria-live="polite"></p>
    <label><input type="checkbox" name="staged_hold_limits"> 工程02の監視上限を段階的に広げる</label>
    <p>選択すると、確認した最大値の1/8、1/4、1/2、全量の順になります。各段階で停止し、毎回OKが必要です。異常時は次に進みません。未選択なら全段階で固定です。</p>
    <p>ソフト監視用の値です。機械端での停止を保証しません。</p></fieldset>
    <fieldset hidden><legend>4 / 4　設定案の確認</legend>
    <p id="hold-review"></p><div id="hold-preview"></div>
    <p>工程02は現在位置で0.5秒から始め、1秒、2秒、4秒と段階的に確認します。新しい設定ファイルは励磁許可あり、工程03の移動量は未設定です。保存だけでは適用も励磁も行いません。</p>
    <label><input type="checkbox" name="limits_checked" required> 実機の設定・監視上限を照合し、励磁許可を含む設定案の作成を確認した</label></fieldset>
    <div class="backend-controls"><button type="button" class="button secondary" hidden>戻る</button><button type="submit" class="button primary">確認完了・OK → 次へ</button></div>
    </form>`;
  const form=node.querySelector('form'), fields=[...form.querySelectorAll('fieldset')];
  const [back,next]=form.querySelectorAll('button'), input=form.elements;
  const limits=[input.max_travel_pulses,input.max_velocity_pps,input.max_following_pulses];
  for(const el of [input.pulses_per_rev,...limits]){
    const current=h.profile?.[el.name];
    if(Number.isInteger(current)&&current>0)el.value=current;
  }
  input.staged_hold_limits.checked=h.staged===true;
  const angle=()=>input.unit.value==='angle';
  function limit(el){
    if(!angle())return el.valueAsNumber;
    // Round down in fixed-point decimal, never round the operator's ceiling up.
    if(!/^(?:[0-9]+(?:[.][0-9]{0,6})?|[.][0-9]{1,6})$/.test(el.value) || el.value.length>24)return NaN;
    const [whole,frac='']=el.value.split('.');
    const micro=BigInt(whole+frac.padEnd(6,'0'));
    return Number(micro*BigInt(input.pulses_per_rev.valueAsNumber)/(el===input.max_velocity_pps?60000000n:360000000n));
  }
  function units(){
    const rev=input.pulses_per_rev.valueAsNumber;
    if(!Number.isInteger(rev)||rev<400||rev>51200)return;
    const values=limits.map((el,i)=>{
      const n=limit(el);
      const bad=!Number.isInteger(n)||n<1||n>2147483647;
      el.setCustomValidity(el.value && bad?'換算後に1以上の整数が必要です。角度とrpmは小数6桁までです。':'');
      if(!el.value)return '未入力';
      if(bad)return '換算範囲外';
      return angle()?n+(i===1?' pulse/s':' pulse'):
        (n*(i===1?60:360)/rev).toLocaleString('ja-JP',{maximumFractionDigits:5})+(i===1?' rpm':'°');
    });
    node.querySelector('#hold-units').textContent=
      (angle()?'PA_003で換算し、端数を切り捨てて保存':'指令と実位置の単位が一致する場合の換算')+
      ` ／ 移動上限 ${values[0]} ／ 速度上限 ${values[1]} ／ 偏差上限 ${values[2]}`;
  }
  input.unit.onchange=()=>{
    limits.forEach((el,i)=>{
      el.value='';
      el.min=el.step=angle()?'0.000001':'1';
      el.parentElement.querySelector('[data-unit]').textContent=angle()?(i===1?'rpm':'°'):(i===1?'pulse/s':'pulse');
    });
    units();
  };
  form.addEventListener('input',units);
  let step=0;
  function show(index){
    step=index;
    fields.forEach((f,i)=>{f.hidden=f.disabled=i!==step;});
    if(step===2)units();
    back.hidden=!step;
    next.textContent=step===3?'CM4に設定案を保存':'確認完了・OK → 次へ';
    input.limits_checked.checked=false;
    if(step===3)node.querySelector('#hold-preview').innerHTML=holdTable({
      pulses_per_rev:input.pulses_per_rev.valueAsNumber,
      ...Object.fromEntries(limits.map(el=>[el.name,limit(el)]))
    },input.staged_hold_limits.checked);
    if(step===3)node.querySelector('#hold-review').textContent=
      `閉ループ ／ 1回転 ${input.pulses_per_rev.value} pulse ／ 移動上限 ${limit(input.max_travel_pulses)} pulse ／ 速度上限 ${limit(input.max_velocity_pps)} pulse/s ／ 偏差上限 ${limit(input.max_following_pulses)} pulse`;
  }
  show(0);
  back.onclick=()=>show(step-1);
  input.pa002.onchange=()=>{
    const msg=input.pa002.value==='1'?'開ループでは進めません。実機の閉ループ設定を確認してください。':'';
    input.pa002.setCustomValidity(msg);
    node.querySelector('#hold-mode').textContent=msg;
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(step<3){show(step+1);return;}
    const hold={fixture_checked:input.fixture_checked.checked,limits_checked:input.limits_checked.checked,pa002:Number(input.pa002.value)};
    hold.staged_hold_limits=input.staged_hold_limits.checked;
    hold.pulses_per_rev=input.pulses_per_rev.valueAsNumber;
    for(const el of limits)hold[el.name]=limit(el);
    next.disabled=back.disabled=true;
    try{await action('stage_hold',{hold});}finally{next.disabled=back.disabled=false;}
  };
}

// Use the same integer rounding as hardware.current_limits and the C supervisor.
function holdTable(p,staged,index=-1){
  const rev=p.pulses_per_rev, max=[p.max_travel_pulses,p.max_velocity_pps,p.max_following_pulses];
  if(![rev,...max].every(n=>Number.isInteger(n)&&n>0))return '<p>監視上限は未設定です。工程01の通信試験だけなら設定は不要です。</p>';
  const rows=[0.5,1,2,4].map((seconds,i)=>{
    const cells=max.map((n,k)=>{
      const value=staged?Math.max(1,Math.floor(n*seconds/4)):n;
      const scaled=(value*(k===1?60:360)/rev).toLocaleString('ja-JP',{maximumFractionDigits:5});
      return `<td>${value} ${k===1?'pulse/s':'pulse'}<br>${scaled}${k===1?' rpm':'°'}</td>`;
    }).join('');
    return `<tr ${i===index?'aria-current="step"':''}><th>${i===index?'今回 ':''}${seconds}秒</th>${cells}</tr>`;
  }).join('');
  return `<div class="report-table-wrap"><table class="hold-plan"><caption>工程02の監視上限（${staged?'段階式':'固定'}） ／ 1回転 ${rev} pulse</caption>
    <thead><tr><th>記録時間</th><th>移動上限</th><th>速度上限</th><th>許容偏差</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${max[0]>=rev||max[2]>=rev?'<p class="diagnosis failed">移動上限または許容偏差が1回転以上です。保持中にここまでずれても上限を超えない設定です。機械の可動範囲と照合してください。</p>':''}`;
}

function setupProfile(s,pending){
  const node=$('setup-profile'), h=s.hold_setup;
  const show=h && !pending && !s.setup_complete && s.backend==='igh' && s.discovery?.ok;
  node.hidden=!show;
  if(!show){node.replaceChildren();node.dataset.key='';return;}
  const key=[s.revision,s.can_control,online].join('|');
  if(node.dataset.key===key)return;
  node.dataset.key=key;
  node.innerHTML=`<h3>工程02の初期設定（任意）</h3>
    <p>現在の設定　${esc(s.discovery.profile)} ／ ${h.enabled?'励磁許可あり':'励磁許可なし'}</p>
    ${holdTable(h.profile,h.staged)}
    <p>設定せずに「確認完了・OK」で工程01へ進めます。新しい設定案は両端末で適用するまで使われません。</p>
    <details ${h.hold_draft?'open':''}><summary>${h.hold_draft?'保存した設定案と適用手順':'1回転のパルス数・監視上限を設定する'}</summary>
    <div class="hold-guide"></div></details>`;
  const editor=node.querySelector('.hold-guide');
  if(online&&s.can_control)holdGuide(editor,h);
  else editor.textContent='操作権のある接続済みの画面で設定してください。';
}
