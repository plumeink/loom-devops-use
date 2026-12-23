'use strict';
const $ = id => document.getElementById(id);
const paths = {
  link:'M10 14a5 5 0 0 1 0-7l3-3a5 5 0 0 1 7 7l-3 3M14 10a5 5 0 0 1 0 7l-3 3a5 5 0 0 1-7-7l3-3',
  key:'M11 13a6 6 0 1 1 3 3L7 23H2v-5l2-2h3v-3zM17 7h.1',
  shield:'M12 2l8 3v6q0 7-8 11-8-4-8-11V5l8-3zm-4 10 3 3 5-6',
  arrow:'M3 12h18m-7-7 7 7-7 7', right:'m9 6 6 6-6 6', down:'m6 9 6 6 6-6', sort:'m8 9 4-4 4 4m-8 6 4 4 4-4',
  stack:'m2 7 10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  box:'m3 7 9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  grid:'M3 3h7v7H3zm11 0h7v7h-7zM3 14h7v7H3zm11 0h7v7h-7z',
  flow:'M9 3h6v5H9zM3 16h6v5H3zm12 0h6v5h-6zM6 16v-4h12v4M12 8v4',
  clock:'M3 11a9 9 0 1 1 2 7M3 5v6h5m4-4v6l3 2',
  folder:'M2 7q0-3 3-3h5l2 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2zM2 10h20',
  server:'M3 3h18v7H3zM3 14h18v7H3zM7 6.5h.1M7 17.5h.1',
  logout:'M10 4H5Q3 4 3 6v12q0 2 2 2h5M9 12h12m-5-5 5 5-5 5',
  panel:'M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2zm4 0v16',
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0ZM16 16l5 5',
  moon:'M21 14A9.5 9.5 0 0 1 10 3 9.2 9.2 0 1 0 21 14Z',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  refresh:'M20 10a8 8 0 0 0-14-4L3 9V3m0 6h6m-5 5a8 8 0 0 0 14 4l3-3v6m0-6h-6',
  plus:'M5 12h14M12 5v14', expand:'M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5',
  filter:'M3 7h10m4 0h4M3 17h4m4 0h10M17 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0M11 17a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
  x:'m6 6 12 12M6 18 18 6', pulse:'M2 12h5l3-9 4 18 3-9h5',
  external:'M13 4h7v7m0-7L9 15m0-10H5Q3 5 3 7v12q0 2 2 2h12q2 0 2-2v-5',
  copy:'M9 9h12v12H9zM5 15H3V3h12v2', check:'m5 12 5 5L20 6',
  terminal:'M4 5l7 7-7 7m9 0h7', branch:'M5 4v16M5 12h8q5 0 5-5V4M15 4a3 3 0 1 1 6 0 3 3 0 1 1-6 0',
  cube:'m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10',
  spark:'M11 3q1 9 9 10-8 1-9 9-1-8-9-9 8-1 9-10zM19 2v6m-3-3h6',
  world:'M22 12a10 10 0 1 0-20 0 10 10 0 1 0 20 0ZM2 12h20M12 2c-6 4-6 16 0 20 6-4 6-16 0-20Z',
};
function node(tag,css='',...children){
  const n=document.createElement(tag);
  n.className=css;
  for(const child of children) if(child!=null)n.append(child);
  return n;
}
function svg(ref,css=''){
  const ns='http://www.w3.org/2000/svg';
  const s=document.createElementNS(ns,'svg'),path=paths[ref];
  s.setAttribute('aria-hidden','true');
  s.setAttribute('class',css||(path?'ico':'object'));
  const p=document.createElementNS(ns,path?'path':'use');
  if(path){s.setAttribute('viewBox','0 0 24 24');p.setAttribute('d',path)}
  else p.setAttribute('href','#'+ref);
  s.append(p);
  return s;
}
document.querySelectorAll('[data-icon]').forEach(i=>i.replaceWith(svg(i.dataset.icon)));
document.querySelectorAll('.host').forEach(n=>n.textContent=location.host);
const actions={publish:'构建并发布',deploy:'安装已有版本',rollback:'回滚版本',build:'构建候选版本',set_ingress:'变更网络入口',change_runtime:'启停与扩容',undeploy:'下线服务',backup:'备份',restore:'恢复备份',prune:'清理旧制品',set_policy:'设置维护策略',save_project:'登记项目',remove_project:'移除项目'};
const pages={overview:'运行概览',deployment:'服务部署',network:'网络入口',activity:'操作记录',project:'项目',environment:'环境',search:'搜索结果'};
const kinds={project:'项目',environment:'环境',deployment:'部署'};
const results={queued:'排队中',running:'执行中',succeeded:'已完成',failed:'失败',blocked:'受阻',not_accepted:'尚未受理',cancelled:'已取消',unknown:'待核实',rolled_back:'已回滚'};
const steps={started:'开始执行',verified:'验证通过',switching:'切换版本',healthy:'健康检查通过',build:'构建制品',ingress:'更新入口',scale:'调整副本',restart:'重启服务',probe:'健康检查',...results};
const states={running:'运行中',stopped:'已停止',removed:'已下线',failed:'失败',starting:'启动中',unknown:'待核实'};
const errorText={denied:'凭据无效或没有访问权限',read_only:'当前站点只允许读取',stale_plan:'资源已变化，请重新预检',approval_required:'尚未收到站点批准，请保留这份计划。',invalid_input:'请检查变更参数',invalid_fields:'请核对参数名称和必填项',not_found:'没有找到该资源',not_running:'服务未运行',manager_busy:'站点繁忙，请稍后再试',stale_cursor:'资源已变动，请刷新后重试',dns_not_ready:'解析尚未就绪',tls_not_ready:'证书尚未就绪',business_not_ready:'业务响应尚未通过',wrong_route:'命中其他入口',auth_not_enforced:'访问控制未生效',network_unavailable:'网络不可用'};
const stale=Symbol('superseded');
let token='',page='overview',env='',resources=[],catalog=[],routeChoices=[],currentRoute='',listCursor='',historyCursor='';
let dirty=false;
let target={},resource={},detail={},edit=null,plan=null,job=null,epoch=0,revision=0,panel=0,formVersion=0,noticeTimer;
const cache=new Map();
function notice(text,error=false){
  const msg=$('message');
  (document.querySelector('dialog[open]#editor')||document.querySelector('dialog[open]#drawer')||document.body).append(msg);
  msg.toggleAttribute('data-error',error);msg.textContent=text;msg.hidden=!text;
  clearTimeout(noticeTimer);
  noticeTimer=setTimeout(()=>msg.hidden=true,5000);
}
function safe(fn){
  return async e=>{
    e?.preventDefault();
    try{await fn(e)}catch(err){if(err!==stale)notice(errorText[err.message]||err.message,true)}
  };
}
function button(text,fn,css='normal',icon){
  const b=node('button',css,icon&&svg(icon),text);
  b.type='button';b.onclick=safe(fn);
  return b;
}
function copy(text){
  const b=button('',async()=>{
    await navigator.clipboard.writeText(text);
    b.replaceChildren(svg('check'));b.classList.add('copied');
    setTimeout(()=>{b.replaceChildren(svg('copy'));b.classList.remove('copied')},1500);
  },'icon','copy');
  b.title='复制';b.setAttribute('aria-label','复制');return b;
}
function options(el,list,value){
  el.replaceChildren(...list.map(([key,label])=>new Option(label,key)));
  if(list.some(([key])=>key===value))el.value=value;
}
function formatTime(v){
  if(!v)return '—';
  return new Date(v).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
}
function targetOf(row){return {[row.kind]:row[row.kind]}}
function nameOf(row){return row.name||row[row.kind]||row.deployment||'—'}
function raw(d){return node('pre','',JSON.stringify(d,null,2))}
function badge(label,tone=''){return node('span','badge '+tone,node('b','dot'),label)}
function mark(row){
  const key=row.project||row.environment||nameOf(row);
  const seed=Array.from(key).reduce((x,l)=>x+l.charCodeAt(0),0);
  const glyph=row.kind==='environment'?'server':row.kind==='project'?'folder':['world','spark','box','terminal','flow','stack','server'][seed%7];
  return node('span','mark color'+(seed%5),svg(glyph));
}
function pairs(data){
  const dl=node('dl');
  for(const [title,value] of Object.entries(data)){
    if(value==null||value==='')continue;
    dl.append(node('dt','',title),node('dd','',Array.isArray(value)?value.join('、')||'—':value));
  }
  return dl;
}
async function call(action,input){
  if(!token)throw stale;
  const id=epoch,controller=new AbortController(),timer=setTimeout(()=>controller.abort(),30000);
  let r,data;
  try{
    r=await fetch('/v1/call',{method:'POST',redirect:'error',credentials:'omit',signal:controller.signal,
      headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify({action,input})});
    data=await r.json();
  }catch{throw Error('无法读取站点响应，请检查连接')}
  finally{clearTimeout(timer);if(id!==epoch)throw stale}
  if(!r.ok)throw Error(data.error||'请求失败');
  return data;
}
async function discover(input={},retry=true){
  const all=[];let cursor;
  try{
    do{
      const res=await call('discover',{...input,limit:50,...(cursor?{cursor}:{})});
      all.push(...res.items);cursor=res.cursor;
    }while(cursor);
  }catch(e){if(e.message==='stale_cursor'&&retry)return discover(input,false);throw e}
  return all;
}
function mobile(){return matchMedia('(max-width:800px)').matches}
function nav(open){
  $('app').classList.toggle('open',open&&mobile());
  $('sidebar').inert=mobile()&&!open;
  $('toggle').setAttribute('aria-expanded',String(mobile()?open:!$('app').classList.contains('fold')));
}
$('toggle').onclick=()=>{if(!mobile())$('app').classList.toggle('fold');nav(true)};
$('scrim').onclick=()=>nav(false);
matchMedia('(max-width:800px)').onchange=()=>nav(false);
$('theme').onclick=()=>{
  const dark=document.documentElement.classList.toggle('dark');
  $('theme').replaceChildren(svg(dark?'sun':'moon'));
};
function signout(){
  epoch++;revision++;panel++;formVersion++;token='';env='';currentRoute='';page='overview';
  resources=[];catalog=[];routeChoices=[];cache.clear();plan=job=edit=null;target={};resource={};detail={};
  historyCursor=listCursor='';dirty=false;
  wireObserver.disconnect();$('track').onclick=null;
  $('filter').value='';$('editTitle').textContent=$('kind').textContent='';
  $('changeTitle').textContent='';
  document.querySelectorAll('dialog[open]').forEach(d=>d.close());
  for(const e of ['list','result','record','details','routes','planView','fields','graph','flowSelect','flowHealth','envSelect','expanded','summary','networkIntro','changeScope','resourceIcon','envName','subtitle','count','depCount','error'])$(e).replaceChildren();
  for(const e of ['args','publishDomain','routeDomain','routeEndpoint','credential'])$(e).value='';
  for(const e of ['preview','status','history','confirm','next','progress','health','updates','networkTab'])$(e).disabled=true;
  $('approval').hidden=$('ingressForm').hidden=true;$('ack').checked=false;
  $('search').reset();$('ingressForm').reset();$('app').hidden=true;$('welcome').hidden=false;
  $('app').classList.remove('fold','open');notice('');$('credential').focus({preventScroll:true});
}
$('logout').onclick=signout;
$('login').onsubmit=safe(async()=>{
  const form=$('login');
  if(form.classList.contains('busy'))return;
  token=$('credential').value.trim();$('credential').value='';epoch++;
  if(!token)throw Error('请填写管理凭据');
  form.classList.add('busy');form.querySelector('button').disabled=true;
  try{
    const index=await discover();
    notice('');$('welcome').hidden=true;$('app').hidden=false;
    install(index);showPage('overview');
  }catch(e){signout();throw e}
  finally{form.classList.remove('busy');form.querySelector('button').disabled=false}
});
function install(index){
  catalog=index;cache.clear();
  const envs=[...new Set(index.map(i=>i.environment).filter(Boolean))];
  options($('envSelect'),envs.length?envs.map(k=>[k,k]):[['','全部资源']],env);
  env=$('envSelect').value;
  $('envSelect').disabled=envs.length<2;
}
function inScope(row){return !env||!row.environment||row.environment===env||row.kind==='environment'}
const scopedDeployments=()=>catalog.filter(i=>i.kind==='deployment'&&inScope(i));
function current(el,active){
  if(active)el.setAttribute('aria-current','page');
  else el.removeAttribute('aria-current');
}
function heading(){
  $('envName').textContent=env||'全部资源';
  $('crumbTitle').textContent=$('title').textContent=pages[page];
  const deps=scopedDeployments();
  $('depCount').textContent=deps.length;
  $('subtitle').textContent=page==='overview'?[
    deps.length+' 个部署',deps.filter(i=>i.state==='running').length+' 个运行中',
    new Set(deps.flatMap(i=>i.domains||[])).size+' 个域名'
  ].join('   ·   '):'';
  $('listTitle').textContent=page==='overview'?'服务部署':page==='search'?'匹配的资源':({network:'域名与服务',activity:'最近操作',deployment:'部署列表',environment:'环境列表',project:'项目列表'})[page];
  for(const b of $('menu').querySelectorAll('button'))current(b,b.dataset.page===page);
  $('create').hidden=page==='activity';
  $('create').querySelector('span').textContent=page==='project'?'登记项目':'新建部署';
  $('filterLabel').hidden=!['overview','deployment'].includes(page);
  $('back').hidden=page!=='search';
  $('next').hidden=true;$('next').disabled=true;
  $('topology').hidden=true;$('error').hidden=true;
}
function showPage(next,query='',keepNav=false){
  if(!keepNav)nav(false);
  page=next;const v=++revision;
  $('filter').value='';
  if(page!=='search')$('search').reset();
  heading();
  $('list').replaceChildren();$('count').textContent='';
  if(page==='activity'){
    if(!env){empty('暂无可查询的环境');return}
    return activity(v);
  }
  if(page==='search'){
    $('list').append(node('p','empty','正在搜索…'));
    return discover({query}).then(r=>{if(v===revision){resources=r;renderList()}});
  }
  resources=['overview','network'].includes(page)?scopedDeployments():catalog.filter(i=>i.kind===page&&inScope(i));
  renderList();
}
$('menu').querySelectorAll('button').forEach(b=>b.onclick=safe(()=>showPage(b.dataset.page)));
$('back').onclick=safe(()=>showPage('overview'));
$('envSelect').onchange=safe(()=>{env=$('envSelect').value;return showPage('overview')});
$('filter').onchange=()=>{revision++;renderList()};
$('search').onsubmit=safe(()=>{const q=$('search').elements[0].value.trim();return showPage(q?'search':'overview',q)});
$('search').elements[0].oninput=e=>{if(!e.target.value&&page==='search')showPage('overview')};
document.addEventListener('keydown',e=>{
  if(!token||document.querySelector('dialog[open]')||e.isComposing)return;
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();nav(false);$('search').elements[0].focus();$('search').elements[0].select();
  }
  if(e.key==='Escape'){nav(false);if(page==='search')showPage('overview')}
});
async function refresh(){
  const v=revision;
  $('reload').disabled=true;
  try{
    const all=await discover();
    if(v===revision){install(all);await showPage(page,$('search').elements[0].value.trim(),true);if(token)notice('已刷新')}
  }finally{$('reload').disabled=false}
}
$('reload').onclick=safe(refresh);
function empty(text){$('list').replaceChildren(node('div','empty',svg('box'),text))}
function warn(r){return r.health&&r.health!=='healthy'||['pending','unknown'].includes(r.ingress_status)||r.state==='failed'}
function pill(r){
  const label=states[r.state]||r.state||'未观测';
  return badge(label,r.state==='running'?'ok':r.state==='failed'?'bad':'');
}
function ingressLabel(r){
  return ({verified:'公网验证通过',local_only:'仅本地',pending:'等待公网验证',unknown:'待核实',disabled:'已停用'})[r.ingress_status]||'暂无公网验证';
}
function routesFor(d){return (d.ingress||[]).filter(r=>!r.deny)}
function receipt(d,r){return d.routes?.find(p=>p.ingress_id===r.ingress_id)}
function urlFor(d,r){
  const p=receipt(d,r);
  if(p?.public_check!=='passed'||r.deny||!p.url)return '';
  try{
    const url=new URL(p.url);
    if(url.protocol!=='https:'||url.username||url.password||url.port||!p.domain||p.domain!==r.domain)return '';
    if(url.hostname!==r.domain&&!(r.domain.startsWith('*.')&&url.hostname.endsWith(r.domain.slice(1))))return '';
    const checks=(d.public_checks||[]).filter(c=>c.domain===r.domain&&c.business==='passed');
    const paths=checks.flatMap(c=>c.requests||[]).filter(i=>i.ingress_id===r.ingress_id&&i.status===200&&
      i.path?.startsWith(r.path)&&!i.path.includes('//')&&!i.path.includes('..'));
    const dir=paths.find(i=>i.path.endsWith('/'))||paths.find(i=>i.path.startsWith('/.well-known/'));
    if(dir)url.pathname=dir.path;
    return url.href;
  }catch{return ''}
}
function link(url,label){
  const a=node('a','external',label,svg('external'));a.href=url;a.target='_blank';a.rel='noopener noreferrer';return a;
}
function serviceRow(r){
  const d=cache.get(r.deployment)||r;
  const icon=mark(d.project?d:r);
  const row=node('div','service');
  const open=button(node('span','grow',node('b','clip',nameOf(r)),node('small','clip',r.project||r.deployment)),()=>openResource(r,page==='network'?'network':'status'),'service-name');
  open.prepend(icon);
  const ingress=routesFor(d)[0],url=ingress&&urlFor(d,ingress);
  const domain=ingress?.domain||r.domains?.[0];
  const address=node('div','address',url?link(url,domain):domain||'—');
  const extra=(r.domains?.length||0)-1;
  if(extra>0)address.append(node('small','', '+'+extra));
  const members=[...new Set(Object.values(d.ingress_members||{}).flat())];
  const replicas=node('span','replicas',svg('stack'),members.length?String(members.length):d.replicas||'—');
  replicas.title=members.length?'配置成员 · '+members.join('、'):'配置副本';
  const verdict=node('span','verdict',d.ingress_status==='verified'?svg('check'):null,
    d.ingress_status==='verified'?'已验证':domain?ingressLabel(d):'未开放');
  if(d.ingress_status==='verified')verdict.classList.add('verified');
  const version=node('span','version',d.version||'—');
  const arrow=node('span','icon go',svg('right'));
  if(page==='network'){
    const entries=routesFor(d);
    const edges=[...new Set(entries.flatMap(i=>i.edges))],tunnels=[...new Set((d.routes||[]).flatMap(i=>i.tunnels))];
    const links=entries.map(i=>{
      const href=urlFor(d,i);
      return href?link(href,i.domain+i.path):node('span','',i.domain+i.path);
    });
    const block=node('div','address',...(links.length?links:[r.domains?.join('、')||'配置入口']));
    row.classList.add('network-row');
    row.append(open,block,node('span','edge',edges.join('、')||r.edges?.join('、')||'—'),
      node('span','tunnels',tunnels.join('、')||r.tunnels?.join('、')||'—'),verdict,arrow);
  }else row.append(open,pill(d),version,address,verdict,replicas,arrow);
  row.onclick=safe(e=>{if(!e.target.closest('a,button'))return openResource(r,page==='network'?'network':'status')});
  return row;
}
function renderList(){
  const v=revision,f=$('filterLabel').hidden?'':$('filter').value;
  let rows=resources.filter(r=>!f||(f==='attention'?warn(r):r.state===f));
  $('count').textContent=rows.length;
  $('list').replaceChildren();
  if(page==='overview')renderGraph();
  if(!rows.length){empty(page==='search'?'没有匹配的资源':'暂无符合条件的记录');return}
  if(['overview','deployment','network'].includes(page)){
    const network=page==='network';
    const titles=network?['服务 / 项目','域名与路径','公网节点','穿透线路','公网入口','']:['服务 / 项目','状态','版本','访问域名','公网入口','副本',''];
    $('list').append(node('div',network?'service network-row columns':'service columns',...titles.map(t=>node('span','',t))));
    const queue=[];
    for(const r of rows){
      const line=serviceRow(r);
      $('list').append(line);
      if(!cache.has(r.deployment))queue.push({r,line});
    }
    // Hydrate visible rows in pairs without scheduling health checks.
    async function hydrate(){
      while(v===revision&&queue.length){
        const {r,line}=queue.shift();
        try{
          const data=await call('status',{target:targetOf(r)});
          if(v!==revision)return;
          cache.set(r.deployment,data);
          const active=line.contains(document.activeElement),updated=serviceRow(r);
          line.replaceWith(updated);
          if(active)updated.querySelector('button').focus({preventScroll:true});
          if(page==='overview')renderGraph();
        }catch(e){if(e!==stale&&v===revision)line.title='详情暂不可用，请刷新重试'}
      }
    }
    Promise.all([hydrate(),hydrate()]).then(()=>{
      if(v===revision&&page==='overview'&&routeChoices.length&&!currentRoute)renderGraph(true);
      if(v===revision&&page==='overview'&&!routeChoices.length&&!$('topology').hidden){
        $('graph').replaceChildren(node('div','empty','入口配置暂不可用，请刷新重试'));
      }
    });
  }else{
    for(const r of rows){
      const entry=button(node('div','grow',node('b','',nameOf(r)),node('small','',r.domains?.join(' · ')||kinds[r.kind])),()=>openResource(r),'resource');
      entry.prepend(mark(r));entry.append(node('small','',kinds[r.kind]),svg('right'));
      $('list').append(entry);
    }
  }
}

