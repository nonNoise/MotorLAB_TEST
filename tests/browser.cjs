// Run with PLAYWRIGHT_MODULE pointing to an installed playwright package.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root=path.resolve(__dirname,'..'), out=path.join(root,'test-artifacts');
fs.mkdirSync(out,{recursive:true});
const python=process.env.DEMO_PYTHON || path.join(root,'.venv','Scripts','python.exe');
const log=fs.openSync(path.join(out,'server.log'),'w');
const engine=spawn(python,['-m','motorlab','--port','8877'],{cwd:root,env:{...process.env,MOTORLAB_RESULTS:path.join(out,'results')},stdio:['ignore',log,log],windowsHide:true});
const url='http://127.0.0.1:8877';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let browser;
(async()=>{
  for(let i=0;i<100;i++){try{if((await fetch(url)).ok)break;}catch{}await sleep(100);}
  browser=await chromium.launch({headless:true,channel:'chrome'});
  const context=await browser.newContext({viewport:{width:1440,height:1120},deviceScaleFactor:1});
  const external=[],errors=[];
  await context.route('**/*',route=>{if(!route.request().url().startsWith(url)){external.push(route.request().url());return route.abort();}return route.continue();});
  const page=await context.newPage();page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));
  await page.goto(url);
  await page.waitForFunction(()=>document.getElementById('backend-availability').textContent.length>0);
  await page.waitForFunction(()=>!document.getElementById('setup-confirm').disabled);
  assert(!await page.locator('.content-grid').isVisible());
  assert.equal(new URL(page.url()).pathname,'/setup');
  assert(!await page.locator('#discover').isVisible());
  assert(await page.locator('#backend option[value=igh]').evaluate(el=>el.disabled));
  assert(!await page.locator('#setup-guide').isVisible());
  await page.screenshot({path:path.join(out,'00-demo-confirm.png'),fullPage:true});
  await page.locator('#setup-confirm').click();
  await page.getByRole('button',{name:'調整完了・OK →'}).waitFor();
  await page.waitForFunction(()=>!!document.getElementById('chart')._fullLayout);
  await page.screenshot({path:path.join(out,'01-setup.png'),fullPage:true});
  assert.equal(await page.getByRole('button',{name:'▶ 計測開始'}).count(),0);
  const ok=page.getByRole('button',{name:'調整完了・OK →'});
  await ok.click();await page.waitForFunction(()=>document.getElementById('check-count').textContent==='1 / 4');
  await page.locator('#duration').fill('3');
  await page.getByRole('button',{name:'条件を適用・確認をやり直す'}).click();
  await page.waitForFunction(()=>document.getElementById('check-count').textContent==='0 / 4');
  for(let test=0;test<6;test++){
    await page.waitForFunction(id=>location.pathname==='/tests/'+id,['T001','T005','T006','T013','T014','T025'][test]);
    assert(!await page.locator('.commissioning-panel').first().isVisible());
    await page.waitForFunction(()=>document.getElementById('check-count').textContent==='0 / 4');
    if(test===3)await page.screenshot({path:path.join(out,'03-load-adjustment.png'),fullPage:true});
    for(let n=1;n<=4;n++){
      await ok.click();await page.waitForFunction(n=>document.getElementById('check-count').textContent===`${n} / 4`,n);
    }
    if(test===0){
      const viewer=await context.newPage();await viewer.goto(url);
      await viewer.waitForFunction(()=>document.getElementById('connection').textContent.includes('閲覧'));
      assert(await viewer.getByRole('button',{name:'▶ 計測開始'}).isDisabled());await viewer.close();
    }
    await page.getByRole('button',{name:'▶ 計測開始'}).click();
    await page.waitForFunction(()=>document.getElementById('chart').data?.[0]?.x.length>30);
    const count=await page.evaluate(()=>document.getElementById('chart').data[0].x.length);
    await page.waitForFunction(n=>document.getElementById('chart').data[0].x.length>n,count);
    if(test===0){
      await page.evaluate(()=>socket.close());
      await page.waitForFunction(()=>reconnects>0&&online&&buffer.length>400);
      assert(await page.evaluate(()=>buffer.every((row,i)=>row[0]===i)&&document.getElementById('chart').data.length===3));
    }
    if(test===1)await page.screenshot({path:path.join(out,'02-live.png'),fullPage:true});
    const next=page.getByRole('button',{name:test===5?'全工程の結果を確認 →':'次の試験の準備へ →'});
    await next.waitFor({timeout:15000});
    await page.waitForFunction(()=>document.getElementById('chart').data[0].x.length>=3000);
    if(test===1)await page.screenshot({path:path.join(out,'04-result.png'),fullPage:true});
    const href=await page.locator('#action-body a').first().getAttribute('href');
    const csv=await (await fetch(url+href)).text();
    const rows=csv.trim().split(/\r?\n/).slice(1);
    const plotted=await page.evaluate(()=>document.getElementById('chart').data[1].y);
    assert.equal(rows.length,plotted.length);
    rows.forEach((line,i)=>assert.equal(Number(line.split(',')[3]),plotted[i]));
    await next.click();
    if(test<5){await page.getByRole('button',{name:'調整完了・OK →'}).waitFor();assert.equal(await page.getByRole('button',{name:'■ 計測を停止する'}).count(),0);}
  }
  await page.locator('#report-summary').waitFor({state:'visible'});
  assert.equal(await page.locator('.report-overview-table tbody tr').count(),6);
  assert.equal(new URL(page.url()).pathname,'/summary');
  assert(!await page.locator('.content-grid').isVisible());
  const reportHref=await page.getByRole('link',{name:'詳細レポートを開く →'}).getAttribute('href');
  const reportPage=await context.newPage();reportPage.on('pageerror',e=>errors.push(e.message));
  await reportPage.goto(url+reportHref);
  await reportPage.waitForFunction(()=>document.querySelector('#plot-T025')?.data?.[0]?.x.length===4000);
  assert.equal(await reportPage.locator('#report-results tbody tr').count(),6);
  assert.equal(await reportPage.locator('#attempt-table tbody tr').count(),6);
  const pdfHref=await reportPage.getByRole('link',{name:'PDFをダウンロード ↓'}).getAttribute('href');
  const pdfResponse=await fetch(url+pdfHref);
  assert(pdfResponse.ok);assert.equal(pdfResponse.headers.get('content-type'),'application/pdf');
  fs.writeFileSync(path.join(out,'e2e-report.pdf'),Buffer.from(await pdfResponse.arrayBuffer()));
  await reportPage.screenshot({path:path.join(out,'06-report.png'),fullPage:true});
  await page.screenshot({path:path.join(out,'07-report-overview.png'),fullPage:true});
  await reportPage.getByRole('link',{name:'保存済みレポート',exact:true}).click();
  await reportPage.getByRole('heading',{name:'保存済みレポート'}).waitFor();
  assert(await reportPage.getByRole('link',{name:'レポートを開く →'}).count()>=1);
  await reportPage.close();
  await page.getByRole('button',{name:'新しい一巡を準備する'}).click();
  await page.waitForFunction(()=>!document.getElementById('setup-confirm').disabled);
  await page.locator('#setup-confirm').click();
  for(let n=1;n<=4;n++){await ok.click();await page.waitForFunction(n=>document.getElementById('check-count').textContent===`${n} / 4`,n);}
  await page.getByRole('button',{name:'▶ 計測開始'}).click();
  await page.getByRole('button',{name:'通信断を模擬する'}).click();
  await page.getByRole('button',{name:'調整からやり直す・再試験'}).waitFor();
  assert.equal(await page.getByRole('button',{name:'次の試験の準備へ →'}).count(),0);
  await page.getByRole('button',{name:'調整からやり直す・再試験'}).click();
  await page.getByRole('button',{name:'調整完了・OK →'}).waitFor();
  await page.setViewportSize({width:820,height:1180});
  await page.screenshot({path:path.join(out,'05-tablet.png'),fullPage:true});
  const dimensions=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}));
  assert(dimensions.scroll<=dimensions.width);
  assert.deepEqual(external,[]);assert.deepEqual(errors,[]);
  console.log(JSON.stringify({passed:true,tests:['six test sequence','OK gate','condition change invalidation','viewer cannot start','live graph grows','CSV equals result graph','next never auto starts','completed report overview','six report graphs','PDF download','report archive','fault then retry','tablet layout','no external requests','no browser errors'],screenshots:out},null,2));
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(async()=>{if(browser)await browser.close();engine.kill();fs.closeSync(log);});
