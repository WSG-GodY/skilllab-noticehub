const {chromium}=require('playwright'),fs=require('fs'),assert=require('node:assert/strict'),path=require('path'),cp=require('child_process'),net=require('net'),os=require('os');
async function test(){
 const site=path.resolve(__dirname,'..');process.chdir(site);
 const server=net.createServer();
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const port=server.address().port;await new Promise(r=>server.close(r));
 const url='http://127.0.0.1:'+port;
 const temp=fs.mkdtempSync(path.join(os.tmpdir(),'noticeui-'));
 const home=cp.spawnSync('java',['-XshowSettings:properties','-version'],{encoding:'utf8',windowsHide:true}).stderr.match(/java\.home = (.+)/)[1].trim();
 cp.execFileSync('javac',['-parameters','--release','17','-encoding','UTF-8','-cp','lib/*','-d','build','src/cn/notice/Hub.java'],{windowsHide:true});
 const proc=cp.spawn(path.join(home,'bin',process.platform==='win32'?'java.exe':'java'),['-Dfile.encoding=UTF-8','-cp','build'+path.delimiter+'lib/*','cn.notice.Hub','--server.port='+port,'--hub.db='+path.join(temp,'hub')],{stdio:'inherit',windowsHide:true});
 let b,ok=[],errors=[];
 try{
  for(let i=0;i<400;i++){try{if((await fetch(url+'/health')).ok)break;}catch{}await new Promise(r=>setTimeout(r,250))}
  b=await chromium.launch({channel:'msedge',headless:true});
  const p=await b.newPage({viewport:{width:1280,height:905}});p.setDefaultTimeout(8500);
  p.on('pageerror',x=>errors.push(x.message));await p.goto(url);
  await p.locator('#seed .follow').click();await p.locator('#seed .active').waitFor();ok.push('订阅');
  async function send(v,date){
    await p.locator('#publisher').click();await p.fill('#deadline',date);await p.fill('#revision',String(v));await p.click('#send');
  }
  await send(1,'2027-03-10');await p.locator('.row').first().waitFor();ok.push('首次投递');
  await send(1,'2027-03-10');await p.getByText('重复公告，已自动去重').waitFor();ok.push('重放去重');
  await send(1,'2027-03-31');await p.locator('[role=alert]').waitFor();await p.getByText('关闭',{exact:true}).click();ok.push('同版冲突提示');
  await send(2,'2027-03-31');await p.locator('.changed').waitFor();assert.equal(await p.locator('.row').count(),2);
  assert.equal(await p.locator('.row del').textContent(),'2027-03-10');ok.push('延期前后日期');
  await p.reload();await p.locator('.changed').waitFor();await p.locator('#seed .active').waitFor();ok.push('刷新保留');
  await p.screenshot({path:'界面预览.png',fullPage:true});
  await p.selectOption('#user','bob');await p.locator('#seed .follow:not(.active)').waitFor();assert.equal(await p.locator('.row').count(),0);ok.push('切换用户');
  await p.selectOption('#user','alice');await p.click('#seed .active');await p.locator('#seed .follow:not(.active)').waitFor();
  await send(3,'2027-04-12');await p.getByText('发布成功，已安排 0 条通知').waitFor();
  await p.reload();await p.locator('.changed').waitFor();assert.equal(await p.locator('.row').count(),2);ok.push('退订后保留历史且不收新消息');
  await p.setViewportSize({width:390,height:844});assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));ok.push('手机宽度');
  await p.click('#operations');await p.click('#drill');await p.locator('.delivery .PENDING').waitFor();
  assert(await p.locator('#drill').isDisabled());ok.push('投递演练与自动重试');
  await p.locator('.delivery .DEAD').waitFor({timeout:15000});
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.equal(await p.locator('.reason').textContent(),'模拟入箱事务回滚');
  assert((await p.locator('.delivery').textContent()).includes('5 / 5'));
  ok.push('失败原因与五次尝试');
  await p.setViewportSize({width:1280,height:860});
  await p.screenshot({path:'投递管理预览.png',fullPage:true});
  await p.click('.retry');await p.locator('.delivery .DONE').waitFor({timeout:10000});
  assert((await p.locator('.delivery').textContent()).includes('补发 1 次'));
  assert.equal(await p.locator('.retry').count(),0);
  ok.push('人工补发后恢复');
  await p.click('.go');await p.locator('.row').filter({hasText:'累计尝试 6 次'}).waitFor();
  assert.equal(await p.locator('.row').count(),3);ok.push('返回收件箱核对唯一补发');
  assert.deepEqual(errors,[]);fs.writeFileSync('浏览器验证.json',JSON.stringify({browser:'Edge',checks:ok},null,2));console.log(ok);
 }finally{proc.kill();if(b)await b.close()}
}
test().then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)});
