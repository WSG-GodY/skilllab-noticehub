'use strict';
const $ = id => document.getElementById(id);
const modes={archive:'按需取证',incremental:'增量扩窗',full:'完整回传',truncate:'首尾截断'};
const labels={idle:'待运行',running:'执行中',paused:'已暂停',done:'已定位',insufficient:'证据不足'};
const fmt=n=>Number(n).toLocaleString('en-US');
const element=(tag,text,cls='')=>{const el=document.createElement(tag);el.textContent=text;el.className=cls;return el;};
let cases=[],selected='archive',active=null,busy=false,excerpt=[],retry,reading=false;
const buttons=document.querySelectorAll('[data-mode]');
const pausedKey='skilllab-paused-task';
async function api(url,body){
 const res=await fetch(url,{cache:'no-store',...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
 const data=await res.json();
 if(!res.ok || data.error)throw new Error(data.error||'服务返回错误 '+res.status);
 return data;
}
const message=e=>e instanceof TypeError?'无法连接本机服务，请检查启动窗口。':e.message;
function fail(e,fn){
 $('error').hidden=false;$('error').firstElementChild.textContent=message(e);retry=fn;
}
$('retry').onclick=()=>retry?.();
function feedback(text='',success=false){
 $('feedback').hidden=!text;$('feedback').textContent=text;$('feedback').classList.toggle('ok',success);
}
function status(s){$('status').textContent=labels[s]||s;$('status').dataset.state=s}
function controls(){
 const locked=busy||reading||!cases.length;
 $('run').disabled=$('caseSelect').disabled=locked;
 $('resume').disabled=busy||reading;
 $('pause').disabled=locked;
 buttons.forEach(b=>{b.disabled=locked;b.setAttribute('aria-pressed',String(b.dataset.mode===selected))});
 $('origin').disabled=$('line').disabled=$('jump').disabled=locked||!active;
 $('copyLog').disabled=locked||!excerpt.length;
 $('run').querySelector('span').textContent=busy?'执行中…':'开始排障';
}
function caseInfo(){
 const c=cases.find(r=>r.id===$('caseSelect').value);
 if(c)$('caseInfo').replaceChildren(element('span',fmt(c.lines)+' 行日志'),element('span',c.trace),element('span',c.code));
}
$('caseSelect').onchange=caseInfo;
buttons.forEach(b=>b.onclick=()=>{selected=b.dataset.mode;controls()});
async function init(){
 $('error').hidden=true;$('net').textContent='连接中';
 try{
  const data=await api('/api/cases');cases=data.items;
  if(!cases.length)throw new Error('暂时没有可用的案例。');
  $('caseSelect').replaceChildren(...cases.map(c=>new Option(c.title,c.id)));
  $('caseSelect').value=data.default||cases[0].id;
  $('net').textContent='本机服务';$('net').dataset.ready='yes';
  try{
   const saved=JSON.parse(sessionStorage.getItem(pausedKey));
   if(saved?.status==='paused' && cases.some(c=>c.id===saved.case)){
    $('caseSelect').value=saved.case;selected=saved.mode;show(saved);
   }
  }catch{}
  caseInfo();controls();
 }catch(e){$('net').dataset.ready='no';$('net').textContent='未连接';fail(e,init)}
}
function logText(s,el){
 for(const word of s.split(/(\bERROR\b|\bWARN\b|trace=[^ ]+)/)){
  if(word==='ERROR')el.append(element('strong',word));
  else if(word==='WARN')el.append(element('em',word));
  else if(word.startsWith('trace='))el.append(element('span',word,'trace'));
  else el.append(document.createTextNode(word));
 }
}
function showLines(rows,anchor){
 const log=$('log');excerpt=rows||[];
 $('line').value=anchor||'';log.replaceChildren();
 if(!excerpt.length){
  log.append(element('p','当前没有日志片段，可输入行号回查原文。','empty'));$('range').textContent='按行回查';return;
 }
 let prev;
 for(const row of excerpt){
  if(prev && row.n>prev+1)log.append(element('div','　　…','gap'));
  prev=row.n;
  const entry=element('div','','entry'+(row.n===anchor?' hit':''));
  entry.dataset.line=row.n;
  const code=element('code','');
  logText(String(row.text),code);
  entry.append(element('span',row.n,'num'),code);
  log.append(entry);
 }
 $('range').textContent='第 '+excerpt[0].n+' – '+excerpt[excerpt.length-1].n+' 行';
 requestAnimationFrame(()=>{
  const hit=log.querySelector('.hit');
  if(hit)log.scrollTop+=hit.getBoundingClientRect().top-log.getBoundingClientRect().top-(log.clientHeight-hit.offsetHeight)/2;
 });
}
function show(data){
 active=data;
 const item=cases.find(r=>r.id===data.case);
 const r=data.result;
 status(data.status);
 $('current').textContent=[item?.title||data.case,modes[data.mode]].join('　/　');
 $('result').textContent=r?r.exception+' · '+r.file+' 第 '+r.line+' 行':data.status==='paused'?'已保存检查点':'未能确认异常位置';
 $('description').textContent=r?'函数 '+r.function+'　·　原始日志第 '+r.log_line+' 行　'+data.message:data.message;
 $('taskId').hidden=false;$('taskId').textContent='任务 '+data.id;
 $('resume').hidden=data.status!=='paused';
 $('calls').textContent=fmt(data.calls);$('tokens').textContent=fmt(data.tokens);
 $('steps').replaceChildren(...data.steps.map((step,index)=>{
  const li=element('li','');
  li.append(element('span',index+1),element('h3',step.name),element('p',step.detail));
  return li;
 }));
 $('count').textContent=data.steps.length+' 步';
 $('stepEmpty').hidden=!!data.steps.length;
 $('line').max=item?.lines||'';
 showLines(data.excerpt,data.anchor);
 try{
  if(data.status==='paused')sessionStorage.setItem(pausedKey,JSON.stringify(data));
  else sessionStorage.removeItem(pausedKey);
 }catch{}
}
async function run(resume){
 if(busy||reading)return;
 const body=resume?{id:active.id}:{case:$('caseSelect').value,mode:selected,pause:$('pause').checked};
 busy=true;controls();feedback();$('error').hidden=true;status('running');
 try{show(await api(resume?'/api/resume':'/api/run',body))}
 catch(e){status(active?.status||'idle');fail(e,()=>run(resume))}
 finally{busy=false;controls()}
}
$('run').onclick=()=>run(false);
$('resume').onclick=()=>run(true);
async function jump(line){
 if(!active||busy||reading)return;
 reading=true;controls();feedback();
 try{
  const r=await api('/api/evidence?'+new URLSearchParams({id:active.id,line}));
  showLines(r.excerpt,r.anchor);
 }catch(e){feedback(message(e))}
 finally{reading=false;controls()}
}
$('jumpForm').onsubmit=e=>{e.preventDefault();jump(Number($('line').value))};
$('origin').onclick=()=>jump(active.anchor);
$('copyLog').onclick=async()=>{
 try{
  await navigator.clipboard.writeText(excerpt.map(r=>r.n+'  '+r.text).join('\n'));
  feedback('已复制当前日志片段。',true);
 }catch{feedback('浏览器未允许复制，请手动选择日志原文。')}
};
init();