// The map is a projection of the selected ingress receipt, never traffic telemetry.
// Position wires from the actual endpoints so zoom, device width and replica count
// cannot detach them. A moving dash indicates direction only, not measured traffic.
function wires(flow){
  flow.querySelector('.wires')?.remove();
  if(!flow.clientWidth)return;
  const ns='http://www.w3.org/2000/svg',layer=document.createElementNS(ns,'svg');
  layer.setAttribute('class','wires');layer.setAttribute('aria-hidden','true');
  const root=flow.getBoundingClientRect();
  function draw(line){
    const p=document.createElementNS(ns,'path');p.setAttribute('d',line);
    layer.append(p,p.cloneNode());
  }
  const mid=(b,axis)=>axis==='x'?(b.left+b.right)/2-root.left:(b.top+b.bottom)/2-root.top;
  const nodes=Array.from(flow.querySelectorAll('.station'),n=>{
    // Measure the stationary box so the entrance animation cannot shift the anchors.
    const slot=n.getBoundingClientRect(),width=n.querySelector('.object').getBoundingClientRect().width;
    const x=(slot.left+slot.right)/2,half=width*.38;
    return {left:x-half,right:x+half,top:slot.top,bottom:slot.top+width};
  });
  for(let i=1;i<nodes.length;i++){
    const a=nodes[i-1],b=nodes[i],y=mid(a,'y');
    if(Math.abs(mid(b,'y')-y)>10){
      const label=flow.querySelectorAll('.station small')[i-1].getBoundingClientRect();
      draw('M'+mid(b,'x')+' '+(label.bottom-root.top+2)+' V'+(b.top-root.top+4));
    }else{
      draw('M'+(a.right-root.left-3)+' '+y+' H'+(b.left-root.left+3));
    }
  }
  const end=nodes.at(-1),y=mid(end,'y');
  for(const member of flow.querySelectorAll('.member')){
    const r=member.getBoundingClientRect(),reverse=r.right<end.left;
    const start=(reverse?end.left+4:end.right-4)-root.left;
    const dest=(reverse?r.right:r.left)-root.left;
    const x=(start+dest)/2,dy=mid(r,'y');
    draw('M'+start+' '+y+' H'+(start*.7+x*.3)+' C'+x+' '+y+' '+x+' '+dy+' '+(x*.3+dest*.7)+' '+dy+' H'+dest);
  }
  flow.prepend(layer);
}
const wireObserver=new ResizeObserver(entries=>entries.forEach(e=>wires(e.target)));
function attachFlow(parent,flow){
  const old=parent.querySelector('.flow');
  if(old)wireObserver.unobserve(old);
  parent.replaceChildren(flow);wireObserver.observe(flow);
}
function renderGraph(finished=false){
  const all=scopedDeployments();
  routeChoices=all.flatMap(r=>{
    const d=cache.get(r.deployment);
    return d?routesFor(d).map(route=>({row:r,d,route,key:r.deployment+'@'+route.ingress_id})):[];
  });
  const pending=all.some(r=>r.domains?.length&&!cache.has(r.deployment));
  if(!finished&&!currentRoute&&routeChoices.length){
    const first=all.find(r=>r.domains?.length);
    if(first&&!cache.has(first.deployment)&&pending&&$('graph').childElementCount)return;
  }
  $('topology').hidden=!routeChoices.length&&!pending;
  $('enlarge').disabled=!routeChoices.length;
  if(!routeChoices.length){
    $('flowHealth').replaceChildren();$('flowSelect').replaceChildren();
    const previous=$('graph').querySelector('.flow');
    if(previous)wireObserver.unobserve(previous);
    $('graph').replaceChildren(node('div','empty','正在读取入口配置…'));return;
  }
  options($('flowSelect'),routeChoices.map(({key,row,d,route})=>[key,nameOf(row)+(routesFor(d).length>1?' · '+route.domain+route.path:'')]),currentRoute);
  const present=routeChoices.find(c=>c.key===currentRoute);
  if(!present||$('graph').firstChild?.receipt!==present.d)paintGraph();
}
function paintGraph(){
  currentRoute=$('flowSelect').value;
  const choice=routeChoices.find(i=>i.key===currentRoute);
  if(!choice)return;
  const {d,row,route:r}=choice,p=receipt(d,r),verified=p?.public_check==='passed';
  const graph=$('graph'),url=urlFor(d,r);
  const host=url?link(url,r.domain):r.domain;
  $('flowHealth').replaceChildren(badge(verified?'公网已验证':ingressLabel(d),verified?'ok':'warn'));
  const nodes=[['globe','访问域名',host],['machines','公网节点',r.edges.join(' / ')]];
  if(p?.tunnels?.length)nodes.push(['tunnel','穿透线路',p.tunnels.join(' / ')]);
  nodes.push(['cluster','服务部署',nameOf(row)]);
  const flow=node('div','flow'+(verified?' online':''));
  for(const [shape,label,value] of nodes){
    const cell=node('div','station',svg(shape),node('strong','',value),node('small','',label));
    if(shape==='cluster'){
      const detailBtn=button(nameOf(row),()=>openResource(row,'network'),'text');
      cell.querySelector('strong').replaceChildren(detailBtn);
    }
    flow.append(cell);
  }
  const outputs=node('div','outputs');
  for(const m of p?.members||[]){
    outputs.append(node('span','member',svg('cube'),m));
  }
  if(!outputs.childElementCount)outputs.append(node('span','member','暂无路由成员'));
  outputs.append(node('small','', '路由成员'));
  flow.receipt=d;flow.append(outputs);attachFlow(graph,flow);
  if($('expanded').open)drawExpanded();
}
function drawExpanded(){
  const dialog=$('expanded'),x=button('',()=>dialog.close(),'icon','x');
  x.setAttribute('aria-label','关闭链路');
  attachFlow(dialog,$('graph').firstChild.cloneNode(true));
  dialog.prepend(node('header','',node('h2','grow','服务链路'),x));
  dialog.querySelector('button.text').onclick=()=>{dialog.close();safe(()=>openResource(routeChoices.find(c=>c.key===currentRoute).row,'network'))()};
}
$('flowSelect').onchange=paintGraph;
$('enlarge').onclick=()=>{drawExpanded();$('expanded').showModal()};
function historyRow(op){
  const title=actions[op.action]||({healthcheck:'检查健康'})[op.action]||op.action;
  const dep=catalog.find(i=>i.deployment&&i.deployment===op.deployment);
  const label=dep?nameOf(dep):op.project||op.environment;
  const b=button(node('span','grow',node('b','',title),node('small','',label||op.operation_id)),()=>operation({operation_id:op.operation_id},op),'resource historyRow');
  b.prepend(node('span','mark',svg('clock')));
  b.append(badge(results[op.status]||op.status,op.status==='succeeded'?'ok':op.status==='failed'?'bad':'warn'),node('small','',formatTime(op.created)),svg('right'));
  return b;
}
async function activity(id,more=false){
  const r=await call('history',{target:{environment:env},limit:20,...(more?{cursor:listCursor}:{})});
  if(id!==revision)return;
  $('list').append(...r.items.map(historyRow));
  if(!$('list').childElementCount)empty('暂无操作');
  listCursor=r.cursor;
  $('next').hidden=$('next').disabled=!r.cursor;
  $('count').textContent=$('list').querySelectorAll('.historyRow').length;
}
$('next').onclick=safe(()=>activity(revision,true));

