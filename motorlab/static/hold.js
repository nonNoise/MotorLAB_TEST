// Numerical illustrations are never copied into the configuration.
function restReference(b){
  return b?`<div class="hold-baseline"><strong>工程01の実測 ｜ 励磁指令なし</strong>
    <div>開始位置 ${b.start} pulse ／ 開始位置からの最大変化 ${b.travel} pulse ／ 最大速度 ${b.speed} pulse/s</div>
    <div>位置の振れ幅（最大 − 最小）は ${b.span} pulse。保持中の偏差は工程02で初めて測れます。静止時の値は許容上限に使えません。</div></div>`:'';
}

const holdFields=[
  ['max_travel_pulses','移動上限','試験を始めた位置から、軸がどれだけ動いたか。正転と逆転の両方を監視します。','軸が干渉せずに動ける範囲を両方向で確認し、設備で決めた監視値を使います。'],
  ['max_velocity_pps','速度上限','軸の実際の回転の速さです。短い距離でも急に動けば検出できます。','モーター軸と取り付け部に許される試験中の回転速度を確認します。rpmは1分あたりの回転数です。'],
  ['max_following_pulses','許容偏差','その瞬間の目標位置と、軸の実際の位置のずれです。','保持に必要な位置精度と、設備で許容する位置ずれを確認します。ドライバのアラーム設定とは別です。']
];
function holdExamples(rev){
  const fmt=n=>n.toLocaleString('ja-JP',{maximumFractionDigits:5});
  const deg=n=>fmt(360*n/rev)+'°';
  return [
    `開始位置が −3003 で、現在位置が −3000 なら、移動量は 3 pulse（${deg(3)}）です。`,
    `100 pulse/s なら ${fmt(100*60/rev)} rpm（毎秒 ${deg(100)}）です。保持の目標速度は 0 です。`,
    `目標が −3003 で、現在位置が −3000 なら、偏差の大きさは 3 pulse（${deg(3)}）です。`
  ];
}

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
    <p>工程02は、いま軸がある位置を目標にして、励磁したときにその位置を保てるか調べます。回転の指令量はゼロです。設定する3つの上限は、想定外の動きが出たときに試験を中断するために使います。</p>
    ${restReference(h.rest_reference)}
    <form id="hold-form">
    <fieldset><legend>1 / 4　機械と停止手段</legend>
    <p>軸を停止し、電源を隔離してからアームと負荷を外してください。台座の固定、回転部の保護、可動範囲、独立した非常停止を確認します。ブラウザの停止ボタンは非常停止に使えません。</p>
    <label><input type="checkbox" name="fixture_checked" required> 無負荷、固定、保護、停止手段を確認した</label></fieldset>
    <fieldset hidden><legend>2 / 4　TLC57-Eの設定を読む</legend>
    <p>メーカーの手順に従い、PCとドライバをUSB接続します。力川の調整ソフトでEtherCAT機種とCOMポートを選択し、パラメータを読み取ってください。MotorLabから設定の書き換えは行いません。</p>
    <label>PA_002　運転モード<select name="pa002" required><option value="">実機の値を選択</option><option value="1">1　開ループ</option><option value="2">2　閉ループ</option></select></label>
    <p class="hold-note">閉ループは、センサーで実位置を読みながらずれを補正する方式です。工程02は「2」の実機が対象です。資料の初期値は「1」なので、調整ソフトで読み取った値を選んでください。</p>
    <p id="hold-mode" role="status"></p>
    <label>PA_003　1回転の指令パルス数（400～51200）<input name="pulses_per_rev" type="number" step="1" min="400" max="51200" required></label>
    <div class="hold-note">モーター軸を1回転させる指令の単位数です。メーカー資料の初期値は 10,000 pulse/回転。入力済みの値はCM4の設定で、実機の自動読取値ではありません。</div>
    <p id="hold-scale" class="hold-example" aria-live="polite"></p>
    <p>PA_014はセンサーの分解能です。PA_003には転記しません。実機の値を確認できない場合はここで中断してください。</p>
    <a href="https://www.xlichuan.com/product-xq/179.html" target="_blank" rel="noopener noreferrer">メーカー資料「TL57-E 操作手册」3.5節を参照 ↗</a></fieldset>
    <fieldset hidden><legend>3 / 4　設備で確認済みの監視上限</legend>
    <p>各上限を超えると中断します。保持中は目標が開始位置のままなので、移動量と偏差は同じ大きさになり、2つのうち小さい上限が先に効きます。</p>
    <p class="hold-note">以下の「計算例」は単位の読み方を示す架空の数値です。推奨値ではありません。指令と実位置の単位・向き、通信ウォッチドッグを確認し、設備の許容値が不明なら入力を保留してください。</p>
    <label>入力単位（変更すると下の3項目をクリアします）<select name="unit"><option value="pulse">パルス・パルス毎秒</option><option value="angle">モーター軸の角度・毎分回転数</option></select></label>
    ${holdFields.map(([key,label,meaning,source],i)=>`<div class="hold-field">
      <label>${label}（<span data-unit>${i===1?'pulse/s':'pulse'}</span>）<input type="number" name="${key}" min="1" step="1" max="2147483647" required aria-describedby="help-${key}"></label>
      <div id="help-${key}"><strong>${meaning}</strong><div class="hold-note">${source}</div>
      <div class="hold-example" data-example></div></div></div>`).join('')}
    <p id="hold-units" class="diagnosis" aria-live="polite"></p>
    <label><input type="checkbox" name="staged_hold_limits"> 工程02の監視上限を段階的に広げる</label>
    <p>選択すると、0.5秒では入力値の1/8、1秒では1/4、2秒では1/2、4秒では全量を監視上限にします（端数切り捨て、最小1）。各段階で停止とOKが必要です。異常時は上限を広げず原因を確認してください。未選択なら全段階で固定です。</p>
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
    const scale=node.querySelector('#hold-scale');
    if(!Number.isInteger(rev)||rev<400||rev>51200){
      scale.textContent='換算例　1,000 pulse/回転なら1 pulseは0.36°、10,000なら0.036°です。';
      return;
    }
    const per=(360/rev).toLocaleString('ja-JP',{maximumFractionDigits:5});
    scale.textContent=`入力値で換算　1 pulse ≈ ${per}° ／ 1回転（360°）＝ ${rev.toLocaleString('ja-JP')} pulse`;
    const examples=holdExamples(rev);
    node.querySelectorAll('[data-example]').forEach((el,i)=>el.textContent='計算例　'+examples[i]);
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
    if(step===1||step===2)units();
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
  const examples=holdExamples(rev);
  const help=`<details class="hold-help"><summary>移動上限・速度上限・許容偏差の意味と計算例</summary>
    <p>1回転 ${rev} pulse として換算した例です。推奨設定ではありません。位置保持では目標と開始位置が同じなので、移動量と偏差も同じ大きさになります。</p>
    ${holdFields.map(([,title,meaning],i)=>`<p><strong>${title}</strong>　${meaning}<br>${examples[i]}</p>`).join('')}</details>`;
  return `${help}<div class="report-table-wrap"><table class="hold-plan"><caption>工程02の監視上限（${staged?'段階式':'固定'}） ／ 1回転 ${rev} pulse</caption>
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
