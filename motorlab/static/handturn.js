function handTurn(s,pending){
  const node=$('hand-turn'), start=s.turn_start, result=s.turn_result;
  const ref=s.discovery?.inventory?.[0];
  node.hidden=pending||s.setup_complete||s.backend!=='igh'||!s.discovery?.ok||!ref?.known;
  if(node.hidden){node.dataset.key='';node.replaceChildren();return;}
  const rev=ref.settings?.resolution?.command_per_rev?.value;
  const key=[s.revision,online,s.can_control].join('|');
  const fmt=n=>n==null?'未取得':n.toLocaleString('ja-JP');
  if(node.dataset.key!==key){
    node.dataset.key=key;
    const diff=result?.difference.value;
    node.innerHTML=`<div class="turn-heading"><div class="eyebrow">設定入力なし · 読み取り専用</div>
      <h3>${start?.invalid?'接続が変わりました。測定を中止してください':start?'軸を1回転させて、手を離してください':result?'1回転の測定結果':'1回転の設定を確認'}</h3></div>
      ${start?`<p ${start.invalid?'hidden':''}>開始位置は <b>${fmt(start.position.value)} pulse</b> です。モーター軸の目印が同じ位置に戻るまで、一定方向にゆっくり1回転。抵抗があれば中止してください。停止後に終了位置を読みます。</p>
        <p>手回し中は試験を開始できません。画面を閉じる前に測定を終了してください。</p>
        <label><input id="turn-safe" type="checkbox"> 軸から手と工具を離し、停止を確認した</label>
        <div class="backend-controls"><button id="turn-end" ${start.invalid?'hidden':''} class="button primary">終了位置を読む</button>
        <button id="turn-cancel" class="button quiet">中止してスキャンに戻る</button></div>`:
      `<div class="turn-values"><div>指令の設定値<strong>${fmt(rev>0?rev:null)} ${rev>0?'pulse / 回転':''}</strong></div>
      ${result?`<div>手回しで測った位置の変化<strong>${fmt(result.feedback_per_turn.value)} pulse / 回転</strong></div>`:''}</div>
      ${result?`<p>${diff==null?'比較できる指令設定がありません。':diff===0?'設定値と同じ数でした。':'設定値との差は '+fmt(diff)+' pulse です。目印や回した回数を確認してください。'} 実測値は別に保存しました。</p>
        <a class="button secondary" href="/api/turns/${result.id}">測定結果を保存 ↓</a>`:
        `<p>${rev>0?'機器から設定値を取得しました。手回しは任意です。':'設定を取得できませんでした。手回しで実位置の変化を確認できます。'} ここで終了しても構いません。</p>`}
      <details ${!rev&&!result?'open':''}><summary>${result?'もう一度測る':'手で1回転して確認する'}</summary>
        <p>メーカーが手回しを認め、駆動を物理的に禁止した状態で位置を読める場合だけ行います。安全を確認できないときは、軸に触れずスキャンだけで終了してください。</p>
        <p>軸と固定部の目印を合わせます。手を離してから開始位置を読みます。ブラウザで設定した今回の保持許可は解除されます。機器の交換や電源の再投入後は中止して再スキャンしてください。</p>
        <label><input id="turn-safe" type="checkbox"> 駆動を禁止し、無負荷で手回し可能な状態を確認した</label>
        <button id="turn-start" class="button secondary">開始位置を読む</button>
      </details>
      <p>設備の上限が分からない場合は、ここまでで確認完了です。工程01の通信確認は任意です。</p>`}`;
    const send=name=>action(name,{manual_confirmed:$('turn-safe').checked});
    if(start){
      $('turn-end').onclick=()=>send('turn_end');
      $('turn-cancel').onclick=()=>send('turn_cancel');
    }else $('turn-start').onclick=()=>send('turn_start');
    $('turn-safe').onchange=()=>handTurn(s,pending);
  }
  const lock=busy||!online||!s.can_control;
  $('turn-safe').disabled=lock;
  node.querySelectorAll('button').forEach(b=>b.disabled=lock||!$('turn-safe').checked||(b.id==='turn-end'&&!!start?.invalid));
}
