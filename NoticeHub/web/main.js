const {createApp}=Vue, PAGE_SIZE=10;
createApp({
 data:()=>({users:{alice:'林同学',bob:'杨同学',cathy:'田同学'},user:'alice',projects:[],inbox:[],state:{},form:{},msg:'',problem:'',busy:false,
 nextCursor:null,snapshot:null,expanded:false,hasNew:false,paging:false,boxEpoch:0,
 ops:false,delivery:[],titles:{seed:'青年科研种子基金',innovation:'研究生创新专项',joint:'校企联合研究专项'},
 description:{seed:'关注研究生自主选题及早期探索。',innovation:'关注跨学科研究与创新实践。',joint:'关注企业联合课题和申报指南。'},stamp:0}),
 computed:{hasDrill(){return this.delivery.some(d=>d.program==='delivery_drill'&&d.user===this.user&&d.state!=='DONE')}},
 methods:{
  formatTime(v){return v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'—'},
  view(ops){this.ops=ops;this.msg='';this.load()},
  openInbox(user){this.user=user;this.ops=false;this.switchUser()},
  resetInbox(){
   this.boxEpoch++;this.inbox=[];this.nextCursor=null;this.snapshot=null;
   this.paging=false;this.expanded=false;this.hasNew=false;
  },
  page(user,cursor){
   return this.api('inbox/'+user+'?limit='+PAGE_SIZE+(cursor?'&cursor='+encodeURIComponent(cursor):''));
  },
  async more(){
   if(this.paging||!this.nextCursor)return;
   const epoch=this.boxEpoch;
   this.paging=true;
   try{
    const box=await this.page(this.user,this.nextCursor);
    if(epoch!==this.boxEpoch)return;
    this.inbox.push(...box.items);this.nextCursor=box.nextCursor;this.expanded=true;
   }catch(e){if(epoch===this.boxEpoch)this.toast('加载失败，请重试。')}
   finally{if(epoch===this.boxEpoch)this.paging=false}
  },
  async drill(){
   this.busy=true;
   try{await this.api('delivery/drill','POST',{user:this.user});this.toast('演练已开始，请观察本轮尝试次数。')}
   catch(e){this.toast(e.message)}finally{await this.load();this.busy=false}
  },
  async redrive(d){
   this.busy=true;
   const {program,version,user,round}=d;
   try{await this.api('delivery/redrive','POST',{program,version,user,round});this.toast('补发已受理，正在等待投递。')}
   catch(e){this.toast(e.message)}finally{await this.load();this.busy=false}
  },
  async api(path,method='GET',obj){
   let data=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:obj?JSON.stringify(obj):undefined,cache:'no-store'});
   const resp=await data.json();
   if(resp.error==='stale delivery')throw Error('该次失败已处理，请查看最新状态。');
   if(resp.error==='drill in progress')throw Error('还有一条演练消息未恢复，请先处理。');
   if(!data.ok)throw Error(data.status===409?(resp.error==='stale'?'当前公告已有更新，请重新打开窗口。':'同一版本的内容不一致，请增加版本号。'):'请检查标题、日期及版本号。');
   return resp;
  },
  toast(s){this.msg=s;clearTimeout(this.hide);this.hide=setTimeout(()=>this.msg='',3300)},
  async load(manual=false){
   let stamp=++this.stamp,user=this.user;
   try{
    let [catalog,box,health,delivery]=await Promise.all([this.api('projects/'+user),this.ops?null:this.page(user),fetch('/health').then(r=>r.json()),this.ops?this.api('delivery'):[]]);
    if(stamp!==this.stamp || user!==this.user)return;
    this.projects=Object.keys(this.titles).map(k=>catalog.find(c=>c.program===k));this.state=health;this.delivery=delivery;
    if(box){
     if(manual||(!this.expanded&&!this.paging)){
      this.resetInbox();this.inbox=box.items;this.nextCursor=box.nextCursor;this.snapshot=box.snapshot;
     }else this.hasNew=this.snapshot!==box.snapshot;
    }
    if(manual)this.toast(this.ops?'已刷新投递记录':'已刷新收件箱');
   }catch(e){this.toast('暂时无法连接本地服务，请检查启动窗口。')}
  },
  switchUser(){this.resetInbox();this.projects=[];this.msg='';this.load()},
  async toggle(p){
   this.busy=true;
   try{
    if(p.subscribed)await this.api('subscriptions/'+p.program+'/'+this.user,'DELETE');
    else await this.api('subscriptions','POST',{program:p.program,user:this.user});
    this.toast(p.subscribed?'已取消订阅，保留历史通知':'已订阅，后续变更会送到收件箱');
    await this.load();
   }catch(e){this.toast(e.message)}finally{this.busy=false}
  },
  reset(id){
   let p=this.projects.find(q=>q.program===id);
   this.form={program:id,title:p?.title||this.titles[id]+'申报通知',version:(p?.version||0)+1,deadline:p?.deadline||'2027-03-10'};
   this.problem='';
  },
  edit(id='seed'){this.reset(id);this.$refs.dialog.showModal()},
  async publish(){
   this.busy=true;this.problem='';
   try{
    let r=await this.api('notices','POST',this.form);
    this.$refs.dialog.close();this.toast(r.status==='duplicate'?'重复公告，已自动去重':r.status==='unchanged'?'只更新版本，未产生通知':'发布成功，已安排 '+r.enqueued+' 条通知');
    await this.load();setTimeout(()=>this.load(),550)
   }catch(e){this.problem=e.message}finally{this.busy=false}
  },
 },
 mounted(){this.load();const tick=async()=>{if(!document.hidden&&!this.busy)await this.load();this.poll=setTimeout(tick,this.ops?600:4000)};this.poll=setTimeout(tick,600)},
 beforeUnmount(){clearTimeout(this.poll);clearTimeout(this.hide)}
}).mount('#app');