// One resource owns a drawer. A generation invalidates late responses after a tab or target change.
function drawer(row){
  panel++;resource=row;target=targetOf(row);detail={};edit=null;job=null;
  $('summary').textContent=nameOf(row);$('kind').textContent=kinds[row.kind];
  $('resourceIcon').replaceChildren(mark(row));
  $('health').disabled=$('updates').disabled=!target.deployment;
  $('status').disabled=$('history').disabled=false;
  $('networkTab').hidden=$('networkTab').disabled=!!target.project;
  $('drawer').querySelector('.raw').open=false;
  $('change').disabled=false;
  $('network').hidden=true;$('progress').hidden=true;
  for(const key of ['details','record','result','routes'])$(key).replaceChildren();
  if(!$('drawer').open)$('drawer').showModal();
}
function switchTab(tab){
  for(const id of ['status','history','networkTab'])current($(id),id===tab);
  $('details').replaceChildren();$('record').replaceChildren();
  $('progress').hidden=$('progress').disabled=true;
  $('network').hidden=tab!=='networkTab';
  $('drawer').querySelector('.scroll').scrollTop=0;
  $('drawer').querySelector('.raw').open=false;
}
async function openResource(row,tab='status'){
  drawer(row);
  await select(tab==='network'?'networkTab':'status');
}
function valueBox(title,content){
  return node('section','info',node('h3','',title),content);
}
function result(data){$('result').textContent=JSON.stringify(data,null,2)}
function summary(d){
  const root=$('details');
  if(target.deployment){
    root.append(node('div','line',pill(d),badge(ingressLabel(d),d.ingress_status==='verified'?'ok':'')));
    root.append(valueBox('部署信息',pairs({'项目':d.project,'环境':d.environment,'当前版本':d.version,'部署修订':d.revision,
      '配置成员':Object.values(d.ingress_members||{}).flat(),'健康记录':({healthy:'健康',unhealthy:'异常'})[d.health]||d.health,
      '部署观测':formatTime(d.observed_at)+(d.stale?' · 记录已过期':''),'公网检查':d.ingress_observed_at&&formatTime(d.ingress_observed_at)})));
    const quick=node('div','line');
    for(const [label,name] of [['发布版本','publish'],['启停与扩容','change_runtime'],['回滚','rollback']])
      quick.append(button(label,()=>editor(name)));
    root.append(quick);
    if(routesFor(d).length)root.append(valueBox('网络入口',node('div','links',...routesFor(d).map(r=>urlFor(d,r)?link(urlFor(d,r),r.domain+r.path):node('span','',r.domain+r.path)))));
    for(const [k,key] of [['部署 ID','deployment'],['发布 ID','release_id']])if(d[key]){
      root.append(node('div','idLine',node('small','',k),node('code','grow',d[key]),copy(d[key])));
    }
  }else{
    const deps=catalog.filter(i=>i.kind==='deployment'&&(target.project?i.project===target.project:i.environment===target.environment));
    root.append(pairs({'项目':d.project,'环境':d.environment,'来源':d.source,'项目修订':d.revision,'端点':d.endpoints,'部署数量':deps.length,'能力':d.capabilities}));
    for(const dep of deps)root.append(button(nameOf(dep),()=>openResource(dep),'resource','box'));
  }
  if(d.pending?.length)root.append(valueBox('进行中的操作',node('div','',...d.pending.map(id=>button(id,()=>operation({operation_id:id}),'resource')))));
}
function progress(data){
  result(data);
  job=data.operation_id?{operation_id:data.operation_id}:data.plan_ref?{plan_ref:data.plan_ref}:null;
  $('progress').hidden=$('progress').disabled=!job;
  const box=$('record');
  box.replaceChildren(node('h3','',actions[data.action]||data.action||'操作进度'));
  box.append(pairs({'状态':results[data.status]||data.status,'操作号':data.operation_id,'预检计划':data.plan_ref,'受理时间':formatTime(data.created),'完成时间':data.finished&&formatTime(data.finished),'说明':errorText[data.code]||data.code}));
  for(const step of data.steps||[])box.append(node('div','step',node('span','dot'),steps[step.step]||step.step,node('small','',formatTime(step.at))));
  if(dirty)cache.delete(target.deployment);
}
async function operation(ref,op){
  if(!$('drawer').open){
    const row=catalog.find(i=>i.deployment&&i.deployment===op?.deployment)||catalog.find(i=>i.kind==='environment'&&i.environment===env);
    if(row)drawer(row);
    else drawer({kind:'environment',environment:env||op?.environment||'本站'});
  }
  const v=++panel;
  switchTab('history');
  const data=await call('get_operation',ref);
  if(v===panel){if(data.status==='succeeded'&&job)dirty=true;progress(data)}
}
async function select(action='status',more=false){
  const request=action==='networkTab'?'status':action;
  if(['healthcheck','check_updates'].includes(request)&&!target.deployment)return;
  const v=++panel;
  if(!more){
    switchTab(action);$('result').replaceChildren();$('network').hidden=true;
    $('details').append(node('p','hint','正在读取…'));
  }
  const args=['status','history'].includes(request)?{target,...(more?{cursor:historyCursor}:{})}:target;
  let data;
  try{data=await call(request,args)}
  finally{if(v===panel)$('details').replaceChildren()}
  if(v!==panel)return;
  result(data);
  if(request==='status'){
    detail=data;
    if(target.deployment)cache.set(target.deployment,data);
    if(action==='networkTab')showNetwork(data);
    else summary(data);
  }else if(request==='history'){
    $('record').querySelector('.more')?.remove();
    $('record').append(...data.items.map(historyRow));
    historyCursor=data.cursor;
    if(data.cursor)$('record').append(button('更多操作',()=>select('history',true),'text more'));
    if(!$('record').childElementCount)$('record').textContent='暂无操作';
  }else if(action==='check_updates'){
    $('details').append(valueBox(data.change?'有新版本':'已是当前版本',pairs({'当前版本':data.current,'候选版本':data.candidate,'来源':data.source})));
    if(data.change)$('details').append(button('预备发布',()=>editor('publish',{...target,revision:data.candidate})));
  }else{dirty=true;progress(data)}
}
for(const [id,a] of Object.entries({status:'status',history:'history',networkTab:'networkTab',health:'healthcheck',updates:'check_updates',networkRefresh:'networkTab'})){
  $(id).onclick=safe(async()=>{const btn=$(id);btn.disabled=true;try{await select(a)}finally{if(token&&$('drawer').open)btn.disabled=false}});
}
$('progress').onclick=safe(()=>operation(job));
document.querySelectorAll('.close').forEach(b=>b.onclick=()=>b.closest('dialog').close());
for(const dia of document.querySelectorAll('dialog')){
  dia.addEventListener('click',e=>{
    if(e.target!==dia)return;
    const r=dia.getBoundingClientRect();
    if(e.clientX<r.left||e.clientY<r.top||e.clientX>r.right||e.clientY>r.bottom)dia.close();
  });
}
$('expanded').onclose=()=>{const flow=$('expanded').querySelector('.flow');if(flow)wireObserver.unobserve(flow)};
$('drawer').onclose=()=>{
  panel++;notice('');edit=null;detail={};target={};
  if(token&&dirty){dirty=false;safe(refresh)()}
};
function editRoute(route=null,replace=false){
  edit=route?{route,replace}:null;
  $('ingressForm').reset();
  $('editTitle').textContent=route?(replace?'更换域名 · ':'增加别名 · ')+route.domain:'新增入口';
  $('routePath').value=route?.path||'/';$('routeEndpoint').value=route?.endpoint||'';
  $('cancelRoute').hidden=!route;
  if(route)$('routeDomain').focus();
}
function routeDraft(changes){
  if(!target.deployment)return;
  editRoute();
  editor('set_ingress',{...target,expected_revision:detail.ingress_revision||0,...changes});
}
function withdrawal(route){return {ingress_id:route.ingress_id,fallback:'deny'}}
function evidence(c){
  const labels={passed:'通过',pending:'待验证',not_checked:'未检查',true:'通过',false:'未通过'};
  const check=(title,value)=>value==null?'':title+' '+(labels[value]||value);
  return [c.edge,c.sample!==c.domain&&c.sample,check('DNS',c.dns),check('TLS',c.tls),check('业务',c.business),errorText[c.code]||c.code].filter(Boolean).join(' · ');
}
function showNetwork(d){
  $('network').hidden=false;$('routes').replaceChildren();
  $('ingressForm').hidden=!target.deployment;
  editRoute();
  if(target.deployment){
    $('networkIntro').textContent=[ingressLabel(d),'入口修订 '+(d.ingress_revision||0),d.ingress_observed_at&&formatTime(d.ingress_observed_at)].filter(Boolean).join(' · ');
    for(const r of d.ingress||[]){
      const url=urlFor(d,r),p=receipt(d,r);
      const row=node('div','route',url?link(url,r.domain+r.path):node('b','',r.domain+r.path));
      if(r.deny){row.append(node('p','','已保留拒绝规则'));$('routes').append(row);continue}
      const groups=r.backends.map(b=>b.group+' '+b.weight+'%').join(' / ');
      const strategy=({failover:'主备',single:'单节点',active_active:'多节点'})[r.strategy]||r.strategy;
      row.append(pairs({'服务端点':r.endpoint,'访问':r.access==='authenticated'?'需要认证':'公开','节点':strategy+' · '+r.edges.join(' / '),'分流':groups,'穿透线路':p?.tunnels,'路由成员':p?.members}));
      const checks=(d.public_checks||[]).filter(c=>c.domain===r.domain&&(!c.path||c.path===r.path));
      for(const c of checks)row.append(node('p','evidence',evidence(c)));
      row.append(node('div','line',button('增加别名',()=>editRoute(r)),button('更换域名',()=>editRoute(r,true)),button('撤下',()=>routeDraft({remove:[withdrawal(r)]}),'text danger')));
      $('routes').append(row);
    }
  }else{
    $('networkIntro').textContent=d.network?'当前环境获准使用的网络资源':'暂无可见的网络资源';
    for(const [k,t] of Object.entries({zones:'域名区域',edges:'公网节点',tunnels:'穿透线路',endpoints:'服务端点'})){
      const values=d.network?.[k]||[];
      if(values.length)$('routes').append(valueBox(t,node('div','line',...values.map(v=>node('span','tag',v)))));
    }
  }
}
$('ingressForm').onsubmit=safe(()=>{
  const item={domain:$('routeDomain').value.trim(),path:$('routePath').value.trim()};
  const endpoint=$('routeEndpoint').value.trim();
  if(endpoint)item.endpoint=endpoint;
  if(edit){
    item.access=edit.route.access;
    if(endpoint===edit.route.endpoint)item.backends=edit.route.backends;
  }
  routeDraft({add:[item],...(edit?.replace?{remove:[withdrawal(edit.route)]}:{})});
});
$('cancelRoute').onclick=()=>editRoute();


