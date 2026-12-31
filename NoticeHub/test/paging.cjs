// Reproduce pagination against a pre-upgrade database, a real dispatcher and Edge.
const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), net = require('node:net');
const {spawn, spawnSync, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {setTimeout: sleep} = require('node:timers/promises');
const {chromium} = require('playwright');
process.chdir(path.resolve(__dirname, '..'));

async function run(tmp) {
  const probe = net.createServer().listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const port = probe.address().port;
  probe.close();
  await once(probe, 'close');
  const url = 'http://127.0.0.1:' + port;
  const opts = {windowsHide:true, encoding:'utf8'};
  const home = spawnSync('java',['-XshowSettings:properties','-version'],opts)
    .stderr.match(/java\.home = (.+)/)[1].trim();
  const java = path.join(home,'bin',process.platform==='win32'?'java.exe':'java');
  const db = path.join(tmp, 'hub');
  const jvm = ['-XX:TieredStopAtLevel=1', '-Dfile.encoding=UTF-8', '-cp', tmp + path.delimiter + 'lib/*'];
  execFileSync('javac', ['-parameters','--release','17','-encoding','UTF-8','-cp','lib/*',
    '-d',tmp,'src/cn/notice/Hub.java'], opts);
  // Legacy rows tie at the millisecond. Future timestamps for cathy make new deliveries
  // sort below the old cursor, so the test would fail without the snapshot watermark.
  const fixture = `
    CREATE TABLE projects(p VARCHAR PRIMARY KEY,rev INT NOT NULL);
    INSERT INTO projects VALUES ('seed',25);
    CREATE TABLE notices(p VARCHAR,rev INT,title VARCHAR NOT NULL,deadline VARCHAR NOT NULL,
      old_deadline VARCHAR,PRIMARY KEY(p,rev));
    INSERT INTO notices SELECT 'seed',X,'Notice '||X,'2027-03-01',NULL FROM SYSTEM_RANGE(1,25);
    CREATE TABLE inbox(uid VARCHAR,p VARCHAR,rev INT,PRIMARY KEY(uid,p,rev));
    INSERT INTO inbox SELECT 'alice','seed',X FROM SYSTEM_RANGE(1,25);
    INSERT INTO inbox SELECT 'cathy','seed',X FROM SYSTEM_RANGE(1,25);
    CREATE TABLE outbox(p VARCHAR,rev INT,uid VARCHAR,state VARCHAR DEFAULT 'PENDING',
      due BIGINT DEFAULT 0,tries INT DEFAULT 0,touched BIGINT DEFAULT 0,PRIMARY KEY(p,rev,uid));
    INSERT INTO outbox SELECT p,rev,uid,'DONE',0,1,
      CASE WHEN uid='alice' THEN 1 ELSE 4102444800000 END FROM inbox;`;
  const setup = execFileSync(java, [...jvm,'org.h2.tools.Shell','-url','jdbc:h2:file:'+db,
    '-user','sa','-password','','-sql',fixture],opts);
  assert.doesNotMatch(setup,/Exception|Error:/);
  const proc = spawn(java,[...jvm,'cn.notice.Hub','--server.port='+port,'--hub.db='+db,
    '--hub.tick=100'], {...opts,stdio:'inherit'});
  let browser;
  async function request(route, body, code=200) {
    const res = await fetch(url+route, body && {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)});
    const data = await res.json();
    assert.equal(res.status, code, JSON.stringify(data));
    return data;
  }
  const page = (user, query) => request('/api/inbox/'+user+'?'+query);
  const versions = box => box.items.map(x=>x.version);
  const publish = version => request('/api/notices',{program:'seed',version,
    title:'Notice '+version,deadline:'2027-03-01'},201);
  async function ready() {
    for (let i=0;i<300;i++) {
      if (proc.exitCode!==null) throw Error('Hub stopped');
      const health = await fetch(url+'/health').catch(()=>null);
      if (health?.ok && (await health.json()).pending===0) return;
      await sleep(200);
    }
    throw Error('Hub did not drain');
  }
  try {
    await ready();
    for(const user of ['alice','cathy'])
      await request('/api/subscriptions',{user,program:'seed'});
    const empty = await page('bob','limit=10');
    assert.deepEqual(empty,{user:'bob',items:[],snapshot:'0',nextCursor:null});
    const original = versions(await request('/api/inbox/cathy'));
    assert.deepEqual(original, Array.from({length:25},(_,i)=>25-i));
    const first = await page('cathy','limit=7');
    const query = 'cursor='+first.nextCursor;
    const invalid = ['limit=0','limit=101','limit=-1','limit=1.5','cursor=','cursor=!!!',
      'cursor='+'x'.repeat(161),'cursor='+Buffer.from('v1:cathy:2:1:3').toString('base64url')];
    for (const q of invalid) await request('/api/inbox/cathy?'+q,undefined,400);
    await request('/api/inbox/alice?'+query,undefined,400);
    const baseline = await page('cathy',query);
    assert.equal(baseline.items.length,10);
    const reads = Array.from({length:12},async()=>{
      assert.deepEqual(await page('cathy',query),baseline);
    });
    const [write] = await Promise.all([publish(26), ...reads]);
    assert.equal(write.enqueued,2);
    await ready();
    assert.deepEqual(await page('cathy',query),baseline);
    const rows = [], sizes = [];
    let box = first;
    while (true) {
      assert.equal(box.snapshot,first.snapshot);
      rows.push(...versions(box));
      sizes.push(box.items.length);
      assert(rows.length<=25 && box.items.length>0);
      if (box.nextCursor===null) break;
      box = await page('cathy','limit=7&cursor='+box.nextCursor);
    }
    assert.deepEqual(rows, original);
    assert.deepEqual(sizes,[7,7,7,4]);
    const fresh = await page('cathy','limit=100');
    assert.notEqual(fresh.snapshot, first.snapshot);
    assert.deepEqual(versions(fresh),[...original,26]);
    assert.equal(fresh.nextCursor,null);

    browser = await chromium.launch({channel:'msedge',headless:true});
    const p = await browser.newPage();
    p.setDefaultTimeout(15000);
    const errors = [];
    p.on('pageerror', e=>errors.push(e.message));
    const titles = p.locator('.row h3');
    async function visible(n) {
      await titles.nth(n-1).waitFor();
      assert.deepEqual(await titles.allTextContents(),
        Array.from({length:n},(_,i)=>'Notice '+(26-i)));
      return n;
    }
    await p.goto(url);
    const counts = [await visible(10)];
    // Delay a real second page until the new user has loaded.
    let release;
    const gate = new Promise(resolve=>{ release=resolve; });
    const route = '**/api/inbox/alice?*cursor=*';
    await p.route(route,async r=>{
      const response = await r.fetch();
      await gate;
      await r.fulfill({response});
    },{times:1});
    const sent = p.waitForRequest(route);
    await p.click('#load-more');
    await sent;
    assert(await p.isDisabled('#load-more'));
    await p.selectOption('#user','bob');
    await p.locator('#seed .follow:not(.active)').waitFor();
    const late = p.waitForResponse(route);
    release();
    await (await late).finished();
    await p.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))));
    assert.equal(await titles.count(),0);
    assert.equal(await p.locator('#load-more').count(),0);
    await p.selectOption('#user','alice');
    await visible(10);
    await p.click('#load-more');
    counts.push(await visible(20));
    await publish(27);
    await ready();
    await p.getByText('有新通知 · 刷新').waitFor();
    await visible(20);
    await p.click('#load-more');
    counts.push(await visible(26));
    assert.equal(await p.locator('#load-more').count(),0);
    await p.click('#refresh-inbox');
    await p.locator('.row h3').getByText('Notice 27',{exact:true}).waitFor();
    assert.equal(await titles.count(),10);
    assert.equal(await titles.first().innerText(),'Notice 27');
    assert.deepEqual(errors,[]);
    return {api:{migratedPerUser:original.length,parallelReads:reads.length,
      snapshotPageSizes:sizes,unique:new Set(rows).size,missing:original.filter(v=>!rows.includes(v)).length,
      duplicates:rows.length-new Set(rows).size,afterRefresh:fresh.items.length,
      invalidQueries400:invalid.length,crossUserStatus:400},
      edge:{visibleRows:counts,lateRowsAfterSwitch:0,newNoticeWhileExpanded:true,
        refreshedRows:await titles.count(),firstTitle:await titles.first().innerText(),errors}};
  } finally {
    if (proc.exitCode===null && proc.signalCode===null) {
      const ended = once(proc,'exit');
      proc.kill();
      await ended;
    }
    if (browser) await browser.close();
  }
}
fs.mkdirSync('build',{recursive:true});
const tmp = fs.mkdtempSync(path.join(process.cwd(),'build','paging-'));
run(tmp).then(report=>{
  const json = JSON.stringify(report,null,2)+'\n';
  fs.writeFileSync('paging-report.json',json);
  console.log(json);
}).catch(err=>{console.error(err);process.exitCode=1;})
  .finally(()=>fs.rmSync(tmp,{recursive:true,force:true,maxRetries:4}));
