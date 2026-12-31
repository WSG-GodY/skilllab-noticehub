const {chromium}=require('playwright');
const fs=require('fs'),path=require('path'),os=require('os'),assert=require('assert/strict'),cp=require('child_process');
async function main(){
 const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'skilllab_'));
 const child=cp.spawn(process.argv[2],['-B','server.py','--port','0','--db',path.join(tmp,'run.db')],{cwd:__dirname,windowsHide:true,stdio:['ignore','pipe','inherit']});
 let b,err=[],ok=[];
 try{
 const root=await new Promise((resolve,reject)=>{let timer=setTimeout(()=>reject(Error('startup timeout')),35000);
 child.stdout.on('data',line=>{let m=String(line).match(/http:\/\/127.0.0.1:\d+\//);if(m){clearTimeout(timer);resolve(m[0])}});child.on('exit',()=>reject(Error('server closed')))});
 b=await chromium.launch({channel:'msedge',headless:true});
 const p=await b.newPage({viewport:{width:1360,height:900}});
 p.on('pageerror',e=>err.push(e.message));p.setDefaultTimeout(15000);
 await p.goto(root);await p.waitForSelector('#caseSelect:enabled');
 const state=s=>p.waitForSelector('#status[data-state="'+s+'"]');
 await p.check('#pause');await p.click('#run');await state('paused');
 const id=await p.textContent('#taskId');
 await p.reload();await state('paused');await p.click('#resume');await state('done');
 assert.equal(await p.textContent('#taskId'),id);ok.push('刷新与任务恢复');
 assert.equal(await p.textContent('#calls'),'3');assert((await p.textContent('#result')).includes('JSONDecodeError'));ok.push('自动扩大取证窗口');
 const compare=process.argv.includes('--incremental');
 if(!compare)await p.screenshot({path:path.join(__dirname,'工作台预览.png'),fullPage:true});
 await p.fill('#line','10001');await p.click('#jump');await p.waitForSelector('#log .hit[data-line="10001"]');ok.push('回查原文');
 await p.click('#origin');await p.locator('#log .hit').filter({hasText:'decoder.py'}).waitFor();assert((await p.locator('#log .hit').textContent()).includes('decoder.py'));ok.push('回到定位行');
 await p.uncheck('#pause');await p.click('#mode-truncate');await p.click('#run');await state('insufficient');ok.push('首尾截断证据不足');
 await p.click('#mode-full');await p.click('#run');await state('done');assert.equal(await p.textContent('#calls'),'1');ok.push('完整回传');
 await p.click('#mode-archive');await p.selectOption('#caseSelect','duplicate');await p.click('#run');await state('insufficient');ok.push('多处报错转确认');
 await p.selectOption('#caseSelect','query');await p.click('#run');await state('done');assert((await p.textContent('#result')).includes('ValueError'));ok.push('切换异常案例');
 if(compare){
   await p.selectOption('#caseSelect','cursor');await p.click('#run');await state('done');
   const count=async()=>Number((await p.textContent('#tokens')).replaceAll(',',''));
   const expected=await p.textContent('#result'),full=await count();
   await p.click('#mode-incremental');await p.check('#pause');await p.click('#run');await state('paused');
   await p.reload();await state('paused');await p.click('#resume');await state('done');
   assert.equal(await p.textContent('#result'),expected);
   assert.equal(await p.textContent('#calls'),'5');
   assert((await count())<full);
   assert((await p.textContent('#steps')).includes('356 至 419'));
   console.log({prefixTokens:full,incrementalTokens:await count()});
   ok.push('增量扩窗与暂停恢复');
   await p.screenshot({path:path.join(__dirname,'results','incremental-preview.png'),fullPage:true});
 }
 await p.setViewportSize({width:390,height:850});
 assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));ok.push('手机宽度');
 assert.deepEqual(err,[]);
 fs.writeFileSync(path.join(__dirname,'results',compare?'incremental-web.json':'web-checks.json'),JSON.stringify({browser:'Edge',checks:ok},null,2));console.log(ok)
 }finally{child.kill();if(b)await b.close()}
}
main().then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)});