// The draft is local. Only the exact plan returned by preflight can be submitted.
options($('action'),Object.entries(actions));
function invalidate(){
  formVersion++;plan=null;$('ack').checked=false;$('approval').hidden=true;
  $('confirm').disabled=true;$('track').hidden=true;$('planView').replaceChildren();
}
function defaults(a){
  const p=target.project||resource.project||'',dep=target.deployment?target:{deployment:''};
  const destination=target.deployment?target:{project:p,environment:target.environment||env,name:''};
  return ({
    publish:{...destination,revision:''},deploy:{...destination,release_id:''},build:{project:p,revision:''},
    rollback:{...dep,release_id:''},change_runtime:{...dep,intent:'restart'},
    set_ingress:{...dep,expected_revision:detail.ingress_revision||0,add:[{domain:''}]},
    backup:{...dep,data:''},restore:{...dep,data:'',destination:'new',backup_id:''},
    set_policy:{...dep,expected_revision:detail.policy_revision||0,changes:{on_failure:'pause'}},
    save_project:{mode:'create',project:'',source:''},
    remove_project:{project:p,expected_revision:detail.revision||1}
  })[a]||dep;
}
function fields(a,draft=defaults(a)){
  invalidate();$('fields').replaceChildren();
  $('publishField').hidden=!['publish','deploy'].includes(a);
  $('publishDomain').value='';
  const prepared=a==='set_ingress'&&(draft.remove?.length||draft.add?.[0]?.domain);
  const advanced=!prepared&&['set_ingress','set_policy'].includes(a);
  $('advanced').open=advanced;
  const put=()=>$('args').value=JSON.stringify(draft,null,2);
  put();
  if(prepared){
    const names=(draft.remove||[]).map(item=>{
      const r=detail.ingress?.find(x=>x.ingress_id===item.ingress_id);
      return r?r.domain+r.path:item.ingress_id;
    });
    $('fields').append(pairs({'新增入口':draft.add?.map(r=>r.domain+r.path).join('、'),'撤下入口':names.join('、'),
      '撤下后':names.length?'保留拒绝规则':'','入口修订':draft.expected_revision}));
    return;
  }
  if(advanced)return;
  const names={project:'项目',name:'部署名称',environment:'目标环境',deployment:'目标部署',revision:'源版本',release_id:'发布 ID',intent:'运行操作',replicas:'副本数',data:'数据引用',backup_id:'备份 ID',source:'项目源',destination:'恢复目标',mode:'登记方式',expected_revision:'当前修订'};
  const choices={intent:[['restart','重启服务'],['scale','调整副本数'],['start','启动'],['stop','停止']],
    destination:[['new','恢复到新位置'],['replace','覆盖原数据']],mode:[['create','新建'],['update','更新']]};
  for(const key of Object.keys(draft)){
    if(key==='deployment'&&target.deployment)continue;
    let values=choices[key];
    if(['deployment','project','environment'].includes(key)&&a!=='save_project'){
      const candidates=catalog.filter(r=>r.kind===key&&(key!=='deployment'||inScope(r)));
      if(candidates.length)values=[['','请选择'],...candidates.map(r=>[r[key],nameOf(r)])];
    }
    const control=node(values?'select':'input');
    control.name=key;control.autocomplete='off';
    if(values)options(control,values,draft[key]);
    else{
      if(typeof draft[key]==='number'){control.type='number';control.min=key==='replicas'?'1':'0'}
      control.value=draft[key];control.placeholder='输入'+names[key];
    }
    control.oninput=()=>{
      invalidate();
      draft[key]=control.type==='number'?Number(control.value):control.value;
      if(key==='intent'||key==='mode'){
        if(draft.intent==='scale')draft.replicas=detail.replicas||1;else delete draft.replicas;
        if(draft.mode==='update')draft.expected_revision=detail.revision||1;else delete draft.expected_revision;
        fields(a,draft);
      }else put();
    };
    $('fields').append(node('label','',names[key]||key,control));
  }
  if(['undeploy','prune','remove_project'].includes(a))$('fields').append(node('p','danger','请仔细核对预检结果、影响范围与恢复方式。'));
}
function editor(a,draft){
  $('action').value=a;$('changeTitle').textContent=target.deployment?'计划变更':a==='save_project'?'登记项目':'新建部署';
  $('changeScope').textContent=resource.kind?nameOf(resource):env||location.host;
  $('preview').disabled=false;$('fields').hidden=false;
  fields(a,draft);$('editor').showModal();$('editor').querySelector('.scroll').scrollTop=0;
}
$('create').onclick=()=>{target={};resource={};detail={};editor(page==='project'?'save_project':'publish')};
$('change').onclick=()=>editor('publish');
$('action').onchange=()=>{$('fields').hidden=false;fields($('action').value)};
$('args').oninput=()=>{invalidate();$('fields').hidden=true};
$('publishDomain').oninput=invalidate;
$('editor').onclose=()=>{invalidate();notice('')};
$('ack').onchange=()=>{$('confirm').disabled=!plan||!$('ack').checked};
function showPlan(pre,a,input){
  const pending=pre.approval==='pending';
  const ready=pre.state==='ready'&&pre.plan_ref&&(pending||pre.approval==='approved');
  const verdict=pre.state==='no_change'?'无需变更':!ready?'预检未通过':pending?'等待站点批准':'预检通过';
  const tone=pre.state==='no_change'?'':!ready?'bad':pending?'warn':'ok';
  const body=node('div','plan',badge(verdict,tone));
  const scope=pre.target||input;
  const title=catalog.find(i=>i.deployment&&i.deployment===scope.deployment);
  const keep={persistent_data:'持久数据',backups:'备份',history:'历史记录'};
  const intent=pre.intent||input.intent;
  body.append(pairs({'操作':actions[a],'部署':title?.name||scope.deployment||input.name,'项目':scope.project,'环境':scope.environment,
    '版本':input.revision||input.release_id,'执行顺序':pre.sequence,'变更意图':({scale:'调整副本数',stop:'停止',start:'启动',restart:'重启'})[intent]||intent,'副本数':input.replicas,
    '服务入口':(pre.ingress||input.ingress||[]).map(r=>r.domain+(r.path||'/')+(r.deny?'（拒绝访问）':'')).join('、'),
    '保留内容':pre.retained?.map(v=>keep[v]||v),'前一版本':pre.previous,'待清理制品':pre.candidates?.join('、'),
    '原因':errorText[pre.code]||pre.code,'计划有效期':pre.expires_in_seconds&&pre.expires_in_seconds+' 秒'}));
  for(const effect of pre.affected||[]){
    const reason=effect.reason==='override'?'覆盖原有泛域名路由':effect.reason;
    body.append(node('p','danger',[effect.domain,reason,effect.deployment].filter(Boolean).join(' · ')));
  }
  if(pending)body.append(node('p','hint','请由站点负责人核准当前计划，批准后再确认执行。'));
  body.append(node('details','raw',node('summary','','查看完整预检结果'),raw(pre)));
  $('planView').replaceChildren(body);
  if(ready){
    plan={action:a,ref:pre.plan_ref,pending};
    $('approval').hidden=!pending;$('confirm').disabled=pending;
  }
  $('planView').scrollIntoView({block:'nearest'});
}
$('preview').onclick=safe(async()=>{
  invalidate();
  const id=formVersion,a=$('action').value;
  let input;
  try{input=JSON.parse($('args').value)}catch{throw Error('请检查高级参数中的 JSON 格式')}
  if(!input||Array.isArray(input)||typeof input!=='object')throw Error('预检输入应为 JSON 对象');
  if(target.deployment&&input.deployment&&input.deployment!==target.deployment)throw Error('目标部署已改变，请先打开对应的部署');
  const domain=$('publishDomain').value.trim();
  if(domain&&!$('publishField').hidden){
    if('ingress' in input)throw Error('请只在一处填写发布域名');
    input.ingress=[{domain}];
  }
  $('preview').disabled=true;
  try{
    const pre=await call('preflight',{action:a,input});
    if(id===formVersion)showPlan(pre,a,input);
  }finally{if(token)$('preview').disabled=false}
});
function operationView(data){
  dirty=true;
  $('editor').close();
  if(!$('drawer').open){
    const row=catalog.find(i=>i.deployment&&i.deployment===data.deployment)||catalog.find(i=>i.kind==='environment'&&i.environment===env);
    drawer(row||{kind:'environment',environment:env||'本站'});
    cache.clear();
  }
  panel++;switchTab('history');progress(data);
}
$('confirm').onclick=safe(async()=>{
  const p=plan;
  if(!p||(p.pending&&!$('ack').checked))return;
  plan=null;$('confirm').disabled=true;
  const id=formVersion;
  const locked=$('editor').querySelectorAll('input,textarea,select,button:not(.close)');
  for(const c of locked)c.disabled=true;
  try{
    const accepted=await call(p.action,{plan_ref:p.ref,confirm:true});
    if(id===formVersion)operationView(accepted);
  }catch(e){
    if(id!==formVersion||e===stale)return;
    if(e.message==='approval_required'){
      plan={...p,pending:true};$('approval').hidden=false;$('ack').checked=false;
      throw e;
    }
    $('track').hidden=false;
    $('track').onclick=safe(async()=>{const o=await call('get_operation',{plan_ref:p.ref});if(id===formVersion)operationView(o)});
    throw Error((errorText[e.message]||e.message)+'。请先查询原计划的受理情况。');
  }finally{
    for(const c of locked)c.disabled=false;
    $('preview').disabled=!token;$('confirm').disabled=true;
  }
});
signout();
