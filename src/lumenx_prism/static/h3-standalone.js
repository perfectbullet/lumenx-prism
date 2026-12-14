'use strict';
(()=>{
const mode=location.pathname.split('/').pop().replace('h3-',''),labels={t2v:'T2V 文生视频',fl2va:'FL2VA 首尾帧视频',ref2va:'Ref2VA 参考生视频'},endpoint='/v1/videos/h3/'+mode+'/jobs';
const $=id=>document.getElementById(id),states={queued:'排队中',running:'处理中',succeeded:'已完成',failed:'失败',cancelled:'已取消／归档'},store='prism.h3-standalone.'+mode+'.';
let busy=false,polling=false,current=null,refs=[],offset=0,historySeq=0,detailSeq=0,referenceSeq=0,videoUrl=null,pending=null,previewUrls=[],updateTarget=null,versionSequence=0,versionUrls=[];
const get=k=>{try{return sessionStorage.getItem(store+k);}catch{return null;}},put=(k,v)=>{try{v===null?sessionStorage.removeItem(store+k):sessionStorage.setItem(store+k,v);}catch{}};
try{pending=JSON.parse(get('pending')||'null');$('token').value=sessionStorage.getItem('prism.images.serviceToken')||'';}catch{}
const node=(tag,text='')=>{const e=document.createElement(tag);e.textContent=text;return e;};
function status(s,error=false){$('status').textContent=s;$('status').className=error?'error':'';}
async function api(url,options={}){const c=new AbortController(),t=setTimeout(()=>c.abort(),url.startsWith('/v1/media/references/')?180000:45000),headers={...options.headers},token=$('token').value.trim();if(token)headers.Authorization='Bearer '+token;if(typeof options.body==='string')headers['Content-Type']='application/json';try{const r=await fetch(url,{...options,headers,cache:'no-store',signal:c.signal});if(!r.ok){let d;try{d=await r.json();}catch{}throw Error(d?.detail?.code||JSON.stringify(d?.detail)||'请求失败 '+r.status);}return r;}catch(e){if(e.name==='AbortError')throw Error('请求超时，相同输入重试会复用提交标识。');throw e;}finally{clearTimeout(t);}}
async function json(url,options){return(await api(url,options)).json();}
async function locked(fn){if(busy)return;busy=true;$('generate').disabled=true;for(const id of ['files','firstFile','lastFile','videoFiles','audioFiles'])$(id).disabled=true;$('restore').disabled=true;$('retry').disabled=true;$('updateTask').disabled=true;try{await fn();}catch(e){status(e.message,true);}finally{busy=false;$('generate').disabled=false;for(const id of ['files','firstFile','lastFile','videoFiles','audioFiles'])$(id).disabled=false;$('restore').disabled=!current;$('retry').disabled=!current||current.status!=='failed';$('updateTask').disabled=!updateTarget;}}
function orderedRefs(){return [...refs].sort((a,b)=>({first:0,last:1,image:2,video:3,audio:4}[a.role||a.kind])-({first:0,last:1,image:2,video:3,audio:4}[b.role||b.kind]));}
function updateSizeHint(){
 if(mode!=='fl2va')return;
 const first=refs.find(r=>r.role==='first');
 for(const key of ['width','height'])$(key).placeholder=first?.[key]||'跟随首帧';
 $('sizeHint').textContent=first?.width?'留空沿用首帧 '+first.width+' × '+first.height+'，也可同时填写宽高覆盖。':'上传首帧后自动使用其宽高。';
}
async function renderReferences(){
 const seq=++referenceSeq;for(const u of previewUrls)URL.revokeObjectURL(u);previewUrls=[];$('references').replaceChildren();refs=orderedRefs();let image=0,video=0,audio=0;
 updateSizeHint();frameHint();
 for(const r of refs){const c=node('article'),tag=r.kind==='image'?'img':r.kind==='video'?'video':'audio',preview=node(tag);if(tag!=='img'){preview.controls=true;preview.preload='none';}else preview.alt='参考图片';
 let label=r.role==='first'?'首帧 · <Picture 1>':r.role==='last'?'尾帧 · <Picture 2>':r.kind==='image'?'<Picture '+(++image)+'>':r.kind==='video'?'<Video '+(++video)+'>'+(r.use_audio?' · 原声 <Audio '+(++audio)+'>':''):'<Audio '+(++audio)+'>';
 c.append(preview,node('strong',label),node('small',r.name||r.id));
 if(r.kind==='video'&&r.has_audio){const l=node('label'),cb=node('input');cb.type='checkbox';cb.checked=!!r.use_audio;cb.onchange=()=>{r.use_audio=cb.checked;renderReferences();};l.append(cb,document.createTextNode('参考此视频原声'));c.append(l);}
 const actions=node('div');actions.className='row';const same=refs.filter(x=>x.kind===r.kind&&!x.role),index=same.indexOf(r);
 for(const [label,delta]of [['前移',-1],['后移',1],['移除',0]]){if(r.role&&delta)continue;const b=node('button',label);b.type='button';b.disabled=delta!==0&&(index+delta<0||index+delta>=same.length);b.onclick=()=>locked(async()=>{if(delta){const a=refs.indexOf(r),b=refs.indexOf(same[index+delta]);[refs[a],refs[b]]=[refs[b],refs[a]];}else refs=refs.filter(x=>x!==r);await renderReferences();});actions.append(b);}c.append(actions);$('references').append(c);
 try{const blob=await(await api('/v1/media/'+r.id+'/download')).blob();if(seq!==referenceSeq)return;const u=URL.createObjectURL(blob);previewUrls.push(u);preview.src=u;}catch(e){c.append(node('small','预览失败：'+e.message));}
 }
}
for(const [id,kind,role] of [['files','image',null],['firstFile','image','first'],['lastFile','image','last'],['videoFiles','video',null],['audioFiles','audio',null]])$(id).onchange=()=>locked(async()=>{
 const input=$(id),files=Array.from(input.files),limit={image:20,video:128,audio:32}[kind],count={image:9,video:3,audio:3}[kind];
 try{if(!role&&refs.filter(r=>r.kind===kind).length+files.length>count)throw Error('此类参考最多 '+count+' 个');for(const f of files){if(f.size>limit*1024*1024)throw Error('文件不能超过 '+limit+' MB');status('正在保存与校验：'+f.name);const form=new FormData();form.append('file',f);const a=await json(kind==='image'?'/v1/media':'/v1/media/references/'+kind,{method:'POST',body:form});if(role)refs=refs.filter(r=>r.role!==role);refs.push({id:a.id,name:f.name,kind,role,width:a.width,height:a.height,has_audio:a.has_audio,use_audio:false});}status('素材已保存，请核对参考标签后提交。');}finally{input.value='';await renderReferences();}
});
function payload(){
 const seed=Number($('seed').value);if(!/^\d+$/.test($('seed').value)||!Number.isSafeInteger(seed)||seed<0)throw Error('种子须为0～9007199254740991整数');
 const width=$('width').valueAsNumber||null,height=$('height').valueAsNumber||null;
 if(mode==='fl2va'?(width===null)!==(height===null):width%32||height%32||width*height>2000000)
  throw Error(mode==='fl2va'?'宽度和高度须同时设置或同时留空':'尺寸为32的倍数，总像素不超过2 MP');
 const p={engine:'standalone',mode,prompt_mode:'raw',name:$('name').value.trim(),prompt:$('prompt').value,width,height,duration_seconds:Number($('duration').value),seed,steps:Number($('steps').value),generate_audio:$('audio').value==='true',ref_image_size:$('precision').value,reference_media_ids:[],reference_audio_media_ids:[],video_references:[]};
 if(mode==='fl2va'){
  p.first_frame_media_id=refs.find(r=>r.role==='first')?.id;
  if(!p.first_frame_media_id)throw Error('请上传首帧');
  p.last_frame_media_id=refs.find(r=>r.role==='last')?.id||null;
  const output=fl2vaTiming();
  if(output.frames<(p.last_frame_media_id?2:1))throw Error('目标时长不足以容纳所需帧数');
  p.output_fps=output.fps;
 }
 if(mode==='ref2va'){if(!refs.length)throw Error('请至少上传一种参考素材');p.reference_media_ids=refs.filter(r=>r.kind==='image').map(r=>r.id);p.reference_audio_media_ids=refs.filter(r=>r.kind==='audio').map(r=>r.id);p.video_references=refs.filter(r=>r.kind==='video').map(r=>({media_id:r.id,use_audio:!!r.use_audio}));}
 return p;
}
async function history(){const seq=++historySeq,q=new URLSearchParams({type:'video_generation',prompt_mode:'raw',video_mode:mode,limit:12,offset});if($('filter').value==='held'){q.set('status','queued');q.set('scheduling_paused','true');}else if($('filter').value){q.set('status',$('filter').value);if($('filter').value==='queued')q.set('scheduling_paused','false');}const d=await json('/v1/jobs?'+q);if(seq!==historySeq)return;$('history').replaceChildren();for(const j of d.items){const b=node('button');b.type='button';b.dataset.id=j.id;b.setAttribute('aria-current',String(j.id===current?.id));b.append(node('strong',j.display_title||'H3 独立视频'),node('small',(j.scheduling_paused?'已暂缓':states[j.status]||j.status)+' · '+new Date(j.created_at).toLocaleString('zh-CN',{hour12:false})),node('small',PrismTiming.text(j)+(PrismTiming.waitText(j)?' · '+PrismTiming.waitText(j):'')));b.onclick=()=>locked(()=>select(j.id));$('history').append(b);}if(!d.items.length)$('history').append(node('p','暂无独立 H3 任务。'));$('page').textContent='第 '+(offset/12+1)+' 页 · 共 '+d.total+' 条';$('prev').disabled=!offset;$('next').disabled=!d.has_more;}
let copyFeedbackTimer;
function renderTaskSummary(j){
 $('taskTitle').textContent=j.display_title||j.request.name||'H3 独立视频';
 $('meta').textContent=j.scheduling_paused?'已暂缓':states[j.status]||j.status;
 $('meta').dataset.state=j.scheduling_paused?'queued':j.status;
 $('taskFacts').hidden=false;
 $('taskRevision').textContent='第 '+(j.input_revision||1)+' 版'+(j.pending_input_revision?' · 第 '+j.pending_input_revision+' 版等待执行':'');
 $('taskTiming').textContent=PrismTiming.text(j).replace(/^实际执行：/,'');
 const message=j.error_code?(j.error_code==='comfy_execution_timeout'?'等待 ComfyUI 超时，原任务可能仍在运行。可点击“重试本任务”查询并回收结果。':'生成失败：'+j.error_code):PrismTiming.waitText(j);
 $('taskNotice').hidden=!message;$('taskNotice').textContent=message;
 if($('taskIdValue').value!==j.id){$('taskIdValue').value=j.id;clearTimeout(copyFeedbackTimer);$('copyFeedback').textContent='';$('copyTaskId').textContent='复制编号';}
 $('copyTaskId').disabled=false;
}
$('taskIdValue').onclick=()=>{if($('taskIdValue').value)$('taskIdValue').select();};
$('copyTaskId').onclick=async()=>{
 const input=$('taskIdValue'),id=input.value;if(!id)return;
 clearTimeout(copyFeedbackTimer);let copied=false;
 if(window.isSecureContext&&navigator.clipboard){try{await navigator.clipboard.writeText(id);copied=true;}catch{}}
 if(!copied){input.focus();input.select();try{copied=document.execCommand('copy');}catch{}}
 if(input.value!==id)return;
 $('copyTaskId').textContent=copied?'已复制':'复制编号';
 $('copyFeedback').textContent=copied?'编号已复制':'已选中编号，请按 Ctrl / ⌘ + C 复制';
 copyFeedbackTimer=setTimeout(()=>{$('copyTaskId').textContent='复制编号';$('copyFeedback').textContent='';},3000);
};
// Bind the exact result to its immutable input version; never put credentials in the URL.
function detectionLink(jobId, revision, mediaId){
 const query=new URLSearchParams({source_job_id:jobId,input_revision:String(revision),video_media_id:mediaId});
 const link=node('a','去做人物一致性检测');link.href='/tools/identity-detection?'+query;return link;
}
async function select(id){const seq=++detailSeq,j=await json('/v1/jobs/'+encodeURIComponent(id));if(seq!==detailSeq)return;if(j.type!=='video_generation'||j.request?.engine!=='standalone'||j.request?.mode!==mode)throw Error('不是本工具的独立 H3 任务。');const previous=current;current=j;put('job',j.id);$('restore').disabled=busy;$('retry').disabled=busy||j.status!=='failed';renderTaskSummary(j);if($('inputVersions').open)loadVersions().catch(e=>status(e.message,true));$('snapshot').textContent=JSON.stringify({input_revision:j.input_revision||1,execution_timing:j.execution_timing,input:j.request,prompt:j.effective_prompt,references:j.reference_snapshot,workflow:j.workflow_snapshot,model:j.requested_model},null,2);for(const b of $('history').querySelectorAll('button'))b.setAttribute('aria-current',String(b.dataset.id===j.id));if(previous?.id===j.id&&JSON.stringify(previous.result)===JSON.stringify(j.result)&&(!j.result?.artifacts?.length||videoUrl))return;$('results').replaceChildren();if(videoUrl)URL.revokeObjectURL(videoUrl);videoUrl=null;const a=j.result?.artifacts?.[0];if(!a){$('results').append(node('p',j.status==='cancelled'?'任务已取消并归档，不会继续执行。':j.status==='failed'?'生成失败。点击“重试本任务”按原输入重试，保留任务编号和顺序；修改输入请使用“恢复原输入”后新建任务。':'任务在后台执行，此处自动更新。'));return;}const blob=await(await api('/v1/media/'+a.id+'/download')).blob();if(seq!==detailSeq)return;videoUrl=URL.createObjectURL(blob);const v=node('video');v.controls=true;v.preload='metadata';v.src=videoUrl;const link=node('a','下载原视频');link.href=videoUrl;link.download=a.id+'.mp4';$('results').append(v,node('p',(mode==='fl2va'?Number(Number(a.duration_seconds).toFixed(4)):Number(a.duration_seconds).toFixed(2))+' 秒 · '+a.width+'×'+a.height+' · '+(mode==='fl2va'?j.result.fps+' fps · '+j.result.frame_count+' 帧 · ':'')+(a.has_audio?'含音轨':'无音轨')),link);if(mode==='ref2va'&&j.status==='succeeded'){const detect=detectionLink(j.id,j.input_revision||1,a.id);$('results').append(document.createTextNode(' · '),detect);}}
$('imageForm').onsubmit=e=>{e.preventDefault();locked(async()=>{const p=payload(),fingerprint=await PrismRequests.fingerprint(JSON.stringify(p));if(!pending||pending.fingerprint!==fingerprint){pending={fingerprint,key:PrismRequests.createRequestId()};put('pending',JSON.stringify(pending));}status('正在提交视频任务…');const j=await json(endpoint,{method:'POST',headers:{'Idempotency-Key':pending.key},body:JSON.stringify(p)});pending=null;put('pending',null);put('job',j.id);updateTarget=null;showEditNotice();status('任务已保存并进入 GPU 队列，可离开页面。');await select(j.id);offset=0;await history();});};
$('retry').onclick=()=>locked(async()=>{if(!current||current.status!=='failed')return;const id=current.id,k='retry.'+id;let key=get(k);if(!key){key=PrismRequests.createRequestId();put(k,key);}status('正在核对原执行并重试…');const j=await json('/v1/jobs/'+id+'/retry-video',{method:'POST',headers:{'Idempotency-Key':key}});put(k,null);await select(id);await history();status(j.retry_mode==='recover'?'已恢复原任务查询与结果回收，不重复生成；编号和顺序不变。':'已按原输入重新排队，编号与原顺序保留。');});
$('restore').onclick=()=>locked(async()=>{if(!current)return;const r=current.request;for(const [id,key]of [['name','name'],['prompt','prompt'],['duration','duration_seconds'],['width','width'],['height','height'],['seed','seed'],['steps','steps'],['precision','ref_image_size']])$(id).value=r[key];$('audio').value=String(r.generate_audio);refs=[];
 if(mode==='fl2va'){
  $('fps').value=r.output_fps??24;
  for(const [id,role] of [[r.first_frame_media_id,'first'],[r.last_frame_media_id,'last']]){
   if(id)refs.push({...current.reference_snapshot?.find(x=>x.id===id),id,kind:'image',role});
  }
 }
 else{refs.push(...r.reference_media_ids.map(id=>({id,kind:'image'})),...r.video_references.map(v=>({id:v.media_id,kind:'video',use_audio:v.use_audio,has_audio:current.reference_snapshot?.find(x=>x.id===v.media_id)?.has_audio})),...r.reference_audio_media_ids.map(id=>({id,kind:'audio'})));}
 await renderReferences();frameHint();updateTarget={id:current.id,revision:current.input_revision||1,name:r.name||labels[mode]};showEditNotice();status('已恢复本版输入；可更新原任务或新建任务。');});
function showEditNotice(){$('editNotice').hidden=!updateTarget;$('updateTask').disabled=busy||!updateTarget;if(updateTarget)$('editText').textContent='正在编辑：'+updateTarget.name+' · 输入第 '+updateTarget.revision+' 版；更新保留原任务编号和顺序。';}
$('cancelEdit').onclick=()=>{updateTarget=null;showEditNotice();status('已退出更新模式，表单内容仍可新建任务。');};
$('updateTask').onclick=()=>{if(!$('imageForm').reportValidity())return;locked(async()=>{if(!updateTarget)throw Error('请先选择历史任务并恢复原输入。');const target={...updateTarget},p=payload(),fingerprint=await PrismRequests.fingerprint(JSON.stringify({target,p})),keyName='update.'+target.id;let pending;try{pending=JSON.parse(get(keyName));}catch{}if(!pending||pending.fingerprint!==fingerprint){pending={fingerprint,key:PrismRequests.createRequestId()};put(keyName,JSON.stringify(pending));}status('正在保存输入新版本…');const j=await json(endpoint+'/'+target.id+'/update',{method:'POST',headers:{'Idempotency-Key':pending.key,'X-Input-Revision':String(target.revision)},body:JSON.stringify(p)});put(keyName,null);updateTarget={...target,revision:j.input_revision||1};showEditNotice();await select(j.id);await history();status(j.pending_input_revision?'第 '+j.pending_input_revision+' 版已保存，等待当前执行结束后运行；暂缓和全局暂停状态保留。':'已更新并按原顺序重新排队；任务编号不变，旧版结果保留。');if($('inputVersions').open)await loadVersions();});};
async function loadVersions(){if(!current)return;const id=current.id,sequence=++versionSequence;const d=await json(endpoint+'/'+id+'/versions');if(sequence!==versionSequence||current?.id!==id)return;$('versionList').replaceChildren();for(const v of d.items){const box=node('article'),label=v.pending?'等待执行':v.current?'当前版本':v.state==='superseded'?'已被后续更新替代':'历史版本';box.append(node('strong','第 '+v.version+' 版 · '+label),node('small',new Date(v.created_at).toLocaleString('zh-CN',{hour12:false})));if(v.execution_timing)box.append(node('p',PrismTiming.text(v)));const details=node('details');details.append(node('summary','查看本版输入'),node('pre',JSON.stringify(v.request,null,2)));box.append(details);if(v.result?.artifacts?.length){const view=node('button','查看本版视频');view.onclick=()=>openVersion(v).catch(e=>status(e.message,true));box.append(view);}$('versionList').append(box);}}
$('inputVersions').ontoggle=()=>{if($('inputVersions').open)loadVersions().catch(e=>status(e.message,true));};
async function openVersion(v){const sourceJobId=current.id;for(const u of versionUrls)URL.revokeObjectURL(u);versionUrls=[];$('versionTitle').textContent='输入第 '+v.version+' 版的生成结果';$('versionOutput').replaceChildren(node('p','正在读取视频…'));$('versionDialog').showModal();const a=v.result.artifacts[0],blob=await(await api('/v1/media/'+a.id+'/download')).blob();if(!$('versionDialog').open)return;const url=URL.createObjectURL(blob);versionUrls.push(url);const video=node('video');video.controls=true;video.src=url;const link=node('a','下载该版视频');link.href=url;link.download=a.id+'.mp4';$('versionOutput').replaceChildren(video,link);if(mode==='ref2va')$('versionOutput').append(detectionLink(sourceJobId,v.version,a.id));}
$('closeVersion').onclick=()=>$('versionDialog').close();$('versionDialog').addEventListener('close',()=>{for(const u of versionUrls)URL.revokeObjectURL(u);versionUrls=[];$('versionOutput').replaceChildren();});
$('random').onclick=()=>$('seed').value=PrismRequests.randomSeed();
function fl2vaTiming(){
 const fps=$('fps').valueAsNumber, product=$('duration').valueAsNumber*fps;
 const frames=Math.round(product+Number.EPSILON*Math.max(1,product));
 return {fps,frames};
}
function aligned(){
 const target=fl2vaTiming();
 const n=Math.max(5,mode==='fl2va'?Math.floor((48*target.frames+target.fps)/(2*target.fps)):
  Math.round(Number($('duration').value)*24));
 return n+(5-n%17+17)%17;
}
function frameHint(){
 if(mode!=='fl2va'){
  $('frameHint').textContent='24 fps · 对齐后 '+aligned()+' 帧 · 预计 '+(aligned()/24).toFixed(2)+' 秒';
  return;
 }
 const {fps,frames}=fl2vaTiming(), minimum=refs.some(r=>r.role==='last')?2:1;
 $('frameHint').textContent=!$('duration').validity.valid||!$('fps').validity.valid?'请输入有效的时长和帧率。':
  frames<minimum?'目标时长不足以容纳 '+minimum+' 帧。':
  '输出 '+frames+' 帧 · '+fps+' fps · '+Number((frames/fps).toFixed(4))+' 秒｜H3 生成 '+aligned()+' 帧';
}
if(mode==='fl2va'){
 $('duration').min='0.04';$('duration').step='any';
 $('fpsLabel').hidden=false;$('fps').disabled=false;
 for(const key of ['width','height']){
  const field=$(key);field.value='';field.required=false;field.min='2';field.max='4096';field.step='1';
 }
 $('samplingHint').textContent='H3 按 24 fps 和 17k+5 帧生成，成片按目标帧率和整帧时长输出。低于 4 秒属于短片测试范围。';
 updateSizeHint();
}
$('duration').oninput=frameHint;$('fps').oninput=frameHint;frameHint();
$('modeTitle').textContent=labels[mode];document.title=labels[mode]+' · LumenX Prism';$('frameInputs').hidden=mode!=='fl2va';$('referenceInputs').hidden=mode!=='ref2va';$('precisionLabel').hidden=mode!=='ref2va';
$('promptHelp').textContent=mode==='ref2va'?'六段结构：subject_definitions、summary、retention_analysis、detailed_description、overall_soundscape、non_diegetic_music。图片为 <Picture N>、视频为 <Video N>；启用的视频原声先占用 <Audio N> 编号，再编号独立音频。':'三段结构：integrated_multimodal_description、overall_soundscape、non_diegetic_music。FL2VA 在开头说明首帧在 0 秒、尾帧在结束时的对应关系。';
$('workflowHelp').textContent='入口：'+(mode==='ref2va'?'MiniMaxH3ReferenceToVideo':'MiniMaxH3ImageToVideo')+'；权重：'+(mode==='fl2va'?'FL2VA 专用':'Ref2VA')+'；模板：h3-'+mode+'-standalone-v1.json';
for(const a of document.querySelectorAll('nav a'))if(a.getAttribute('href')===location.pathname)a.setAttribute('aria-current','page');
$('example').onclick=()=>{const duration=(aligned()/24).toFixed(2);if(mode==='ref2va'){if(!refs.length){status('请先上传参考素材，再生成与当前编号对应的示例。',true);return;}let image=0,video=0,audio=0;const definitions=[];for(const r of orderedRefs()){if(r.kind==='image')definitions.push('<Picture '+(++image)+'> provides the visual identity, palette and composition.');else if(r.kind==='video'){const label='<Video '+(++video)+'>';definitions.push(label+' provides the motion and scene structure.');if(r.use_audio)definitions.push('<Audio '+(++audio)+'> is the soundtrack of '+label+'.');}else definitions.push('<Audio '+(++audio)+'> provides a soft sound character reference.');}const visual=image?'<Picture 1>':video?'<Video 1>':null;$('prompt').value='subject_definitions:\n'+definitions.join('\n')+'\nsummary:\nA continuous '+duration+'-second shot.\nretention_analysis:\n'+(visual?'Preserve the visual palette, composition and subject identity from '+visual+'.':'Visuals follow the text below; retain only the supplied audio character.')+'\ndetailed_description:\n[Shot 1] '+(visual?'Maintain the referenced composition. The visible subject moves gently while the camera slowly pushes in.':'A glass sphere rolls slowly across a wooden desk in warm afternoon light. Static close-up.')+'\noverall_soundscape:\nAudio: '+(audio?'use the sound character of <Audio 1>, quiet natural ambience, no new dialogue.':'quiet natural ambience, no dialogue.')+'\nnon_diegetic_music:\nN/A';}else{$('prompt').value=(mode==='fl2va'?(refs.some(r=>r.role==='last')?'How the reference pictures align with the target video — Picture 1 (from Shot 1) aligns with the 0.00-second mark; Picture 2 (from Shot 1) aligns with the '+duration+'-second mark.':'For the target video, at 0.00 seconds, <Picture 1> (from [Shot 1]) is fully referenced.')+'\n\n':'')+'integrated_multimodal_description:\n[Shot 1] Cinematic medium shot. '+(mode==='fl2va'?'Preserve the first frame composition and identity. The subject moves slowly and continuously'+(refs.some(r=>r.role==='last')?', approaching the final reference frame by the end.':'.'):'A small astronaut cat floats gently inside a glass capsule in space. The camera slowly pushes in.')+'\n\noverall_soundscape:\nAudio: quiet natural ambience, no dialogue.\n\nnon_diegetic_music:\nN/A';}};
$('refresh').onclick=()=>locked(async()=>{await history();if(current)await select(current.id);status('历史与任务状态已更新。');});$('filter').onchange=()=>locked(async()=>{offset=0;await history();});$('prev').onclick=()=>locked(async()=>{offset=Math.max(0,offset-12);await history();});$('next').onclick=()=>locked(async()=>{offset+=12;await history();});
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();$('imageForm').requestSubmit();}});
locked(async()=>{await history();const id=get('job');if(id)await select(id);});setInterval(async()=>{if(busy||polling||document.hidden)return;polling=true;try{if(current&&['queued','running'].includes(current.status))await select(current.id);await history();}catch(e){status('状态更新失败：'+e.message,true);}finally{polling=false;}},5000);
window.addEventListener('pagehide',()=>{for(const u of previewUrls)URL.revokeObjectURL(u);if(videoUrl)URL.revokeObjectURL(videoUrl);});
})();
