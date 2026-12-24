'use strict';
const $ = id => document.getElementById(id);
const paths = {
  database:'M3 6a9 3.5 0 1 0 18 0 9 3.5 0 1 0-18 0M3 6v12c0 4.6 18 4.6 18 0V6M3 12c0 4.6 18 4.6 18 0',
  chat:'M6 4h12q3 0 3 3v8q0 3-3 3h-8l-6 4v-4q-2 0-2-3V7q0-3 4-3zM7 11h.1M12 11h.1M17 11h.1',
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
  terminal:'M4 5l7 7-7 7m9 0h7', branch:'M6 3v13m-3 3a3 3 0 1 0 6 0 3 3 0 1 0-6 0M15 6a3 3 0 1 0 6 0 3 3 0 1 0-6 0M18 9q0 5-6 5t-6 2',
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
const actions={publish:'构建并发布',deploy:'安装已有版本',rollback:'回滚版本',build:'构建候选版本',set_ingress:'调整域名',change_runtime:'启停与副本',undeploy:'下线服务',backup:'备份',restore:'恢复备份',prune:'清理旧制品',set_policy:'设置维护策略',save_project:'登记项目',remove_project:'移除项目'};
const pages={deployment:'我的服务',network:'域名与访问',activity:'操作记录',project:'项目与版本',environment:'运行环境',search:'搜索结果'};
const kinds={project:'项目',environment:'运行环境',deployment:'服务'};
let choices={};
const results={queued:'排队中',running:'执行中',succeeded:'已完成',failed:'失败',blocked:'受阻',not_accepted:'尚未受理',cancelled:'已取消',unknown:'待核实',rolled_back:'已回滚'};
const steps={started:'开始执行',verified:'验证通过',switching:'切换版本',healthy:'健康检查通过',build:'构建制品',ingress:'更新入口',scale:'调整副本',restart:'重启服务',probe:'健康检查',...results};
const states={running:'运行中',stopped:'已停止',removed:'已下线',failed:'失败',starting:'启动中',unknown:'待核实'};
const errorText={denied:'凭据无效或没有访问权限',read_only:'当前站点只允许读取',stale_plan:'资源已变化，请重新预检',approval_required:'尚未收到站点批准，请保留这份计划。',invalid_input:'请检查变更参数',invalid_fields:'请核对参数名称和必填项',not_found:'没有找到该资源',not_running:'服务未运行',manager_busy:'站点繁忙，请稍后再试',stale_cursor:'资源已变动，请刷新后重试',dns_not_ready:'解析尚未就绪',tls_not_ready:'证书尚未就绪',business_not_ready:'业务响应尚未通过',wrong_route:'命中其他入口',auth_not_enforced:'访问控制未生效',network_unavailable:'网络不可用'};
Object.assign(errorText,{
  binding_required:'有依赖尚未绑定。请在运行环境中准备依赖并配置默认绑定。',
  binding_unavailable:'已绑定的依赖不可用，请检查依赖服务的版本和健康状态。',
  mode_denied:'当前环境未开放此服务需要的运行模式，请切换环境。',
  provider_not_configured:'请管理员为这个部署位置配置运行方式。',
  provider_offline:'运行环境的服务管理程序不可用，请管理员检查运行状态和配置。',
  provider_failed:'运行环境的服务管理程序执行失败，请管理员检查运行日志。',
  explicit_adoption_required:'这个位置需要先由管理员接管已有服务。',
  local_oic_unavailable:'目标主机的 OIC 不可用，请检查运行状态和配置。',
  unexpected_host:'OIC 的主机或通道与站点配置不符，请管理员核对部署位置。',
  service_not_registered:'应用尚未就绪或未完成注册，请检查 OIC 与 OIS 的连接。',
  official_service_unavailable:'服务未通过 OIS 验证，请检查运行状态和访问授权。',
  official_site_mismatch:'站点配置与批准的部署位置不符，请管理员核对来源和位置。',
  official_secret_missing:'服务凭据缺失或文件权限不符，请管理员检查凭据配置。',
  unexpected_instance:'OIC 上的实例与批准的配置不符，请管理员核对实例和服务权限。',
  unexpected_package:'OIC 上的应用包与批准的版本不符，请管理员核对来源和版本。',
  image_changed:'本机镜像与批准的版本不一致，请管理员重新核对。',
  data_source_mismatch:'数据目录和来源的授权不匹配，请管理员核对部署位置。',
  invalid_data_network:'数据库需要一条单独的 Docker 内部网桥。',
  invalid_data_path:'请检查数据目录和配置文件是否已准备好。',
  shared_data_network:'请管理员为数据服务分配独立内网。',
  health_failed:'服务未通过健康检查，请查看操作记录。',
  environment_conflict:'已有同名环境，请换个名称或到运行环境中编辑。',
  pool_full:'环境的部署容量已满，请更新已有服务、调整容量或选择其他环境。',
  invalid_capacity:'部署容量应为正整数，不得低于已用量或超过基础环境的上限。',
  admissions_paused:'此环境已暂停 GitHub 部署与更新，请换个环境或联系管理员。',
  project_conflict:'项目名已被其他来源使用，请在可选设置中指定不同的项目名。',
  invalid_github_url:'请粘贴公开仓库的 HTTPS 地址，例如 https://github.com/owner/repo，勿附带凭据、分支或路径。',
  bad_reference:'请检查项目名或环境名。仓库名不适用时，请在可选设置中指定项目名。',
  invalid_github_revision:'未能确认仓库的提交号，请稍后重新预览。',
  github_unavailable:'暂时无法读取 GitHub 仓库，请检查地址和仓库公开状态，稍后再试。',
  unsupported_github_project:'请确认仓库根目录有 index.html 或站点支持的 Dockerfile。',
  github_dockerfile_disabled:'此环境不允许构建这个 Dockerfile，请检查仓库授权或切换环境。',
  unsupported_dockerfile:'此 Dockerfile 使用了站点不支持的构建选项，请检查构建文件。',
  invalid_static_image:'站点未设置有效的静态站点镜像，请联系管理员。',
  github_port_required:'Dockerfile 未声明唯一端口，请在可选设置中填写服务监听端口。',
  invalid_port:'端口应为 1 至 65535 的整数。静态站点只支持端口 80。',
  github_source_too_large:'仓库超过站点导入限制，请精简文件后重试。',
  github_timeout:'下载仓库超时，请稍后重新预览。',
  invalid_github_archive:'仓库压缩包无法读取，请检查版本后重试。',
  invalid_github_path:'仓库中有不支持的文件名或保留路径，请检查源文件。',
  invalid_github_entry:'仓库包含不支持的文件类型，请移除符号链接等特殊文件。',
  endpoint_migration_required:'服务端口或端点发生变化，请联系管理员处理迁移。',
  busy:'已有相关操作在进行，请先查看操作记录。',
  slot_unavailable:'这里没有为当前项目分配这个服务名，请切换环境或让管理员分配。',
  deployment_exists:'这个服务已经上线，请从「我的服务」中选择它来更新。',
  environment_offline:'运行环境离线，请切换环境或联系站点管理员。',
  domain_conflict:'域名和路径已被使用。请在「域名与访问」中查找现有绑定。',
  unknown_revision:'站点没有登记这个版本，请刷新后重新选择。',
  source_denied:'无法使用这个项目来源，请联系管理员检查授权。',
  source_changed:'来源内容与登记时不同，请管理员重新确认版本。',
  scale_unsupported:'副本数超过已分配的容量，或此服务不支持调整副本。',
  zone_not_managed:'站点未管理这个域名，请先确认域名范围。',
  plan_expired:'计划已过期，请返回修改并重新预览。',
  stale_revision:'配置已更新，请刷新后再试。',
  dependency_in_use:'其他服务仍在使用它，请先检查服务依赖。',
  stop_writes_first:'需要先停止服务写入，再执行数据操作。',
  invalid_domain:'只填写完整域名，例如 music.example.com。',
  domain_denied:'当前项目未获准使用这个域名，请确认授权范围。',
  bad_release:'该构建不可用，可能已被清理，请重新选择。'
});
const stale=Symbol('superseded');
let loginRef='',page='deployment',env='',resources=[],catalog=[],routeChoices=[],currentRoute='',listCursor='',historyCursor='';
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
function serviceList(rows,target=page){
  if(target!=='deployment')return rows;
  return rows.flatMap(r=>{
    if(r.infrastructure)return [];
    const routes=Array.isArray(r.routes)?r.routes:[];
    if(routes.length){
      const group=r.project||nameOf(r), names=Array.isArray(r.services)?r.services:[];
      const services=[...new Set([...routes.map(i=>i.service),...names])];
      return [{...r,name:group,service_group:group},
        ...services.map(service=>{
          const assigned=routes.filter(i=>i.service===service);
          const domains=[...new Set(assigned.map(i=>i.domain))];
          return {...r,name:service,service,service_group:group,domains};
        })];
    }
    const names=Array.isArray(r.services)?r.services:[];
    if(!names.length)return [r];
    const group=r.project||nameOf(r);
    return [{...r,name:group,service_group:group},
      ...names.map(name=>({...r,name,service:name,service_group:group}))];
  });
}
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
async function call(action,input,credential){
  if(!loginRef&&!['browser_login','browser_resume'].includes(action))throw stale;
  const headers={'Content-Type':'application/json','X-Loom-Console':loginRef||'1'};
  if(credential)headers.Authorization='Bearer '+credential;
  const timeout=action==='preview_github'?120000:30000;
  const id=epoch,controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);
  let r,data;
  try{
    r=await fetch('/v1/call',{method:'POST',redirect:'error',credentials:'same-origin',signal:controller.signal,
      headers,body:JSON.stringify({action,input})});
    data=await r.json();
  }catch{throw Error('无法读取站点响应，请检查连接')}
  finally{clearTimeout(timer);if(id!==epoch)throw stale}
  if(r.status===401){expireLogin();throw stale}
  if(!r.ok)throw Error(data.error||'请求失败');
  return data;
}
async function discover(input={include_choices:true},retry=true){
  const all=[];let cursor,available;
  try{
    do{
      const res=await call('discover',{...input,limit:50,...(cursor?{cursor}:{})});
      if(!cursor)available=res.choices;
      all.push(...res.items);cursor=res.cursor;
    }while(cursor);
  }catch(e){if(e.message==='stale_cursor'&&retry)return discover(input,false);throw e}
  return {items:all,choices:available||{}};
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
  clearTimeout(expiryTimer);clearTimeout(poll);
  epoch++;revision++;panel++;formVersion++;loginRef='';env='';currentRoute='';page='deployment';
  choices={};resources=[];catalog=[];routeChoices=[];cache.clear();plan=job=edit=null;target={};resource={};detail={};
  historyCursor=listCursor='';dirty=false;
  wireObserver.disconnect();$('track').onclick=$('fields').oninput=null;
  $('confirm').textContent='确认执行';$('filter').value='';$('editTitle').textContent=$('kind').textContent='';
  $('changeTitle').textContent='';
  document.querySelectorAll('dialog[open]').forEach(d=>d.close());
  for(const e of ['list','result','record','details','routes','planView','fields','graph','flowSelect','flowHealth','envSelect','expanded','summary','networkIntro','changeScope','resourceIcon','envName','subtitle','count','depCount','taskBody','taskScope','tasks','attention','purpose'])$(e).replaceChildren();
  for(const e of ['args','publishDomain','routeDomain','routeEndpoint','credential'])$(e).value='';
  for(const e of ['preview','status','history','confirm','next','progress','health','updates','networkTab'])$(e).disabled=true;
  $('approval').hidden=$('ingressForm').hidden=true;$('ack').checked=false;
  $('search').reset();$('ingressForm').reset();$('app').hidden=true;$('welcome').hidden=false;
  $('app').classList.remove('fold','open');notice('');$('credential').focus({preventScroll:true});
}
const sessionChanges=typeof BroadcastChannel==='function'?new BroadcastChannel('loom-devops-login'):null;
let expiryTimer;
function expireLogin(){
  signout();
  notice('登录已失效，请重新连接管理台。',true);
}
function scheduleExpiry(expires){
  const left=expires-Date.now();
  if(left<=0)return expireLogin();
  // Delays over 2^31 ms overflow in browsers.
  expiryTimer=setTimeout(()=>scheduleExpiry(expires),Math.min(left,86400000));
}
sessionChanges?.addEventListener('message',({data})=>{
  if(!loginRef)return;
  if(data?.logout===loginRef)signout();
  else if(data?.login&&data.login!==loginRef)expireLogin();
});
$('logout').onclick=safe(async()=>{
  const ref=loginRef;
  if(!ref)return;
  $('logout').disabled=true;
  try{
    await call('browser_logout',{});
    signout();
    sessionChanges?.postMessage({logout:ref});
  }catch(e){
    if(e===stale)throw e;
    throw Error('未能确认退出，请检查网络后重新点击退出。');
  }finally{$('logout').disabled=false}
});
async function connect(resume=false){
  const form=$('login');
  if(form.classList.contains('busy'))return;
  const id=++epoch;
  form.classList.add('busy');
  $('credential').disabled=form.querySelector('button').disabled=true;
  try{
    const credential=$('credential').value.trim();
    $('credential').value='';
    if(!resume&&!credential)throw Error('请填写管理凭据');
    const auth=resume?await call('browser_resume',{}):
      await call('browser_login',{remember:$('remember').checked},credential);
    if(!auth.authenticated)return;
    loginRef=auth.ref;
    if(!resume)sessionChanges?.postMessage({login:loginRef});
    scheduleExpiry(auth.expires_at);
    const index=await discover();
    notice('');$('welcome').hidden=true;$('app').hidden=false;
    install(index);showPage('deployment');
  }catch(e){
    if(id===epoch)signout();
    throw e;
  }finally{
    form.classList.remove('busy');
    $('credential').disabled=form.querySelector('button').disabled=false;
    form.hidden=false;
    $('restoring').hidden=true;
    if(!loginRef)$('credential').focus({preventScroll:true});
  }
}
$('login').onsubmit=safe(()=>connect());
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
function install(index){
  choices=index.choices;catalog=index.items;cache.clear();
  const envs=[...new Set([...catalog,...pools()].map(i=>i.environment).filter(Boolean))];
  options($('envSelect'),envs.length?envs.map(k=>[k,k]):[['','全部资源']],env);
  env=$('envSelect').value;
  $('envSelect').disabled=envs.length<2;
}
function inScope(row){return !env||!row.environment||row.environment===env||row.kind==='environment'}
const scopedDeployments=()=>catalog.filter(i=>i.kind==='deployment'&&inScope(i));
const businessDeployments=()=>scopedDeployments().filter(i=>!i.infrastructure);
function current(el,active){
  if(active)el.setAttribute('aria-current','page');
  else el.removeAttribute('aria-current');
}
const projectRows=()=>catalog.filter(r=>r.kind==='project');
const pools=()=>choices.onboarding?.environments||[];
const poolFor=name=>pools().find(p=>p.environment===name);
const githubProject=name=>choices.onboarding?.projects?.find(p=>p.project===name);
const basePools=()=>pools().filter(p=>p.base);
const canConfigure=()=>choices.onboarding?.can_manage===true;
const buildKind=kind=>kind==='static'?'静态站点':kind==='dockerfile'?'Dockerfile':kind;
const repoName=url=>url.replace(/^https:\/\/github\.com\//i,'').replace(/\/$/,'').replace(/\.git$/i,'');
const capacityText=p=>'已用 '+p.used+' / '+p.capacity;
const poolStatus=p=>p.offline?'离线':p.paused?'已暂停':p.used>=p.capacity||p.remaining===0?'容量已满':'可部署';
const can=a=>!choices.actions||choices.actions.includes(a);
const usable=()=>businessDeployments().filter(d=>d.state!=='removed');
const placements=project=>(choices.slots||[]).filter(s=>s.environment===env&&(!project||s.project===project));
const sourceFor=project=>choices.sources?.find(s=>s.project===project&&s.registered);
const assignedProjects=()=>projectRows().filter(r=>!githubProject(r.project)||placements(r.project).length);
function picker(title,hint){
  nav(false);
  $('picker').classList.remove('discovery');
  $('taskTitle').textContent=title;
  $('taskScope').textContent=env||'当前站点';
  const body=$('taskBody');
  body.replaceChildren(node('p','',hint));
  if(!$('picker').open)$('picker').showModal();
  body.scrollTop=0;
  return body;
}
function pickService(intent,project){
  const bind=intent==='network';
  const body=picker(bind?'给哪个服务绑定域名？':'更新哪个服务？',bind?'选择已经部署的服务，原来的地址和版本都会保留。':'在原服务上发布新版，沿用已有的域名和部署位置。');
  const deps=usable().filter(d=>!project||d.project===project);
  for(const r of deps){
    const d=cache.get(r.deployment)||r;
    const btn=button(node('span','grow',node('b','',nameOf(r)),
      node('small','',[d.version,r.domains?.join('、')||'未绑定域名'].filter(Boolean).join('  ·  '))),async()=>{
      $('picker').close();
      await openResource(r,bind?'network':'status');
      if(!$('drawer').open||resource!==r||!detail.deployment)return;
      if(bind)beginRoute();
      else publishVersion();
    },'resource');
    btn.prepend(mark(r));btn.append(pill(r),svg('right'));body.append(btn);
  }
  if(!deps.length)body.append(node('p','guidance','当前环境还没有可选服务。请先上线项目，或切换运行环境。'),button('上线新服务',()=>{
    $('picker').close();if(choices.onboarding&&!project)githubEditor();else newService(project);
  },'primary'));
}
function help(){
  const body=picker('从项目到服务','先选要运行的软件，再选运行地点。上线后，日常操作都从服务进入。');
  const r=usable()[0],name=r?nameOf(r):'服务名';
  const source=r?.project||'项目名';
  body.append(button(node('span','grow',node('b','','发现服务'),node('small','','浏览 Loom 和配套基础服务，已授权的服务可以一键拉起。')),discoverServices,'resource','grid'));
  const items=[
    ['folder','项目与版本',choices.onboarding?'选择「从 GitHub 部署」，粘贴公开仓库地址，选环境、填域名，核对提交后上线。也可以单独登记站点已授权的来源。':'项目决定运行什么。站点管理员准备好代码来源后，在这里登记项目、选择可发布的版本。登记本身不会启动服务。','project'],
    ['server','运行环境',choices.onboarding?'查看环境的用途、部署容量和可用域名。管理员可在已有主机上划分环境，暂停 GitHub 部署时已上线的服务继续运行。':'环境决定运行在哪里。管理员为项目分配可用的服务名和运行资源。多个环境可在左上角切换。','environment'],
    ['box','我的服务',r?'例如项目 '+source+' 在 '+env+' 中上线后叫 '+name+'。更新、重启或回滚时直接选这个服务。':'同一个项目可以在不同环境中运行多份。每一份独立管理版本、访问地址和副本。','deployment'],
    ['world','域名与访问','给已有服务绑定网址。指定域名后，系统安排网关和穿透线路。等公网验证通过，再从列表点开地址。','network'],
    ['clock','操作记录','提交前可以预览影响。提交后在这里查进度、失败原因和恢复结果，断线后也能查。','activity']
  ];
  for(const [icon,title,desc,key] of items){
    const btn=button(node('span','grow',node('b','',title),node('small','',desc)),()=>{
      $('picker').close();return showPage(key);
    },'resource');
    btn.prepend(node('span','mark',svg(icon)));btn.append(svg('right'));body.append(btn);
  }
}
$('guide').onclick=$('how').onclick=help;
// An official entry describes the product. All launch choices come from the
// authenticated site's latest inventory, never from names typed by the browser.
const services=JSON.parse($('serviceCatalog').textContent);
function serviceState(key){
  const sources=(choices.sources||[]).filter(s=>s.official===key);
  const links=(choices.links||[]).filter(l=>l.environment===env&&l.official===key).map(l=>({...l}));
  const installed=usable().filter(d=>sources.some(s=>s.registered&&s.project===d.project));
  const available=sources.filter(s=>s.registered||!projectRows().some(p=>p.project===s.project));
  const allowed=(...names)=>names.every(a=>choices.actions?.includes(a));
  const candidates=available.filter(s=>s.can_launch&&s.current&&s.revisions.includes(s.current)&&
    allowed('get_operation','publish','build','deploy')&&(s.registered||allowed('save_project')));
  const launches=candidates.flatMap(s=>placements(s.project).map(slot=>({
    service:key,source:s.source,project:s.project,revision:s.current,environment:env,name:slot.name
  })));
  const resume=allowed('get_operation','change_runtime')&&choices.intents?.includes('start');
  const ready=installed.length?resume&&installed.some(d=>d.state==='stopped'):launches.length>0;
  const connected=installed.length>0||links.length>0;
  const launchNote=!installed.length&&launches.length?services[key].launch:null;
  return {key,sources,available,candidates,installed,links,launches,launchNote,resume,ready,connected,
    rank:ready?0:installed.length?1:links.length?2:sources.length?3:4};
}
function setupInfo(state){
  const {key,sources,available,candidates}=state;
  const info=services[key];
  let title='待接入',reason='此环境没有可用的官方来源。请让管理员配置来源并授权。';
  if(sources.length&&!available.length){
    title='项目冲突';reason='同名项目已绑定其他来源。请管理员为官方服务分配独立项目。';
  }else if(available.length&&!candidates.length){
    if(!available.some(s=>s.current)){
      title='缺少版本';reason='请让管理员为官方来源指定一个可用版本。';
    }else{
      title='需授权';reason='请管理员确认项目登记、构建、发布和审批权限。需要单独批准制品的项目请按常规流程上线。';
    }
  }else if(candidates.length){
    title='缺少位置';reason='当前环境没有可用的部署位置。请让管理员分配位置，或切换运行环境。';
  }
  const more=node('div','setup-note',node('p','',reason),node('p','',info.setup),
    node('small','','官方标识 ',node('code','',key),copy(key)));
  more.hidden=true;
  const toggle=button('接入说明',()=>{
    more.hidden=!more.hidden;
    toggle.setAttribute('aria-expanded',String(!more.hidden));
    toggle.textContent=more.hidden?'接入说明':'收起说明';
    if(!more.hidden)more.scrollIntoView({block:'nearest'});
  },'text');
  toggle.setAttribute('aria-expanded','false');
  return [node('div','service-option',badge(title),toggle),more];
}
function serviceCard(state){
  const {key,installed,launches,resume,links}=state,info=services[key];
  const color=['ra','ois','one','devops','oic','chat','memory','scene','magpie'].indexOf(key);
  const icon=node('span','mark color'+(color<0?info.group==='loom'?0:1:color%5),svg(info.icon));
  const heading=node('div','line',icon,node('div','grow',node('h3','',info.title),
    node('small','',info.group==='loom'?'Loom 服务':'配套基础服务')));
  const root=node('article','service-card',heading,node('p','',state.launchNote||info.description));
  root.dataset.service=key;
  if(installed.length){
    for(const d of installed){
      const view=button('查看服务',()=>{$('picker').close();return openResource(d)},'text');
      const row=node('div','service-option',node('div','grow',pill(d),node('small','',nameOf(d))),view);
      if(d.state==='stopped'&&resume)row.append(button('启动',()=>reviewService(key,d),'primary'));
      root.append(row);
    }
  }else if(launches.length){
    let select;
    const launch=button('一键拉起',()=>reviewService(key,launches[select?.selectedIndex||0]),'primary');
    if(launches.length>1){
      select=node('select','options');
      select.setAttribute('aria-label',info.title+' 部署位置');
      options(select,launches.map((d,i)=>[String(i),[d.name,d.source,d.revision].join(' · ')]),'0');
    }
    const first=launches[0];
    root.append(node('div','service-option',node('div','grow',badge(links.length?'可新建独立实例':'可拉起','ok'),
      select||node('small','',[first.name,first.revision].join(' · '))),launch));
  }else if(!links.length)root.append(...setupInfo(state));
  for(const link of links){
    const status=node('span','link-state',link.status?pill({state:link.status}):badge('查询中'));
    const scope=node('small','','只读');
    scope.title='由站点独立维护，目录只查询进程状态';
    root.append(node('div','service-option',node('div','grow',status,node('small','',link.name)),scope));
    link.indicator=status;
  }
  return root;
}
function discoverServices(){
  const body=picker('发现服务','');
  $('picker').classList.add('discovery');
  const search=node('input');
  search.type='search';search.placeholder='搜索服务名称或用途';search.autocomplete='off';
  search.setAttribute('aria-label','搜索官方服务');
  const searchBox=node('div','service-search',svg('search'),search);
  const filters=node('div','service-filters');
  const grid=node('div','service-grid');
  const summary=node('span','visually-hidden');
  summary.setAttribute('role','status');
  const tools=node('div','service-finder',filters,searchBox,summary);
  body.replaceChildren(tools,grid);
  let filter='all';
  const entries=Object.keys(services).map(serviceState).sort((a,b)=>a.rank-b.rank);
  const groups=[['all','全部'],['loom','Loom 服务'],['infra','基础服务'],['connected','已接入'],['ready','可拉起']];
  const member=(s,key)=>key==='all'||services[s.key].group===key||key==='ready'&&s.ready||key==='connected'&&s.connected;
  function render(){
    const query=search.value.trim().toLowerCase();
    const matches=entries.filter(s=>{
      const info=services[s.key];
      return member(s,filter)&&[s.key,info.title,info.description,s.launchNote,...s.sources.map(x=>x.project),
        ...s.installed.map(nameOf),...s.links.map(l=>l.name)].join(' ').toLowerCase().includes(query);
    });
    for(const btn of filters.children)btn.setAttribute('aria-pressed',String(filter===btn.dataset.filter));
    grid.replaceChildren(...matches.map(serviceCard));
    summary.textContent='共 '+matches.length+' 项';
    if(!matches.length)grid.append(node('div','empty',svg('search'),
      query?'没有找到相关服务':filter==='ready'?'当前环境没有待启动且已获授权的服务':'暂无服务',
      button('查看全部',()=>{search.value='';filter='all';render()},'text')));
    body.scrollTop=0;
  }
  for(const [key,label] of groups){
    const count=entries.filter(s=>member(s,key)).length;
    const btn=button(node('span','',label,node('span','filter-count',String(count))),()=>{filter=key;render()},'');
    btn.dataset.filter=key;filters.append(btn);
  }
  search.oninput=render;
  const environments=$('envSelect');
  if(environments.options.length>1){
    const pick=node('select','options');
    pick.setAttribute('aria-label','选择运行环境');
    options(pick,[...environments.options].map(o=>[o.value,o.textContent]),env);
    pick.onchange=()=>{env=environments.value=pick.value;showPage('deployment');discoverServices()};
    $('taskScope').replaceChildren('运行环境',pick);
  }
  render();
  // Query only the explicit links for this opening. A late response cannot
  // update a different environment or reset a selection in a launch card.
  const links=entries.flatMap(s=>s.links);
  if(links.length){
    call('official_status',{environment:env}).then(r=>r.states).catch(()=>({})).then(observed=>{
      if(!grid.isConnected)return;
      for(const link of links){
        link.status=observed?.[link.id]||'unknown';
        link.indicator?.replaceChildren(pill({state:link.status}));
      }
    });
  }
}
async function reviewService(key,choice){
  const resume=!!choice.deployment;
  const input=resume?{deployment:choice.deployment,intent:'start'}:choice;
  const action=resume?'change_runtime':'publish_official';
  $('picker').close();invalidate();notice('');
  $('editor').dataset.discovery='true';
  $('revise').textContent='返回服务目录';
  $('revise').hidden=false;
  target={};resource={};detail={};
  $('action').value=action;
  $('changeTitle').textContent=(resume?'启动 ':'拉起 ')+services[key].title;
  $('changeScope').textContent=env+'  /  '+choice.name;
  $('purpose').textContent=resume?'恢复已停止的服务，沿用原来的版本和配置。':'使用站点批准的版本和运行配置，不新增公网域名。';
  $('fields').replaceChildren();$('fields').oninput=null;$('args').value='';
  $('preview').hidden=$('params').hidden=true;
  $('planView').replaceChildren(node('p','hint','正在核对运行环境和发布权限…'));
  $('editor').showModal();
  const id=formVersion;
  try{
    const pre=await (resume?call('preflight',{action,input}):call('preview_official',input));
    if(id!==formVersion||!$('editor').open)return;
    showPlan(pre,action,input);
    if(!plan)return;
    if(!resume){
      const {launchNote,links}=serviceState(key);
      if(launchNote){
        $('purpose').textContent=(pre.registration?'首次拉起将同时登记项目。':'')+launchNote+
          '启动后通过 OIS 验证服务，不新增公网端口或域名。';
      }else if(pre.registration)$('purpose').textContent='首次拉起将同时登记项目并发布，不新增公网域名。';
      if(links.length)$('purpose').textContent+=' 只读关联的服务保持不变。';
    }
    plan.environment=env;
    $('confirm').textContent=resume?'确认启动':'确认拉起';
  }catch(e){
    if(id!==formVersion||e===stale)return;
    $('planView').replaceChildren(node('p','guidance',errorText[e.message]||e.message));
  }
}

function tasks(){
  const root=$('tasks');
  root.hidden=page!=='deployment';
  root.replaceChildren();
  if(root.hidden)return;
  const first=assignedProjects().length===0;
  function tile(icon,title,desc,fn){
    const btn=button(node('span','grow',node('b','',title),node('small','',desc)),fn,'task');
    btn.prepend(svg(icon,'art'));btn.append(svg('right'));root.append(btn);
  }
  if(choices.onboarding&&first&&!choices.sources?.some(s=>!s.registered))
    tile('cluster','管理项目','查看仓库与已登记的版本',()=>showPage('project'));
  else tile('cluster',first?'登记项目':'上线新服务',first?'从站点提供的来源开始':choices.onboarding?'从已授权项目中选择版本':'选一个项目，单独运行一份',()=>newService());
  tile('compass','发现服务','一键拉起官方服务',discoverServices);
  tile('machines','更新已有服务','发布新版本，沿用原有地址',()=>pickService('publish'));
  tile('globe','绑定域名','让已有服务通过网址访问',()=>pickService('network'));
}
function heading(){
  $('envName').textContent=env||'全部资源';
  $('crumbTitle').textContent=$('title').textContent=pages[page];
  const deps=serviceList(usable(),'deployment'),issues=deps.filter(warn);
  $('depCount').textContent=deps.length;
  const captions={
    deployment:[env,deps.filter(i=>i.state==='running').length+' 个服务运行中',new Set(deps.flatMap(i=>i.domains||[])).size+' 个域名'].filter(Boolean).join('   ·   '),
    network:'在这里绑定或更换网址，无需重新发布服务。',
    project:choices.onboarding?'从公开仓库直接上线，或登记站点已授权的来源。':'管理要运行的软件。登记后选择版本和环境，才能上线。',
    environment:choices.onboarding?'查看各环境的用途、GitHub 部署容量和可用域名。':'查看每个环境能运行哪些项目，还有哪些服务名可以使用。',
    activity:'查看当前环境的变更进度、执行结果和故障恢复情况。',
    search:'按服务名称、域名或项目查找，服务结果只显示当前环境。'
  };
  $('subtitle').textContent=captions[page];
  $('listTitle').textContent=({deployment:'服务列表',network:'域名与服务',activity:'最近操作',search:'搜索结果',environment:'可用环境',project:'已登记项目'})[page];
  for(const b of $('menu').querySelectorAll('[data-page]'))current(b,b.dataset.page===page);
  const github=choices.onboarding&&['deployment','project'].includes(page);
  const create=github?'从 GitHub 部署':page==='environment'&&canConfigure()&&basePools().length?'新建环境':
    page==='project'?'登记项目':page==='network'?'绑定域名':'';
  $('create').hidden=!create;
  $('create').replaceChildren(svg(github?'branch':'plus'),node('span','',create));
  $('register').hidden=page!=='project'||!github;
  $('filterLabel').hidden=page!=='deployment';
  $('back').hidden=page!=='search';
  $('next').hidden=true;$('next').disabled=true;
  $('topology').hidden=true;
  tasks();
  const alert=$('attention');
  alert.hidden=page!=='deployment'||!issues.length;
  alert.replaceChildren();
  if(!alert.hidden)alert.append(svg('pulse'),node('b','grow',issues.length+' 个服务需要检查'),button('查看问题',()=>{
    $('filter').value='attention';$('filter').onchange();
  },'text'));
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
    return discover({query}).then(r=>{if(v===revision){resources=r.items.filter(inScope);renderList()}});
  }
  resources=['deployment','network'].includes(page)?scopedDeployments():catalog.filter(i=>i.kind===page&&inScope(i));
  renderList();
}
$('menu').querySelectorAll('[data-page]').forEach(b=>b.onclick=safe(()=>showPage(b.dataset.page)));
$('back').onclick=safe(()=>showPage('deployment'));
$('envSelect').onchange=safe(()=>{env=$('envSelect').value;return showPage('deployment')});
$('filter').onchange=()=>{revision++;renderList()};
$('search').onsubmit=safe(()=>{const q=$('search').elements[0].value.trim();return showPage(q?'search':'deployment',q)});
$('search').elements[0].oninput=e=>{if(!e.target.value&&page==='search')showPage('deployment')};
document.addEventListener('keydown',e=>{
  if(!loginRef||document.querySelector('dialog[open]')||e.isComposing)return;
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();nav(false);$('search').elements[0].focus();$('search').elements[0].select();
  }
  if(e.key==='Escape'){nav(false);if(page==='search')showPage('deployment')}
});
async function refresh(){
  const v=revision;
  $('reload').disabled=true;
  try{
    const all=await discover();
    if(v===revision){install(all);await showPage(page,$('search').elements[0].value.trim(),true);if(loginRef)notice('已刷新')}
  }finally{$('reload').disabled=false}
}
$('reload').onclick=safe(refresh);
function empty(text){$('list').replaceChildren(node('div','empty',svg('box'),text))}
function warn(r){return r.health&&r.health!=='healthy'||['pending','unknown'].includes(r.ingress_status)||r.state==='failed'}
function pill(r){
  if(r.state==='running'&&r.health==='unhealthy')return badge('健康异常','bad');
  const label=states[r.state]||r.state||'未观测';
  return badge(label,r.state==='running'?'ok':r.state==='failed'?'bad':'');
}
function ingressLabel(r){
  return ({verified:'公网验证通过',local_only:'仅本地',pending:'等待公网验证',unknown:'待核实',disabled:'已停用'})[r.ingress_status]||'暂无公网验证';
}
function routesFor(d){return (d.ingress||[]).filter(r=>!r.deny)}
function receipt(d,r){return d.routes?.find(p=>p.ingress_id===r.ingress_id)}
function urlFor(d,r,p=receipt(d,r)){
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
  const unit=r.service&&d.unit_versions?.[r.service];
  const sub=unit?[unit.repository?repoName(unit.repository):'未登记仓库',
    unit.kind==='bundle'?'Bundle':'',
    unit.host&&unit.channel?unit.host+'/'+unit.channel:''].filter(Boolean).join(' · '):(r.project||r.deployment);
  const open=button(node('span','grow',node('b','clip',nameOf(r)),node('small','clip',r.project||r.deployment)),()=>openResource(r,page==='network'?'network':'status'),'service-name');
  open.querySelector('small').textContent=sub;
  open.prepend(icon);
  const ingress=routesFor(d)[0],url=ingress&&urlFor(d,ingress);
  const domain=ingress?.domain||r.domains?.[0];
  const address=node('div','address',url?link(url,domain):domain||'—');
  const extra=(r.domains?.length||0)-1;
  if(extra>0)address.append(node('small','', '+'+extra));
  const members=[...new Set(Object.values(d.ingress_members||{}).flat())];
  const replicas=node('span','replicas',svg('stack'),d.replicas??(members.length?String(members.length):'—'));
  replicas.title=members.length?'配置成员 · '+members.join('、'):'配置副本';
  const verdict=node('span','verdict',d.ingress_status==='verified'?svg('check'):null,
    d.ingress_status==='verified'?'已验证':domain?ingressLabel(d):'未开放');
  if(d.ingress_status==='verified')verdict.classList.add('verified');
  let text='—',title='';
  if(unit){
    text=unit.commit?.slice(0,8)||(unit.version&&unit.version!==unit.digest?unit.version:'')||
      (unit.provenance_status==='partial'?'无源码提交':'未溯源');
    title=[unit.repository,unit.commit,unit.version,unit.digest,
      unit.host&&unit.channel?'OIC '+unit.host+'/'+unit.channel:'',unit.note].filter(Boolean).join('\n');
  }else if(d.version){
    text=d.version.length>16?d.version.slice(0,8):d.version;
    title=(d.unit_versions?'部署版本（配置快照，不是子服务版本）\n':'')+d.version;
  }
  const version=node('span','version',text);
  if(title)version.title=title;
  const arrow=node('span','go',page==='network'?'设置':'管理',svg('right'));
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
function catalogRow(r){
  const github=r.kind==='project'&&githubProject(r.project);
  const pool=r.kind==='environment'&&poolFor(r.environment);
  let labels,action;
  if(r.kind==='project'){
    const src=sourceFor(r.project);
    labels=[github?repoName(github.repository):src?.current&&'站点版本 '+src.current,
      github&&buildKind(github.kind),usable().filter(x=>x.project===r.project).length+' 个服务'];
    action=github?'查看项目':'查看版本';
  }else if(r.kind==='environment'){
    const services=catalog.filter(d=>d.kind==='deployment'&&d.environment===r.environment&&d.state!=='removed'&&!d.infrastructure)
      .reduce((n,d)=>n+(d.services?.length?d.services.length+1:1),0);
    labels=[r.environment===env&&'当前环境',pool?.purpose,
      pool?(pool.base?'基础环境':'来自 '+pool.host):services+' 个服务'];
    action='查看资源';
  }else labels=[r.environment,r.domains?.join(' · ')];
  const entry=button(node('span','grow',node('b','',nameOf(r)),node('small','',labels.filter(Boolean).join(' · '))),()=>openResource(r),'resource');
  entry.prepend(mark(r));
  if(github&&github.commit)entry.append(node('code','version',github.commit.slice(0,8)));
  if(pool){
    const meter=node('meter');
    meter.max=pool.capacity;meter.value=pool.used;meter.setAttribute('aria-label','GitHub 部署容量');
    const capacity=node('span','capacity',capacityText(pool),meter);
    if(pool.base&&pool.remaining!=null)capacity.append(node('small','','主机可用 '+pool.remaining+' / '+pool.capacity));
    entry.append(capacity,badge(poolStatus(pool),poolStatus(pool)==='可部署'?'ok':'warn'));
  }else entry.append(node('small','',page==='search'?kinds[r.kind]:action));
  entry.append(svg('right'));
  return entry;
}
function renderList(){
  const v=revision,f=$('filterLabel').hidden?'':$('filter').value;
  let rows=serviceList(resources.filter(r=>!f||(f==='attention'?warn(r):r.state===f)));
  $('count').textContent=rows.length;
  $('list').replaceChildren();
  if(page==='network')renderGraph();
  if(!rows.length){
    if(f){empty('没有符合这个状态的服务');$('list').firstChild.append(button('显示全部',()=>{$('filter').value='';renderList()},'text'));return}
    if(choices.onboarding&&['deployment','project'].includes(page)){
      const welcome=node('div','empty',svg('repository','art'),node('h3','',page==='deployment'?'这个环境还没有服务':'还没有接入项目'),
        node('p','','选择「从 GitHub 部署」，粘贴仓库地址，选好环境和域名即可预览。'));
      $('list').append(welcome);
    }else empty(({deployment:'这个环境还没有服务，先从一个项目开始。',network:'服务上线后，就可以在这里绑定域名。',project:'站点上还没有登记项目。',environment:'没有可见的运行环境，请联系站点管理员。'})[page]||'没有匹配的资源');
    if(page!=='search')$('list').firstChild.append(button('查看使用指南',help,'text'));
    return;
  }
  if(['deployment','network'].includes(page)){
    const network=page==='network';
    const titles=network?['服务 / 项目','域名与路径','公网节点','穿透线路','公网入口','']:['服务 / 项目','状态','版本','访问域名','公网访问','副本',''];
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
          if(page==='network')renderGraph();
        }catch(e){if(e!==stale&&v===revision)line.title='详情暂不可用，请刷新重试'}
      }
    }
    Promise.all([hydrate(),hydrate()]).then(()=>{
      if(v===revision&&page==='network'&&routeChoices.length&&!currentRoute)renderGraph(true);
      if(v===revision&&page==='network'&&!routeChoices.length&&!$('topology').hidden){
        $('graph').replaceChildren(node('div','empty','入口配置暂不可用，请刷新重试'));
      }
    });
  }else $('list').append(...rows.map(catalogRow));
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
  $('flowHealth').replaceChildren(badge(verified?'此域名已验证':ingressLabel(d),verified?'ok':'warn'));
  const nodes=[['globe','访问域名',host],['machines','公网节点',r.edges.join(' / ')]];
  if(p?.tunnels?.length)nodes.push(['tunnel','穿透线路',p.tunnels.join(' / ')]);
  nodes.push(['cluster','目标服务',nameOf(row)]);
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
  outputs.append(node('small','', '转发目标'));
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
  const infrastructure=!!row.infrastructure;
  $('summary').textContent=nameOf(row);$('kind').textContent=kinds[row.kind];
  $('resourceIcon').replaceChildren(mark(row));
  $('health').hidden=$('health').disabled=infrastructure||!target.deployment||!can('healthcheck');
  $('updates').hidden=$('updates').disabled=infrastructure||!target.deployment||!can('check_updates');
  $('updates').textContent=githubProject(row.project)?'检查站点版本':'检查更新';
  $('history').hidden=!can('history');
  $('change').querySelector('span').textContent=githubProject(row.project)?(target.deployment?'从 GitHub 更新':'从 GitHub 部署'):
    target.deployment?'发布新版':target.project?'上线新服务':'切换到此环境';
  $('status').disabled=$('history').disabled=false;
  $('networkTab').hidden=$('networkTab').disabled=!!target.project;
  $('drawer').querySelector('.raw').open=false;
  $('change').disabled=true;$('change').hidden=infrastructure;
  $('network').hidden=true;$('progress').hidden=true;
  for(const key of ['details','record','result','routes'])$(key).replaceChildren();
  if(!$('drawer').open)$('drawer').showModal();
}
function switchTab(tab){
  for(const id of ['status','history','networkTab'])current($(id),id===tab);
  $('details').replaceChildren();$('record').replaceChildren();
  $('progress').hidden=$('progress').disabled=true;
  $('network').hidden=tab!=='networkTab';
  $('drawer').querySelector('footer').hidden=tab!=='status'&&tab!=='healthcheck'&&tab!=='check_updates';
  $('change').hidden=tab!=='status'||!!resource.infrastructure;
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
function extraActions(root,rows){
  const select=node('select','options');
  select.setAttribute('aria-label','更多操作');
  options(select,[['','更多操作…'],...rows.map(a=>[a,actions[a]])],'');
  select.onchange=()=>{const a=select.value;select.value='';if(a)editor(a)};
  root.append(select);
}
function summary(d){
  const root=$('details');
  const github=githubProject(d.project);
  if(target.deployment){
    if(resource.infrastructure){
      root.append(node('p','lead','站点入口是共享网关的路由归属，不是业务服务。每条路由的 service 字段指向实际服务。'));
      const links=node('div','links');
      for(const r of routesFor(d)){
        const url=urlFor(d,r);
        links.append(node('div','line',url?link(url,r.domain+r.path):node('span','',r.domain+r.path),
          badge(r.service||r.endpoint||'未分配服务','')));
      }
      if(links.childElementCount)root.append(valueBox('路由与服务归属',links));
      const refs=node('details','extra',node('summary','','技术标识'));
      refs.append(node('div','idLine',node('small','','入口归属 ID'),node('code','grow',d.deployment),copy(d.deployment)));
      root.append(refs);
      return;
    }
    const buttons=node('div','line service-tools');
    if(d.state!=='removed'){
      buttons.append(button('启停与副本',()=>editor('change_runtime')),
        button('回滚版本',()=>editor('rollback')),button('管理域名',()=>select('networkTab')));
      const more=['deploy','backup','restore','prune','set_policy','undeploy'];
      if(github&&sourceFor(d.project))more.unshift('publish');
      extraActions(buttons,more);
    }
    const dates=formatTime(d.observed_at)+(d.stale?' · 非实时记录':'');
    root.append(node('div','line',pill(d),badge(routesFor(d).length?ingressLabel(d):'未绑定域名',d.ingress_status==='verified'?'ok':'')),
      node('p','lead','项目 '+d.project+' 在 '+d.environment+' 环境中的服务，部署版本为 '+(d.version||'未知')+'。'+
        (d.unit_versions?'各服务自己的提交、包版本与制品摘要见下方；部署版本不是子服务版本。':'')),buttons);
    if(d.unit_versions){
      const selectedUnit=resource.service&&d.unit_versions[resource.service];
      const entries=selectedUnit?[[resource.service,selectedUnit]]:Object.entries(d.unit_versions);
      const rows={},repos={};
      for(const [name,item] of entries){
        const digest=(item.digest||'').replace(/^sha256:/,'');
        const parts=[item.commit?item.commit.slice(0,8):item.provenance_status==='partial'?'无源码提交':'未溯源'];
        if(item.version&&item.version!==item.digest)parts.push(item.version);
        if(item.kind==='bundle')parts.push('Bundle'+(item.members?.length?' · '+item.members.join('、'):''));
        if(item.host&&item.channel)parts.push(item.host+'/'+item.channel);
        if(digest)parts.push(digest.slice(0,8));
        rows[name]=parts.join(' · ');
        if(item.repository)repos[name]=link(item.repository+(item.commit?'/commit/'+item.commit:''),
          repoName(item.repository)+(item.commit?'@'+item.commit.slice(0,8):''));
      }
      root.append(valueBox(selectedUnit?'本服务版本与溯源':'服务版本与溯源',pairs(rows)));
      if(Object.keys(repos).length)root.append(valueBox('GitHub 仓库',pairs(repos)));
    }
    if(d.maintenance_error)root.append(node('p','danger','自动维护遇到问题，请检查操作记录。'));
    if(routesFor(d).length){
      const links=node('div','links');
      for(const r of routesFor(d)){
        const url=urlFor(d,r);
        links.append(url?link(url,new URL(url).host+new URL(url).pathname):node('span','',r.domain+r.path+' · 尚未通过公网验证'));
      }
      root.append(valueBox('访问地址',links));
    }
    const members=[...new Set(Object.values(d.ingress_members||{}).flat())];
    const names=(d.consumers||[]).map(key=>catalog.find(i=>i.deployment===key)?.name||key);
    root.append(valueBox('运行情况',pairs({'副本设置':d.replicas,'转发目标':members.join('、'),
      '上次检查':({healthy:'健康',unhealthy:'异常',unknown:'未知'})[d.health]||d.health,
      '记录时间':dates,'公网检查':d.ingress_observed_at&&formatTime(d.ingress_observed_at),
      '被哪些服务使用':names.join('、')})));
    const refs=node('details','extra',node('summary','','技术标识'));
    for(const [k,key] of [['部署 ID','deployment'],['发布 ID','release_id']])if(d[key]){
      refs.append(node('div','idLine',node('small','',k),node('code','grow',d[key]),copy(d[key])));
    }
    root.append(refs);
  }else{
    const deps=catalog.filter(i=>i.kind==='deployment'&&i.state!=='removed'&&(target.project?i.project===target.project&&inScope(i):i.environment===target.environment));
    if(target.project){
      const src=sourceFor(d.project),tools=node('div','line');
      if(github){
        root.append(node('p','lead','重新部署时会读取默认分支的最新提交。选择已有服务可沿用当前环境与域名。'),
          pairs({'GitHub 仓库':github.repository,'已登记提交':github.commit,'构建方式':buildKind(github.kind),'服务端口':github.port}));
        if(src?.revisions?.length>1)root.append(node('details','extra',node('summary','','已登记版本 · '+src.revisions.length),
          ...src.revisions.map(v=>node('div','idLine',node('code','grow',v),copy(v)))));
      }else root.append(node('p','lead','一个项目可以上线多次。要更新已上线的服务，请直接选择下方服务。'),
        pairs({'项目来源':d.source,'站点当前版本':src?.current,'可发布版本':src?.revisions.join('、'),'服务端点':d.endpoints?.join('、')}));
      if(!github||src)tools.append(button('只构建版本',()=>editor('build')));
      extraActions(tools,github?['deploy','remove_project']:['deploy','save_project','remove_project']);
      root.append(tools);
    }else{
      const pool=poolFor(target.environment);
      const spots=choices.slots?.filter(s=>s.environment===target.environment);
      if(pool){
        const bar=node('div','bar',node('h3','','GitHub 部署'));
        if(canConfigure()){
          const edit=button('编辑环境',()=>environmentEditor(pool));
          edit.id='editEnvironment';bar.append(edit);
        }
        root.append(bar,pairs({'用途':pool.purpose,'基础环境':pool.base?pool.environment:pool.host,
          '部署状态':poolStatus(pool),'部署容量':capacityText(pool),'主机共享余量':pool.remaining,'可用域名':pool.domains,'构建方式':pool.dockerfile?'静态站点、授权 Dockerfile':'静态站点'}));
        if(pool.paused)need('GitHub 部署与更新已暂停。已上线的服务会继续运行。',root);
      }else root.append(node('p','lead','环境决定服务在哪里运行，以及可以使用哪些资源和域名。'));
      const capabilities=Array.isArray(d.capabilities)?d.capabilities:Object.keys(d.capabilities||{});
      if(!pool||spots?.length||capabilities.length)root.append(pairs({'环境状态':d.offline?'离线':'已配置','可用能力':capabilities.join('、'),
        '可用服务名':spots?.map(s=>s.name+'（'+s.project+'）').join('、')||(pool?'':'暂无可选位置')}));
      if(!pool&&!spots?.length)root.append(node('p','lead','创建额外的服务前，请站点管理员为项目分配可用的服务名。'));
    }
    root.append(node('h3','group-label',(target.environment||env)+' 中的服务'));
    for(const dep of deps)root.append(button(nameOf(dep),()=>openResource(dep),'resource','box'));
    if(!deps.length)root.append(node('p','guidance','还没有在此环境中上线的服务。'));
  }
  if(d.pending?.length)root.append(valueBox('进行中的操作',node('div','',...d.pending.map(id=>button(id,()=>operation({operation_id:id}),'resource')))));
}
let poll;
function accessLinks(box,data,routes){
  box.replaceChildren();
  const links=node('div','links');
  for(const route of routes){
    const url=urlFor(data,route,route);
    if(url)links.append(link(url,url));
  }
  if(links.childElementCount)box.append(valueBox('已验证的访问地址',links));
  box.hidden=!links.childElementCount;
}
function watchAccess(receipt,box,hint){
  // The operation is an immutable receipt. Only refresh this exact release
  // and route revision, and stop when the operator leaves the record.
  const id=panel,deadline=Date.now()+90000;
  const visible=()=>id===panel&&$('drawer').open&&hint.isConnected;
  async function observe(){
    if(!visible())return;
    const live=await call('status',{target:{deployment:receipt.deployment}});
    if(!visible())return;
    if(live.state!=='running'||live.release_id!==receipt.actual||
       live.ingress_revision!==receipt.ingress_revision){
      hint.textContent='服务状态或配置已有变化，请查看最新运行情况。';
      return;
    }
    const routes=(live.routes||[]).filter(r=>receipt.ingress.some(i=>i.ingress_id===r.ingress_id&&i.domain===r.domain));
    accessLinks(box,live,routes);
    if(live.ingress_status==='verified'&&!box.hidden){
      cache.delete(receipt.deployment);dirty=true;
      hint.textContent='公网验证通过，可以直接打开服务。';
    }else if(Date.now()<deadline&&live.ingress_status==='pending'){
      poll=setTimeout(safe(observe),5000);
    }else hint.textContent='公网验证尚未通过，请到域名与访问查看原因。';
  }
  poll=setTimeout(safe(observe),2500);
}
function progress(data){
  clearTimeout(poll);
  result(data);
  job=data.operation_id?{operation_id:data.operation_id}:data.plan_ref?{plan_ref:data.plan_ref}:null;
  const running=['queued','running'].includes(data.status);
  $('progress').hidden=$('progress').disabled=!job;
  const box=$('record');
  const title=data.deployed===false?'已构建，尚未上线':results[data.status]||data.status;
  box.replaceChildren(node('div','line',node('h3','',actions[data.action]||data.action||'操作进度'),
    badge(title,data.status==='failed'?'bad':running||data.deployed===false?'warn':'ok')));
  const message=data.deployed===false?'还需要批准构建产物。在项目或服务中选择「安装已有版本」继续。':
    data.recovery==='restored'?'变更未成功，已恢复之前的版本。':
    data.status==='unknown'?'执行结果尚未核实。先查询原操作，请勿重复提交。':
    running?'正在自动查询进度。关闭面板后，可在操作记录中继续查看。':
    data.ingress_status==='pending'?'服务变更已受理，公网地址仍在验证。请到域名与访问查看。':'';
  const hint=node('p','guidance',message);
  if(message)box.append(hint);
  if(data.status==='succeeded'&&data.deployed!==false&&data.action!=='undeploy'){
    const access=node('div');
    box.append(access);
    accessLinks(access,data,routesFor(data));
    if(data.ingress_status==='pending'&&data.deployment&&data.actual&&data.ingress?.length){
      hint.textContent='服务已运行，公网地址仍在验证。通过后将在这里显示访问链接。';
      watchAccess(data,access,hint);
    }
  }
  box.append(pairs({'项目':data.project,'环境':data.environment,'操作人':data.actor,'受理时间':formatTime(data.created),
    '完成时间':data.finished&&formatTime(data.finished),'说明':errorText[data.code]||data.code}));
  for(const step of data.steps||[])box.append(node('div','step',node('span','dot'),steps[step.step]||step.step,node('small','',formatTime(step.at))));
  if(data.operation_id)box.append(node('div','idLine',node('small','','操作号'),node('code','grow',data.operation_id),copy(data.operation_id)));
  if(dirty)cache.delete(target.deployment);
  if(data.status==='succeeded'&&data.deployed!==false&&data.deployment&&data.action!=='undeploy'){
    const view=button(data.action==='set_ingress'?'查看域名验证':'查看运行情况',async()=>{
      const id=panel;
      const index=await discover();
      if(id!==panel)return;
      const dep=index.items.find(r=>r.kind==='deployment'&&r.deployment===data.deployment);
      if(!dep)throw Error('当前没有查看该服务的权限');
      install(index);dirty=true;return openResource(dep,data.action==='set_ingress'?'network':'status');
    },'normal','right');
    box.append(view);
  }
  if(running&&job){
    const id=panel,ref=job;
    poll=setTimeout(safe(async()=>{
      if(id!==panel||!$('drawer').open)return;
      const update=await call('get_operation',ref);
      if(id===panel){dirty=true;progress(update)}
    }),2200);
  }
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
    $('change').disabled=data.state==='removed';
    if(target.deployment){
      cache.set(target.deployment,data);
      $('health').disabled=data.state!=='running'||!can('healthcheck');
    }
    if(action==='networkTab')showNetwork(data);
    else summary(data);
  }else if(request==='history'){
    $('record').querySelector('.more')?.remove();
    $('record').append(...data.items.map(historyRow));
    historyCursor=data.cursor;
    if(data.cursor)$('record').append(button('更多操作',()=>select('history',true),'text more'));
    if(!$('record').childElementCount)$('record').textContent='暂无操作';
  }else if(action==='check_updates'){
    $('details').append(valueBox(data.change?'有不同的可发布版本':'已使用站点当前版本',pairs({'当前版本':data.current,'候选版本':data.candidate,'来源':data.source})));
    if(data.change)$('details').append(button('查看发布选项',()=>editor('publish',{...target,revision:data.candidate})));
  }else{dirty=true;progress(data)}
}
for(const [id,a] of Object.entries({status:'status',history:'history',networkTab:'networkTab',health:'healthcheck',updates:'check_updates',networkRefresh:'networkTab'})){
  $(id).onclick=safe(async()=>{const btn=$(id);btn.disabled=true;try{await select(a)}finally{if(loginRef&&$('drawer').open)btn.disabled=false}});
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
  clearTimeout(poll);panel++;notice('');edit=null;detail={};target={};
  if(loginRef&&dirty){dirty=false;safe(refresh)()}
};
function editRoute(route=null,replace=false){
  edit=route?{route,replace}:null;
  $('ingressForm').reset();
  $('editTitle').textContent=route?(replace?'更换域名 · ':'增加别名 · ')+route.domain:'绑定新域名';
  $('routePath').value=route?.path||'/';$('routeEndpoint').value=route?.endpoint||'';
  $('routeExtra').open=!!route&&route.path!=='/';
  $('addRoute').hidden=!target.deployment||!!route;
  $('ingressForm').hidden=!route;
  if(route)beginRoute();
}
function beginRoute(){
  if(!target.deployment)return;
  $('addRoute').hidden=true;
  $('ingressForm').hidden=false;
  $('drawer').querySelector('.scroll').scrollTop=0;
  $('routeDomain').focus({preventScroll:true});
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
  return [c.edge,c.sample!==c.domain&&c.sample,check('DNS',c.dns),check('TLS',c.tls),c.services?.length&&('服务 '+(Array.isArray(c.services)?c.services.join('、'):c.services)),check('业务',c.business),errorText[c.code]||c.code].filter(Boolean).join(' · ');
}
function showNetwork(d){
  $('network').hidden=false;$('routes').replaceChildren();
  editRoute();
  if(target.deployment){
    $('networkIntro').textContent=[ingressLabel(d),d.ingress_observed_at&&formatTime(d.ingress_observed_at)].filter(Boolean).join(' · ');
    if(!routesFor(d).length)beginRoute();
    for(const r of d.ingress||[]){
      const url=urlFor(d,r),p=receipt(d,r);
      const row=node('div','route',url?link(url,r.domain+r.path):node('b','',r.domain+r.path));
      if(r.deny){row.append(node('p','','已保留拒绝规则'));$('routes').append(row);continue}
      const groups=r.backends.map(b=>b.group+' '+b.weight+'%').join(' / ');
      const strategy=({failover:'主备',single:'单节点',active_active:'多节点'})[r.strategy]||r.strategy;
      row.append(pairs({'指定服务':r.service,'内部端点':r.endpoint,'访问':r.access==='authenticated'?'需要认证':'公开','节点':strategy+' · '+r.edges.join(' / '),'分流':groups,'穿透线路':p?.tunnels,'转发目标':p?.members}));
      const checks=(d.public_checks||[]).filter(c=>c.domain===r.domain&&(!c.path||c.path===r.path));
      for(const c of checks)row.append(node('p','evidence',evidence(c)));
      row.append(node('div','line',button('添加别名',()=>editRoute(r)),button('更换域名',()=>editRoute(r,true)),button('解绑',()=>routeDraft({remove:[withdrawal(r)]}),'text danger')));
      $('routes').append(row);
    }
  }else{
    $('networkIntro').textContent=d.network?'当前环境获准使用的网络资源':'暂无可见的网络资源';
    for(const [k,t] of Object.entries({zones:'域名区域',edges:'公网节点',tunnels:'穿透线路',endpoints:'服务端点',services:'服务分配'})){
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
$('addRoute').onclick=()=>{editRoute();beginRoute()};
$('cancelRoute').onclick=()=>editRoute();


// The draft is local. Only the exact plan returned by preflight can be submitted.
function invalidate(){
  formVersion++;plan=null;$('ack').checked=false;$('approval').hidden=true;
  $('confirm').disabled=$('confirm').hidden=true;$('track').hidden=true;$('planView').replaceChildren();
  $('revise').hidden=true;$('preview').hidden=$('params').hidden=false;
}
function defaults(a){
  const p=target.project||resource.project||'',dep=target.deployment?target:{deployment:''};
  const destination=target.deployment?target:{project:p,environment:env,name:''};
  return ({
    publish:{...destination,revision:''},deploy:{...destination,release_id:''},build:{project:p,revision:''},
    rollback:{...dep,release_id:''},change_runtime:{...dep,intent:detail.state==='stopped'?'start':'restart'},
    backup:{...dep,data:''},restore:{...dep,data:'',destination:'new',backup_id:''},
    set_policy:{...dep,expected_revision:detail.policy_revision||0,changes:{on_failure:'pause'}},
    save_project:target.project?{mode:'update',project:p,source:detail.source,manifest:detail.manifest,expected_revision:detail.revision}:
      {mode:'create',project:'',source:''},
    remove_project:{project:p,expected_revision:detail.revision}
  })[a]||dep;
}
const descriptions={
  publish:'选择已登记的版本，构建并替换当前版本。服务名、环境和已有域名保持不变。',
  deploy:'使用已经构建的产物上线，跳过重新构建。',
  rollback:'只列出本服务成功上线过的其他版本。回滚程序不会还原数据或已解绑的域名。',
  change_runtime:'调整服务运行方式，保留当前版本。停止服务后，现有地址会暂时无法访问。',
  build:'构建产物供以后安装，不改变正在运行的服务。',
  save_project:'把站点准备好的代码来源登记为项目，完成后可选择版本上线。',
  remove_project:'移除项目登记前，请先下线该项目的所有服务。',
  set_ingress:'只调整域名指向。解绑后将拒绝通过该地址访问，服务本身继续运行。',
  undeploy:'将停止这个服务并撤下它的入口。若只想暂停，请改用「启停与副本」。',
  prune:'清理不再使用的构建产物。清理后无法再选择这些版本回滚。',
  set_policy:'设置维护失败时的处理方式。其他维护参数可在高级选项中设置。',
  backup:'备份服务的数据。开始前需先停止写入。',restore:'选择备份和恢复位置。覆盖原数据前，请确认已停止写入。'
};
function optionList(items,placeholder='请选择'){
  return [['',placeholder],...items.map(i=>Array.isArray(i)?i:[i,i])];
}
function need(text,parent=$('fields')){
  parent.append(node('p','guidance',text));
}
function fields(a,draft=defaults(a)){
  invalidate();
  $('preview').disabled=false;
  const root=$('fields');
  root.replaceChildren();$('advanced').open=false;
  const fresh=['publish','deploy'].includes(a)&&!draft.deployment;
  $('publishField').hidden=!fresh;
  $('publishDomain').value='';
  function put(){$('args').value=JSON.stringify(draft,null,2)}
  put();
  function field(key,title,list,value,onChange,group=root){
    const c=node(list?'select':'input');
    c.name=key;c.autocomplete='off';c.required=true;
    if(list)options(c,list,value);
    else{
      if(typeof value==='number'){c.type='number';c.min='1'}
      c.value=value||'';c.placeholder='输入'+title;
    }
    group.append(node('label','',title,c));
    c.oninput=()=>{
      invalidate();
      const v=c.type==='number'?Number(c.value):c.value;
      if(onChange)onChange(v);else draft[key]=v;
      put();
    };
    return c;
  }
  if(!can(a))need('当前身份仅能预览这项变更。实际执行需要站点管理员授权。');
  if(a==='set_ingress'){
    const names=(draft.remove||[]).map(item=>{
      const r=detail.ingress?.find(x=>x.ingress_id===item.ingress_id);
      return r?r.domain+r.path:item.ingress_id;
    });
    root.append(pairs({'绑定到':nameOf(resource),'新增地址':draft.add?.map(r=>r.domain+r.path).join('、'),'解绑地址':names.join('、')}));
    return;
  }
  if(a==='set_policy'){
    field('on_failure','维护失败时',[['pause','暂停自动更新'],['rollback','回滚']],'pause',v=>draft.changes.on_failure=v);
    return;
  }
  if(a==='save_project'){
    const sources=(choices.sources||[]).filter(s=>draft.mode==='update'?s.project===draft.project:!projectRows().some(r=>r.project===s.project));
    if(!sources.length){
      need('没有可登记的来源。请站点管理员先接入项目代码、固定可发布版本并授予来源权限。');
      $('preview').disabled=true;return;
    }
    const update=v=>{
      draft.source=v;
      draft.project=sources.find(s=>s.source===v)?.project||'';
    };
    if(sources.length===1)update(sources[0].source);
    field('source','项目与来源',optionList(sources.map(s=>[s.source,s.project+' · '+s.source+(s.current?' / '+s.current:'')]),'选择站点已授权的项目来源'),draft.source,update);
    put();
    return;
  }
  if(fresh){
    const projects=assignedProjects().map(r=>r.project);
    if(!draft.project&&projects.length===1)draft.project=projects[0];
    if(!target.project){
      field('project','要上线哪个项目？',optionList(projects.map(p=>[p,p+(placements(p).length?'':' · 此环境暂无空位')]),'选择项目'),draft.project,v=>{
        draft.project=v;draft.name='';draft.revision='';fields(a,draft);
      });
    }
    if(!draft.project){$('publishField').hidden=true;need('从已登记的项目里选择。没有想要的项目时，先到「项目与版本」登记。');return}
    const available=placements(draft.project);
    if(!available.length){
      const current=usable().filter(r=>r.project===draft.project);
      const others=[...new Set((choices.slots||[]).filter(s=>s.project===draft.project&&s.environment!==env).map(s=>s.environment))];
      need(env+' 暂时没有为 '+draft.project+' 分配的空闲服务名。'+(others.length?'可切换到 '+others.join('、')+'。':'如需多开一份，请让站点管理员分配新的服务名。'));
      if(current.length&&!$('drawer').open)root.append(button('更新已有服务',()=>{
        $('editor').close();pickService('publish',draft.project);
      },'normal'));
      else if(current.length)need('要更新原服务，请在项目详情中选择已有服务。');
      $('publishField').hidden=true;$('preview').disabled=true;return;
    }
    if(available.length===1)draft.name=available[0].name;
    field('name','服务名 · '+env,optionList(available.map(s=>s.name),'选择已分配的服务名'),draft.name);
  }
  const project=draft.project||resource.project;
  const src=sourceFor(project);
  if(['publish','build'].includes(a)){
    const versions=src?.revisions||[];
    if(a==='publish'&&detail.version&&src?.current===detail.version)need('已在运行站点当前版本。需要其他版本时，请从下方选择，或让管理员在站点登记新版本。');
    const labels=versions.map(v=>[v,v+(detail.version===v?' · 正在运行':'')+(src.current===v?' · 站点当前版本':'')]);
    draft.revision=draft.revision||src?.current||'';
    if(!versions.length){need('当前没有可选版本。请管理员检查项目的来源、版本和你的访问权限。');$('preview').disabled=true}
    field('revision','发布版本',optionList(labels,'选择已登记的版本'),draft.revision);
  }
  if(['deploy','rollback','restore'].includes(a)){
    const kind=a==='restore'?'backup':'release';
    const lookup=a==='deploy'?{project}:target;
    const key=kind==='backup'?'backup_id':'release_id';
    const c=field(key,kind==='backup'?'可用备份':'已构建版本',[['','正在读取记录…']],'',v=>{
      draft[key]=v;
      if(kind==='backup')draft.data=c.selectedOptions[0].dataset.data||'';
    });
    c.disabled=true;
    safe(async()=>{
      let cursor;const items=[];
      do{
        const res=await call('history',{target:lookup,kind,limit:50,...(cursor?{cursor}:{})});
        if(!c.isConnected)return;
        items.push(...res.items);cursor=res.cursor;
      }while(cursor);
      const allowed=items.filter(x=>kind==='backup'?x.verified&&x.release_id===detail.release_id:
        !x.pruned&&x.release_id!==detail.release_id&&(!src||(x.source===src.source&&src.revisions.includes(x.revision))));
      allowed.sort((x,y)=>Number(y.release_id===detail.previous)-Number(x.release_id===detail.previous));
      const rows=allowed.map(x=>[x[key],[(x.revision||x.data),x.release_id===detail.previous?'上一个版本':'',x.created&&formatTime(x.created),x[key]?.slice(-6)].filter(Boolean).join(' · ')]);
      options(c,optionList(rows,rows.length?'请选择':'没有符合条件的记录'),'');
      if(kind==='backup')allowed.forEach((b,i)=>c.options[i+1].dataset.data=b.data);
      c.disabled=false;
      if(!rows.length)need(a==='rollback'?'还没有其他可回滚的版本。已清理或停用的版本不能回滚。':'未找到可用记录。请检查历史记录与权限。');
    })().finally(()=>{if(c.isConnected&&c.disabled){c.disabled=false;options(c,[['','无法读取记录，请重新打开重试']],'')}});
    if(a==='restore')field('destination','恢复到',[['new','新位置'],['replace','覆盖原数据']],'new');
  }
  if(a==='change_runtime'){
    const intents=[['restart','重启服务'],['scale','调整副本数'],['start','启动服务'],['stop','停止服务']]
      .filter(([v])=>!choices.intents||choices.intents.includes(v));
    if(!intents.some(([i])=>i===draft.intent))draft.intent='';
    field('intent','运行操作',optionList(intents),draft.intent,v=>{
      draft.intent=v;delete draft.replicas;fields(a,draft);
    });
    if(draft.intent==='scale'){
      draft.replicas=detail.replicas||1;
      field('replicas','目标副本数',null,draft.replicas);
    }
  }
  if(a==='backup')field('data','站点登记的数据名称',null,draft.data);
  if(['undeploy','prune','remove_project'].includes(a))need('请仔细核对影响范围和保留内容。');
  put();
}
function editor(a,draft){
  $('action').value=a;
  const fresh=a==='publish'&&!target.deployment;
  const title=fresh?'上线新服务':a==='publish'?'发布新版':a==='save_project'&&target.project?'更新项目来源':actions[a];
  $('changeTitle').textContent=title;
  $('changeScope').textContent=[resource.environment||env,resource.kind&&nameOf(resource),detail.version&&'当前 '+detail.version].filter(Boolean).join('  /  ');
  $('purpose').textContent=fresh?'创建独立运行的服务。未填写域名时，默认不开放公网访问。':descriptions[a];
  $('fields').oninput=null;
  $('advanced').hidden=$('fields').hidden=false;
  fields(a,draft);$('editor').showModal();$('editor').querySelector('.scroll').scrollTop=0;
}
function newService(project){
  target={};resource={};detail={};
  if(project)editor('publish',{project,environment:env,name:'',revision:''});
  else editor(assignedProjects().length?'publish':'save_project');
}
function publishVersion(){
  const project=githubProject(resource.project);
  if(project)githubEditor(project,target.deployment?resource:null);
  else editor('publish');
}
$('register').onclick=()=>{
  target={};resource={};detail={};editor('save_project');
};
$('create').onclick=()=>{
  if(page==='network')return pickService('network');
  target={};resource={};detail={};
  if(page==='environment')return environmentEditor();
  if(choices.onboarding)return githubEditor();
  editor('save_project');
};
$('change').onclick=safe(()=>{
  if(target.environment){env=target.environment;$('envSelect').value=env;$('drawer').close();return showPage('deployment')}
  publishVersion();
});
$('revise').onclick=()=>{
  if($('editor').dataset.discovery){
    $('editor').close();
    $('picker').showModal();
    return;
  }
  invalidate();$('editor').querySelector('.scroll').scrollTop=0;
};
$('args').oninput=()=>{invalidate();$('fields').hidden=true;$('preview').disabled=false};
$('publishDomain').oninput=invalidate;
$('editor').onclose=()=>{
  delete $('editor').dataset.discovery;
  $('revise').textContent='返回修改';
  invalidate();notice('');
};
$('ack').onchange=()=>{$('confirm').disabled=!plan||!$('ack').checked};

// Intake forms use only the references supplied by discover. Keep the ordinary
// preflight JSON editor separate from these two narrower request formats.
function namedFields(){
  return Object.fromEntries([...$('fields').querySelectorAll('[name]')].map(c=>[c.name,c]));
}
function intakeForm(template,action,title,scope,description){
  invalidate();
  notice('');
  $('action').value=action;
  $('changeTitle').textContent=title;
  $('changeScope').textContent=scope;
  $('purpose').textContent=description;
  $('args').value=$('publishDomain').value='';
  $('advanced').hidden=$('publishField').hidden=true;
  $('preview').disabled=$('fields').hidden=false;
  $('fields').replaceChildren($(template).content.cloneNode(true));
  $('fields').oninput=()=>{invalidate();notice('')};
  return namedFields();
}
function startIntake(focus){
  $('editor').showModal();
  $('editor').querySelector('.scroll').scrollTop=0;
  focus.focus({preventScroll:true});
}
function githubEditor(project,service){
  const f=intakeForm('githubFields','publish_github',service?'从 GitHub 更新':'从 GitHub 部署',
    project?.project||'公开仓库',service?'读取默认分支的新提交。填写其他域名会增加一个访问地址，保留已有地址。':
      '读取公开仓库默认分支的最新提交。核对版本和域名后再上线。');
  if(project){
    f.repository.value=project.repository;
    f.project.value=project.project;
    f.repository.readOnly=f.project.readOnly=true;
    if(project.kind==='dockerfile')f.port.value=project.port;
  }
  const available=pools().filter(p=>!project?.host||p.host===project.host);
  const current=service?.environment||env;
  const selected=available.find(p=>p.environment===current)||(service?null:available[0]);
  const list=available.map(p=>[p.environment,[p.environment,p.purpose,poolStatus(p)].filter(Boolean).join(' · ')]);
  options(f.environment,selected?list:[['','没有可用环境']],selected?.environment);
  f.environment.disabled=!!service||!available.length;
  if(service)f.domain.value=routesFor(detail).find(r=>r.path==='/')?.domain||service.domains?.[0]||'';
  function suggest(){
    const pool=poolFor(f.environment.value);
    const hint=$('domainHint');
    hint.replaceChildren();
    $('preview').disabled=!pool||!!pool.paused||!!pool.offline;
    $('envHint').textContent=!pool?'请联系管理员开通 GitHub 部署环境。':
      pool.offline?errorText.environment_offline:pool.paused?errorText.admissions_paused:
      [capacityText(pool),poolStatus(pool)==='容量已满'?'仅可更新已有服务':'',pool.dockerfile?'根目录有 index.html 或已授权的 Dockerfile':'根目录需有 index.html'].filter(Boolean).join(' · ');
    if(!pool)return;
    const slug=repoName(f.repository.value.trim()).split('/')[1]||'';
    const name=(f.project.value.trim()||slug).toLowerCase().replace(/[^a-z0-9-]+/g,'-').replace(/^-+/,'').slice(0,48).replace(/-+$/,'');
    const domains=pool.domains||[];
    const active=catalog.find(d=>d.kind==='deployment'&&d.state!=='removed'&&d.project===name&&d.environment===pool.environment);
    const picks=new Set([...(active?.domains||[]),...domains.map(pattern=>pattern.replace('*',name||'*'))]);
    hint.append(node('small','',name?'可选域名':'可用范围'));
    for(const host of picks){
      if(host.includes('*'))hint.append(node('code','version',host));
      else hint.append(button(host,()=>{f.domain.value=host;changed();f.domain.focus()},'suggestion'));
    }
    f.domain.placeholder=domains[0]?.replace('*','app')||'app.example.com';
  }
  function changed(){invalidate();notice('');suggest()}
  $('fields').oninput=changed;
  suggest();
  startIntake(project?service?f.domain:f.environment:f.repository);
}
function environmentEditor(pool){
  if(!canConfigure())return;
  const f=intakeForm('environmentFields','configure_environment',pool?'编辑环境':'新建环境',
    pool?.environment||'运行环境',pool?'容量按部署数量计算。基础环境的容量由站点配置。':
      '在现有主机上划分独立的逻辑环境。域名范围与主机资源由基础环境提供。');
  f.environment.value=pool?.environment||'';
  f.environment.readOnly=f.base.disabled=!!pool;
  f.environment.dataset.revision=pool?.revision??0;
  f.purpose.value=pool?.purpose||'';
  const bases=basePools();
  options(f.base,bases.map(p=>[p.environment,p.environment]),pool?.host||poolFor(env)?.host);
  f.capacity.readOnly=!!pool?.base;
  f.capacity.value=pool?.capacity??1;
  f.paused.checked=!!pool?.paused;
  function capacity(){
    const base=poolFor(f.base.value);
    $('preview').disabled=!base;
    if(!base){$('capacityHint').textContent='找不到基础环境，请刷新后重试。';return}
    f.capacity.min=Math.max(pool?.used||0,1);
    f.capacity.max=base.capacity;
    $('capacityHint').textContent=[pool&&'已用 '+pool.used,'上限 '+base.capacity,base.remaining!=null&&'主机共享余量 '+base.remaining].filter(Boolean).join(' · ');
  }
  f.base.onchange=capacity;capacity();
  startIntake(pool?f.purpose:f.environment);
}
function validate(control,valid,message){
  if(valid)return;
  const options=control.closest('details');
  if(options)options.open=true;
  control.focus();
  throw Error(message);
}
function checkName(control){
  validate(control,/^[a-z0-9][a-z0-9-]{0,47}$/.test(control.value.trim())&&!control.value.trim().endsWith('-'),
    '名称请用 1 至 48 个小写字母、数字或连字符，首尾不能是连字符。');
}
function environmentDraft(f){
  checkName(f.environment);
  validate(f.capacity,f.capacity.checkValidity(),errorText.invalid_capacity);
  const environment=f.environment.value.trim();
  validate(f.environment,f.environment.readOnly||!poolFor(environment),errorText.environment_conflict);
  return {environment,base:f.base.value,purpose:f.purpose.value.trim(),capacity:f.capacity.valueAsNumber,
    paused:f.paused.checked,expected_revision:Number(f.environment.dataset.revision)};
}
function githubDraft(f){
  const repository=f.repository.value.trim(),domain=f.domain.value.trim().toLowerCase();
  validate(f.repository,/^https:\/\/github\.com\/[a-z0-9][a-z0-9-]*\/[a-z0-9._-]+\/?$/i.test(repository),errorText.invalid_github_url);
  validate(f.domain,domain.includes('.')&&domain.split('.').every(part=>/^[a-z0-9][a-z0-9-]{0,62}$/.test(part)&&!part.endsWith('-')),errorText.invalid_domain);
  const draft={repository,environment:f.environment.value,domain};
  if(f.project.value.trim()){checkName(f.project);draft.project=f.project.value.trim()}
  validate(f.port,f.port.checkValidity(),errorText.invalid_port);
  if(f.port.value)draft.port=f.port.valueAsNumber;
  return draft;
}
function intakeReview(action,input,pre){
  const github=action==='publish_github';
  if(github&&!pre?.plan_ref)throw Error('未收到有效的部署计划，请重新预览。');
  const title=github?(pre.updating?'更新已有服务':'上线新服务'):$('changeTitle').textContent;
  const body=node('div','plan',badge(title,github&&pre.updating?'warn':'ok'));
  if(github){
    const existing=catalog.find(d=>d.kind==='deployment'&&d.deployment===pre.deployment);
    const extra=pre.updating&&!existing?.domains?.includes(pre.domain);
    if(pre.kind==='dockerfile')body.append(node('p','guidance','仅部署信任的源码与基础镜像，构建期间 RUN 无网络，运行时使用独立内网。'));
    body.append(pairs({'运行环境':pre.environment,'服务':pre.name||pre.deployment,'访问域名':pre.domain,
      '仓库':pre.repository,'提交':node('code','',pre.commit),'项目':pre.project,
      '构建方式':buildKind(pre.kind),'服务端口':pre.port,'计划有效至':pre.expires_at&&formatTime(pre.expires_at)}),
      node('p','',(extra?'将保留原有地址。':'')+'此域名将对外公开，请在公网验证通过后分享。'),
      node('details','raw',node('summary','','查看完整部署计划'),raw(pre)));
  }else body.append(pairs({'环境':input.environment,'基础环境':input.base,'用途':input.purpose||'未填写','部署容量':input.capacity,
    'GitHub 部署':input.paused?'暂停部署与更新':'允许部署与更新'}),node('p','','已上线的服务会继续运行。'));
  $('planView').replaceChildren(body);
  plan=github?{action,ref:pre.plan_ref,environment:pre.environment}:{action,input};
  $('preview').hidden=$('params').hidden=true;
  $('revise').hidden=$('confirm').hidden=$('confirm').disabled=false;
  $('confirm').textContent='确认'+(github?pre.updating?'更新':'部署':'保存');
  $('editor').querySelector('.scroll').scrollTop=0;
}
function showPlan(pre,a,input){
  const pending=pre.approval==='pending';
  const ready=pre.state==='ready'&&pre.plan_ref&&(pending||pre.approval==='approved');
  const verdict=pre.state==='no_change'?'无需变更':!ready?'预检未通过':pending?'等待站点批准':'预检通过';
  const tone=pre.state==='no_change'?'':!ready?'bad':pending?'warn':'ok';
  const body=node('div','plan',badge(verdict,tone));
  const scope=pre.target||input;
  const title=catalog.find(i=>i.deployment&&i.deployment===scope.deployment);
  const release=$('fields').querySelector('[name=release_id]');
  const releaseName=release&&input.release_id===release.value?release.selectedOptions[0]?.textContent:input.release_id;
  const oldVersion=target.deployment&&input.deployment===target.deployment&&detail.version;
  const nextVersion=input.revision||releaseName;
  const keep={persistent_data:'持久数据',backups:'备份',history:'历史记录'};
  const intent=pre.intent||input.intent;
  body.append(pairs({'操作':$('changeTitle').textContent,'服务':input.name||title?.name||scope.deployment,'项目':scope.project,'环境':scope.environment,
    '版本':nextVersion&&[oldVersion,nextVersion].filter(Boolean).join(' → '),'执行顺序':pre.sequence,'变更意图':({scale:'调整副本数',stop:'停止',start:'启动',restart:'重启'})[intent]||intent,'副本数':input.replicas&&[detail.replicas,input.replicas].filter(Boolean).join(' → '),
    '项目来源':input.source,'恢复目标':input.destination==='replace'?'覆盖原数据':input.destination==='new'?'新位置':'','数据':input.data,
    '新增地址':input.add?.map(x=>x.domain+(x.path||'/')).join('、'),
    '解绑地址':input.remove?.map(x=>{const r=detail.ingress?.find(i=>i.ingress_id===x.ingress_id);return r?r.domain+r.path:x.ingress_id}).join('、'),
    '变更后的地址':(pre.ingress||input.ingress||[]).map(r=>r.domain+(r.path||'/')+(r.deny?'（拒绝访问）':'')).join('、'),
    '保留内容':pre.retained?.map(v=>keep[v]||v),'待清理制品':pre.candidates?.join('、'),
    '原因':errorText[pre.code]||pre.code,'计划有效期':pre.expires_in_seconds&&pre.expires_in_seconds+' 秒'}));
  for(const effect of pre.affected||[]){
    const reason=effect.reason==='override'?'覆盖原有泛域名路由':effect.reason;
    body.append(node('p','danger',[effect.domain,reason,effect.deployment].filter(Boolean).join(' · ')));
  }
  if(pending){
    body.append(node('p','guidance','请将计划号交给站点负责人审批。站点核准后，勾选下方确认。'));
    for(const [label,value] of [['计划号',pre.plan_ref],['指纹',pre.fingerprint]])if(value)
      body.append(node('div','idLine',node('small','',label),node('code','grow',value),copy(value)));
  }
  body.append(node('details','raw',node('summary','','查看完整预检结果'),raw(pre)));
  $('planView').replaceChildren(body);
  if(ready){
    plan={action:a,ref:pre.plan_ref,pending};
    $('preview').hidden=$('params').hidden=true;$('revise').hidden=$('confirm').hidden=false;
    $('confirm').textContent='确认'+(({scale:'调整副本',start:'启动',restart:'重启',stop:'停止'})[intent]||$('changeTitle').textContent);
    $('approval').hidden=!pending;$('confirm').disabled=pending;
  }
  if(ready)$('editor').querySelector('.scroll').scrollTop=0;
  else $('planView').scrollIntoView({block:'nearest'});
}
$('preview').onclick=safe(async()=>{
  invalidate();
  notice('');
  const id=formVersion,a=$('action').value;
  if(a==='configure_environment')return intakeReview(a,environmentDraft(namedFields()));
  if(a==='publish_github'){
    const draft=githubDraft(namedFields());
    $('preview').disabled=true;
    $('planView').replaceChildren(node('p','hint','正在读取仓库并检查部署条件…'));
    try{
      const pre=await call('preview_github',draft);
      if(id===formVersion)intakeReview(a,draft,pre);
    }catch(e){
      if(id===formVersion){$('planView').replaceChildren();throw e}
    }finally{
      if(id===formVersion)$('preview').disabled=false;
    }
    return;
  }
  let input;
  try{input=JSON.parse($('args').value)}catch{throw Error('请检查高级参数中的 JSON 格式')}
  if(!$('fields').hidden){
    const missing=[...$('fields').querySelectorAll('[required]')].find(c=>c.disabled||!c.checkValidity());
    if(missing){missing.focus();throw Error('请先填写或选择'+missing.parentNode.firstChild.textContent)}
  }
  if(!input||Array.isArray(input)||typeof input!=='object')throw Error('预检输入应为 JSON 对象');
  if(target.deployment&&input.deployment!==target.deployment)throw Error('请在当前服务内操作');
  if(input.environment&&input.environment!==env)throw Error('请先切换到目标环境');
  if(target.project&&input.project!==target.project)throw Error('请先打开目标项目');
  const domain=$('publishDomain').value.trim();
  if(domain&&!$('publishField').hidden){
    if('ingress' in input)throw Error('请只在一处填写发布域名');
    input.ingress=[{domain}];
  }
  $('preview').disabled=true;
  try{
    const pre=await call('preflight',{action:a,input});
    if(id===formVersion)showPlan(pre,a,input);
  }finally{if(loginRef)$('preview').disabled=false}
});
function operationView(data,environment){
  dirty=true;
  $('editor').close();
  if(environment){
    env=environment;$('envSelect').value=env;
  }
  if(!$('drawer').open||environment){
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
  const locked=$('editor').querySelectorAll(':is(input,textarea,select,button):enabled:not(.close)');
  for(const c of locked)c.disabled=true;
  let accepted;
  try{
    const input=p.action==='configure_environment'?p.input:p.action==='publish_github'?{plan_ref:p.ref}:{plan_ref:p.ref,confirm:true};
    accepted=await call(p.action,input);
  }catch(e){
    if(id!==formVersion||e===stale)return;
    if(p.action==='configure_environment')throw e;
    if(p.action==='publish_official'&&['busy','plan_expired','stale_plan','denied','deployment_exists','source_denied','approval_required'].includes(e.message))throw e;
    if(p.action==='publish_github'&&['busy','plan_expired','stale_plan','admissions_paused','pool_full','denied'].includes(e.message))throw e;
    if(e.message==='approval_required'){
      plan={...p,pending:true};$('approval').hidden=false;$('ack').checked=false;
      throw e;
    }
    $('track').hidden=false;
    $('track').onclick=safe(async()=>{const o=await call('get_operation',{plan_ref:p.ref});if(id===formVersion)operationView(o,p.environment)});
    throw Error((errorText[e.message]||e.message)+'。请先查询原计划的受理情况。');
  }finally{
    for(const c of locked)c.disabled=false;
    if(id===formVersion){$('preview').disabled=!loginRef;$('confirm').disabled=true}
  }
  if(id!==formVersion)return;
  if(p.action!=='configure_environment')return operationView(accepted,p.environment);
  $('editor').close();
  if($('drawer').open){dirty=false;$('drawer').close()}
  try{await refresh()}
  catch(e){if(e!==stale)throw Error('环境已保存，列表暂时无法更新，请刷新。')}
});
signout();
safe(()=>connect(true))();
