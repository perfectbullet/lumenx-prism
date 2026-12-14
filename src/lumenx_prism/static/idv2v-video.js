'use strict';
(()=>{
 const $=id=>document.getElementById(id),labels={queued:'等待执行',running:'执行中',succeeded:'已完成',failed:'失败',cancelled:'已取消'};
 let plan=null,profiles=[],boxes=[],preparation=null,preparations=[],active=null,activeStatus=null,busy=false,offset=0,urls=[],detailUrls=[],frameImage=new Image(),frameSourceId=null,drawStart=null,draft=null,loaded=false;
 let controlReviewDirty=false,controlReviewId=null;
 let keys={};try{keys=JSON.parse(sessionStorage.getItem('prism.idv2v.keys')||'{}');$('token').value=sessionStorage.getItem('prism.images.serviceToken')||'';}catch{}
 const node=(tag,text='')=>{const e=document.createElement(tag);e.textContent=text;return e;};
 function status(t){$('status').textContent=t;}
 async function api(path,options={}){const headers={...options.headers};if(!(options.body instanceof FormData))headers['Content-Type']='application/json';if($('token').value.trim())headers.Authorization='Bearer '+$('token').value.trim();const r=await fetch(path,{...options,headers,cache:'no-store'});if(!r.ok){let d;try{d=await r.json();}catch{}throw Error(d?.detail?.code||JSON.stringify(d?.detail)||'HTTP '+r.status);}return r;}
 let current=null,restoredContext=null;
 const json=async(path,options)=>(await api(path,options)).json();
 async function action(fn){if(busy)return;busy=true;for(const id of ['generate','prepare','refresh','refreshTasks','mark','loadIds','restore'])$(id).disabled=true;try{await fn();}catch(e){status(e.message);}finally{busy=false;for(const id of ['prepare','refresh','refreshTasks','mark','loadIds'])$(id).disabled=false;update();$('restore').disabled=!current;}}
 async function submit(part,payload){const signature=JSON.stringify(payload);if(keys[part]?.signature!==signature)keys[part]={signature,key:'idv2v-'+Date.now()+'-'+Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')};try{sessionStorage.setItem('prism.idv2v.keys',JSON.stringify(keys));}catch{}return json('/v1/idv2v/'+part,{method:'POST',headers:{'Idempotency-Key':keys[part].key},body:signature});}
 const frameDownloads={firstPreview:$('downloadSourceFrame'),referencePreview:$('downloadReferenceFrame')};
 const imageExtensions={'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'};
 async function loadMedia(id,el,store=urls){
  const response=await api('/v1/media/'+encodeURIComponent(id)+'/download');
  const blob=await response.blob();
  const url=URL.createObjectURL(blob);
  store.push(url);
  el.src=url;
  el.hidden=false;
  const link=frameDownloads[el.id];
  if(link){
   link.href=url;
   link.download=link.dataset.downloadStem+(imageExtensions[blob.type]||'');
   link.hidden=false;
  }
  return url;
 }
 function hidePreview(id){
  $(id).hidden=true;
  const link=frameDownloads[id];
  if(link){
   link.hidden=true;
   link.removeAttribute('href');
  }
 }
 function clearUrls(store){for(const u of store)URL.revokeObjectURL(u);store.length=0;}
 function invalidate(){preparation=null;controlReviewDirty=false;controlReviewId=null;$('controlReview').hidden=true;$('controlPreview').hidden=true;$('controlStatus').textContent='输入或人物框已变更，请重新准备控制。';update();}
 function update(){const automatic=$('controlMode').value!=='sam2_box';$('mark').hidden=automatic;$('boxCount').hidden=automatic;$('autoSettings').hidden=$('controlMode').value!=='sam2_auto';$('controlHelp').textContent=$('controlMode').value==='sam3_person'?'通过ComfyUI SAM3按person自动检测首帧人物并跟踪；自动继续不要求人工确认，预览用于事后定位问题。':automatic?'SAM2.1 逐帧分割，按面积选取前几块区域，再清理并合并。不是语义识别人，可能混入背景；请先检查控制预览，必要时改用手动框选。':'在起始帧逐人框选，SAM2.1 跟踪指定人物。';$('prepare').textContent=automatic?'自动准备控制预览':'准备人物控制';$('boxCount').textContent='已标记 '+boxes.length+' 人';$('dialogCount').textContent=boxes.length+' / 8 人';$('generate').disabled=busy||preparation?.status!=='succeeded'||!matches(preparation);}
 function prepPayload(){return {model_config_id:$('profile').value,source_video_media_id:$('sourceId').value.trim(),preset:$('preset').value,target_fps:Number($('fps').value),...($('controlMode').value==='sam3_person'?{control_mode:'sam3_person'}:$('controlMode').value==='sam2_auto'?{control_mode:'sam2_auto',min_area_ratio:Number($('minArea').value),max_area_ratio:Number($('maxArea').value),top_n:Number($('topN').value)}:{boxes})};}
 function matches(row){const a=prepPayload(),b=row.request;return a.model_config_id===b.model_config_id&&a.source_video_media_id===b.source_video_media_id&&a.preset===b.preset&&a.target_fps===b.target_fps&&(a.control_mode||'sam2_box')===(b.control_mode||'sam2_box')&&((a.control_mode==='sam2_auto')?['min_area_ratio','max_area_ratio','top_n'].every(k=>a[k]===b[k]):(a.control_mode==='sam3_person'||JSON.stringify(a.boxes)===JSON.stringify(b.boxes)));}
 function syncControlModes(historyMode){
  const select=$('controlMode');
  const supported=profiles.find(profile=>profile.id===$('profile').value)?.control_modes;
  for(const option of select.options){
   option.disabled=Boolean(supported&&!supported.includes(option.value));
   option.hidden=option.disabled&&option.value!==historyMode;
  }
  if(historyMode)select.value=historyMode;
  else if(supported?.length&&!supported.includes(select.value))select.value=supported[0];
 }
 function restoreControl(r){const q=r.request;boxes=(q.boxes||[]).map(b=>({...b}));syncControlModes(q.control_mode||'sam2_box');$('minArea').value=q.min_area_ratio??.005;$('maxArea').value=q.max_area_ratio??.95;$('topN').value=q.top_n??5;}
 async function controls(){if(!$('sourceId').value)return;const d=await json('/v1/idv2v/preparations?source_video_media_id='+encodeURIComponent($('sourceId').value));preparations=d.items;$('preparations').replaceChildren(new Option('选择已有控制（更换人物框需重新准备）',''),...d.items.map(r=>new Option((labels[r.status]||r.status)+' · '+r.request.preset+' · '+r.request.target_fps+'fps · '+(r.request.control_mode==='sam3_person'?'SAM3 人物检测':r.request.control_mode==='sam2_auto'?'SAM2.1 区域筛选':'SAM2.1 · '+(r.request.boxes||[]).length+' 个人物框')+' · '+({accepted:'预览合格',rejected:'预览不合格',pending_review:'预览待检查'}[r.control_quality_status||'pending_review'])+' · '+r.id.slice(0,8),r.id)));}
 async function showPreparation(row){preparation=row;
  if(row.status!=='succeeded'){
   const video=$('controlPreview');video.pause();video.removeAttribute('src');video.load();video.hidden=true;delete video.dataset.mediaId;
  }
  $('controlReview').hidden=row.status!=='succeeded';
  if(row.status==='succeeded'&&(controlReviewId!==row.id||!controlReviewDirty)){
   $('controlQuality').value=row.control_quality_status||'pending_review';$('controlNotes').value=row.control_review_notes||'';
   $('controlReviewStatus').textContent=({accepted:'预览已确认合格，可以生成视频。',rejected:'预览不合格，请调整自动参数或准备新的控制。',pending_review:'可直接继续生成；控制和最终结果保留供人工预览定位问题，不自动标为验收通过。'})[row.control_quality_status||'pending_review'];
   controlReviewId=row.id;controlReviewDirty=false;
  }
const s=row.source_spec;$('controlStatus').textContent=(labels[row.status]||row.status)+' · '+row.phase+(s?' · '+s.frame_count+'有效帧 · '+s.fps+' · '+s.width+'×'+s.height:'')+(row.error_code?' · '+row.error_code:'')+(row.waiting_reason&&['queued','running'].includes(row.status)?' · '+row.waiting_reason:'');if(row.status==='succeeded'){const a=row.result.artifacts.find(a=>a.role==='control_preview');if(a)$('controlPreview').hidden=false;if(a&&$('controlPreview').dataset.mediaId!==a.id){await loadMedia(a.id,$('controlPreview'));$('controlPreview').dataset.mediaId=a.id;}$('controlStatus').append(node('p',row.request.control_mode==='sam2_auto'?'选中区域为原色、其余为灰色。自动筛选可能包括背景，请确认人物完整且无明显误选后再生成。':'人物为原始RGB、背景为灰色。请观看有无人物漏选或跟踪丢失，再开始生成。'));}if(row.error_context?.message)$('controlStatus').append(node('p',row.error_context.message));if(row.retryable){const b=node('button','查回原控制执行');b.onclick=()=>action(async()=>{await json('/v1/idv2v/preparations/'+row.id+'/recover',{method:'POST'});await showPreparation(await json('/v1/idv2v/preparations/'+row.id));});$('controlStatus').append(b);}update();}
 async function sourceFrame(){const sourceId=$('sourceId').value.trim();const r=await json('/v1/video-frames/extract',{method:'POST',body:JSON.stringify({video_media_id:sourceId,frame_index:0})});await loadMedia(r.id,$('firstPreview'));frameImage.src=$('firstPreview').src;await frameImage.decode();frameSourceId=sourceId;}
 async function upload(kind,file){const f=new FormData();f.append('file',file);return json(kind==='video'?'/v1/video-frames/media':'/v1/media',{method:'POST',body:f});}
 async function loadInputs(){for(const id of ['sourcePreview','firstPreview','referencePreview'])hidePreview(id);clearUrls(urls);if($('sourceId').value){await loadMedia($('sourceId').value.trim(),$('sourcePreview'));if(plan?.source_frame){await loadMedia(plan.source_frame.id,$('firstPreview'));frameImage.src=$('firstPreview').src;await frameImage.decode();frameSourceId=plan.source_video.id;}else await sourceFrame();await controls();}if($('referenceId').value)await loadMedia($('referenceId').value.trim(),$('referencePreview'));}
 $('source').onchange=()=>action(async()=>{const file=$('source').files[0];if(!file)return;const r=await upload('video',file);plan=null;restoredContext=null;boxes=[];$('sourceId').value=r.id;$('planInfo').textContent='独立上传任务';$('source').value='';invalidate();await loadInputs();});
 $('reference').onchange=()=>action(async()=>{const file=$('reference').files[0];if(!file)return;const r=await upload('image',file);plan=null;restoredContext=null;$('planInfo').textContent='已更换首帧：作为独立任务生成';$('referenceId').value=r.id;$('reference').value='';await loadMedia(r.id,$('referencePreview'));});
 $('loadIds').onclick=()=>action(async()=>{plan=null;restoredContext=null;boxes=[];invalidate();await loadInputs();});
 for(const id of ['sourceId','referenceId'])$(id).onchange=()=>{plan=null;restoredContext=null;if(id==='sourceId'){boxes=[];frameSourceId=null;hidePreview('firstPreview');hidePreview('sourcePreview');invalidate();}else hidePreview('referencePreview');};
 for(const id of ['preset','fps','profile','controlMode','minArea','maxArea','topN'])$(id).onchange=()=>{if(id==='profile'){const p=profiles.find(p=>p.id===$('profile').value);syncControlModes();if(p)for(const k of ['steps','cfg','shift'])$(k).value=p.parameters[k];}invalidate();};
 $('compareFrames').addEventListener('click', async event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  const source = $('firstPreview');
  const reference = $('referencePreview');
  if (busy || source.hidden || reference.hidden || !source.naturalWidth || !reference.naturalWidth) return;
  event.preventDefault();
  const page = new URL(event.currentTarget.href);
  const popup = window.open('about:blank', '_blank');
  if (!popup) {
   status('浏览器拦截了对比页，请允许打开新标签页。');
   return;
  }
  popup.opener = null;
  const params = new URLSearchParams({source: source.src, reference: reference.src});
  const prepared = preparation?.status === 'succeeded' && matches(preparation) ? preparation : null;
  const frame = prepared?.result?.artifacts?.find(item => item.role === 'normalized_first_frame');
  if (frame && prepared.source_spec?.geometry) {
   try {
    const result = await api('/v1/media/' + encodeURIComponent(frame.id) + '/download');
    const url = URL.createObjectURL(await result.blob());
    urls.push(url);
    params.set('source', url);
    params.set('geometry', JSON.stringify(prepared.source_spec.geometry));
   } catch (error) {
    status('读取规范化首帧失败，已打开原片预览对比：' + error.message);
   }
  }
  page.hash = params.toString();
  popup.location.replace(page.href);
 });
 function redraw(){const c=$('boxCanvas'),ctx=c.getContext('2d');ctx.drawImage(frameImage,0,0,c.width,c.height);[...boxes,...(draft?[draft]:[])].forEach((b,i)=>{ctx.strokeStyle='#5bffb2';ctx.lineWidth=Math.max(2,c.width/350);ctx.strokeRect(b.x1*c.width,b.y1*c.height,(b.x2-b.x1)*c.width,(b.y2-b.y1)*c.height);ctx.font=Math.max(16,c.width/40)+'px sans-serif';ctx.fillStyle='#5bffb2';ctx.fillText(String(i+1),b.x1*c.width+4,b.y1*c.height+Math.max(20,c.width/35));});update();}
 $('mark').onclick=()=>action(async()=>{if($('controlMode').value!=='sam2_box'){$('controlMode').value='sam2_box';invalidate();}if(frameSourceId!==$('sourceId').value.trim()||!frameImage.complete||!frameImage.naturalWidth){if(!$('sourceId').value)throw Error('请先上传原视频。');await sourceFrame();}const c=$('boxCanvas');c.width=frameImage.naturalWidth;c.height=frameImage.naturalHeight;$('boxDialog').showModal();redraw();});
 PrismImageViewer.mount();$('closeBoxes').onclick=()=>$('boxDialog').close();
 const point=e=>{const r=$('boxCanvas').getBoundingClientRect();return {x:Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),y:Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))};};
 $('boxCanvas').onpointerdown=e=>{if(boxes.length>=8)return;drawStart=point(e);$('boxCanvas').setPointerCapture(e.pointerId);};
 $('boxCanvas').onpointermove=e=>{if(!drawStart)return;const p=point(e);draft={x1:Math.min(drawStart.x,p.x),y1:Math.min(drawStart.y,p.y),x2:Math.max(drawStart.x,p.x),y2:Math.max(drawStart.y,p.y)};redraw();};
 $('boxCanvas').onpointerup=e=>{if(!drawStart)return;const p=point(e),b={x1:Math.min(drawStart.x,p.x),y1:Math.min(drawStart.y,p.y),x2:Math.max(drawStart.x,p.x),y2:Math.max(drawStart.y,p.y)};drawStart=null;draft=null;if(b.x2-b.x1>=.005&&b.y2-b.y1>=.005){boxes.push(b);invalidate();}redraw();};
 $('boxCanvas').onpointercancel=()=>{drawStart=null;draft=null;redraw();};
 $('undoBox').onclick=()=>{boxes.pop();invalidate();redraw();};$('clearBoxes').onclick=()=>{boxes=[];invalidate();redraw();};
 $('prepare').onclick=()=>action(async()=>{if($('controlMode').value==='sam2_box'&&!boxes.length)throw Error('请先在原片起始帧框选人物。');if(!$('profile').value||!$('sourceId').value)throw Error('请提供配置和原视频。');if($('controlMode').selectedOptions[0]?.disabled)throw Error('请选择当前配置支持的控制准备方式。');const row=await submit('preparations',prepPayload());await showPreparation(row);await controls();status('控制准备已入队，关闭页面不影响执行。');});
 $('reuse').onclick=()=>action(async()=>{const r=preparations.find(r=>r.id===$('preparations').value);if(!r)return;$('profile').value=r.request.model_config_id;$('preset').value=r.request.preset;$('fps').value=r.request.target_fps;restoreControl(r);await showPreparation(r);status('已载入该控制的准备方式和规格；请检查控制预览。');});
 $('controlQuality').onchange=$('controlNotes').oninput=()=>{controlReviewDirty=true;$('controlReviewStatus').textContent='预览结论有未保存修改。';};
 $('saveControlReview').onclick=()=>action(async()=>{
  if(!preparation||preparation.status!=='succeeded')throw Error('控制准备完成后才能检查预览。');
  const id=preparation.id,row=await json('/v1/idv2v/preparations/'+id+'/review',{method:'PUT',body:JSON.stringify({quality_status:$('controlQuality').value,notes:$('controlNotes').value})});
  if(preparation?.id===id){controlReviewDirty=false;await showPreparation(row);}await controls();status('控制预览结论已保存。');
 });
 $('generate').onclick=()=>action(async()=>{if(!preparation||preparation.status!=='succeeded'||!matches(preparation))throw Error('请先准备技术成功且与当前输入匹配的控制预览。');if(!$('referenceId').value)throw Error('请提供风格首帧。');const payload={name:$('name').value,model_config_id:$('profile').value,source_video_media_id:$('sourceId').value.trim(),stylized_first_frame_media_id:$('referenceId').value.trim(),preparation_id:preparation.id,prompt:$('prompt').value,negative_prompt:$('negative').value,seed:Number($('seed').value),audio_mode:$('audio').value,overrides:{steps:Number($('steps').value),cfg:Number($('cfg').value),shift:Number($('shift').value)}};if(restoredContext)payload.context={...restoredContext};else if(plan)payload.context={case_id:plan.case_id,style_plan_id:plan.id,plan_revision:plan.revision};const row=await submit('jobs',payload);offset=0;await list();await open(row.id);status('已开始后台生成。');});
 let historySeq=0;
 const history=PrismTaskHistory.mount({key:'prism.idv2v.history',api:json,scope:()=>plan?{style_plan_id:plan.id}:{},onChange:async()=>{offset=0;await list();},onPage:async target=>{await list(target);},onDelete:ids=>{if(ids.includes(active)){active=null;activeStatus=null;current=null;clearUrls(detailUrls);$('detail').replaceChildren();$('restore').disabled=true;}}});
 async function list(target=offset){const requestSeq=++historySeq;const d=await json('/v1/idv2v/jobs?'+history.query()+'&limit='+history.pageSize+'&offset='+target);if(requestSeq!==historySeq)return;if(target>0&&!d.items.length){const last=Math.max(0,(Math.ceil(d.total/history.pageSize)-1)*history.pageSize);if(last<target)return list(last);}offset=target;history.summary(d,offset);$('jobs').replaceChildren();$('jobs').scrollTop=0;if(!d.items.length)$('jobs').append(node('p','没有匹配的任务'));for(const row of d.items){const item=node('article');item.className='job'+(row.id===active?' job-selected':'');const title=node('strong',row.request.name);title.title=row.request.name;item.append(title);const caption=node('p',(labels[row.status]||row.status)+' · '+history.caption(row));caption.className='history-caption';caption.title=caption.textContent;item.append(caption);const b=node('button','查看／评审');b.onclick=()=>action(()=>open(row.id));item.append(b);$('jobs').append(item);}}
 async function open(id){const row=await json('/v1/idv2v/jobs/'+id);active=id;activeStatus=row.status;current=row;$('restore').disabled=busy;clearUrls(detailUrls);const d=$('detail');d.replaceChildren(node('h3',row.request.name),node('p',(labels[row.status]||row.status)+' · '+row.phase),node('small',row.id));if(row.waiting_reason)d.append(node('p','等待：'+row.waiting_reason));if(row.error_code)d.append(node('p','错误：'+row.error_code));if(row.error_context)d.append(node('pre',JSON.stringify(row.error_context,null,2)));const ms=row.execution_timing?.duration_ms;d.append(node('p','ComfyUI执行：'+(ms==null?'待采集':(ms/1000).toFixed(1)+'秒')+' · 任务总耗时：'+(row.duration_ms==null?'执行中':(row.duration_ms/1000).toFixed(1)+'秒')));const usage=row.resource_usage;d.append(node('p','整卡显存观察最高值：'+(usage?.observed_gpu_used_peak_bytes==null?'未采集':(usage.observed_gpu_used_peak_bytes/1024**3).toFixed(2)+' GiB')+' · '+(usage?.samples||0)+'次轮询（非精确进程峰值）'));const details=node('details');details.append(node('summary','实际输入、参数与窗口'),node('pre',JSON.stringify({input:row.request,parameters:row.effective_parameters,source:row.source_spec,windows:row.windows?.map(w=>({index:w.index,state:w.state,source_start:w.source_start,valid_frames:w.valid_frames,model_frames:w.model_frames,prompt_id:w.prompt_id}))},null,2)));d.append(details);if(row.retryable){const b=node('button','查回已有执行／补下载');b.onclick=()=>action(async()=>{await json('/v1/idv2v/jobs/'+id+'/recover',{method:'POST'});await open(id);});d.append(b);}const grid=node('div');grid.className='task-artifacts';d.append(grid);for(const a of row.result?.artifacts||[]){const f=node('figure');if(a.role==='comparison_video')f.className='comparison-media';f.append(node('h4',({generated_video:'生成视频',comparison_video:'左原片／右生成',report:'技术报告'})[a.role]||a.role));const r=await api('/v1/media/'+a.id+'/download'),url=URL.createObjectURL(await r.blob());detailUrls.push(url);if(a.kind==='video'){const v=node('video');v.controls=true;v.src=url;f.append(v);}const link=node('a','下载');link.href=url;link.download=a.role+(a.kind==='video'?'.mp4':'.json');f.append(link);grid.append(f);}if(row.status==='succeeded'){const s=node('select');for(const [value,name] of [['pending_review','待评审'],['accepted','效果通过'],['rejected','效果不通过']])s.add(new Option(name,value,value===row.quality_status,value===row.quality_status));const notes=node('textarea');notes.value=row.review_notes||'';notes.placeholder='画风／嘴型／动作／背景；问题时间点';const b=node('button','保存效果评审');b.onclick=()=>action(async()=>{await json('/v1/idv2v/jobs/'+id+'/review',{method:'PUT',body:JSON.stringify({quality_status:s.value,notes:notes.value})});offset=0;await list();status('效果评审已保存。');});d.append(s,notes,b);}}
 $('restore').onclick=()=>action(async()=>{
  if(!current)return;
  const row=current,r=row.request,control=await json('/v1/idv2v/preparations/'+r.preparation_id);
  plan=null;restoredContext=r.context?{...r.context}:null;
  invalidate();
  if(!profiles.some(p=>p.id===r.model_config_id))$('profile').add(new Option('历史配置（当前不可用）',r.model_config_id));
  for(const [id,key] of [['name','name'],['profile','model_config_id'],['sourceId','source_video_media_id'],['referenceId','stylized_first_frame_media_id'],['prompt','prompt'],['negative','negative_prompt'],['seed','seed'],['audio','audio_mode']])$(id).value=r[key]??'';
  $('preset').value=control.request.preset;$('fps').value=control.request.target_fps;restoreControl(control);
  const defaults=profiles.find(p=>p.id===r.model_config_id)?.parameters;
  for(const k of ['steps','cfg','shift'])$(k).value=r.overrides?.[k]??row.effective_parameters?.[k]??defaults?.[k]??'';
  $('source').value='';$('reference').value='';
  $('planInfo').textContent=restoredContext?'已恢复历史任务原输入及方案关联（版本 '+restoredContext.plan_revision+'）':'已恢复历史独立任务原输入';
  await loadInputs();$('preparations').value=control.id;await showPreparation(control);
  status('已恢复原输入与人物控制，编辑后可提交新任务。');
 });
 async function refresh(initial=false){const selected=$('profile').value;profiles=(await json('/v1/idv2v/profiles')).items;$('profile').replaceChildren(...profiles.map(p=>new Option(p.name,p.id,false,p.id===selected)));if(selected&&!profiles.some(p=>p.id===selected))$('profile').add(new Option('历史配置（当前不可用）',selected,true,true));if(!selected&&profiles.length){const preferred=profiles.find(p=>p.control_modes?.includes('sam3_person'));if(preferred)$('profile').value=preferred.id;}syncControlModes(preparation?.request.control_mode||(preparation?'sam2_box':undefined));const profile=profiles.find(p=>p.id===$('profile').value);if(!selected&&profile)for(const k of ['steps','cfg','shift'])$(k).value=profile.parameters[k];$('runtime').textContent=profiles.length?'配置已加载 · '+profiles.length+'项':'尚未登记ID-V2V模型配置';if(!loaded){const query=new URLSearchParams(location.search);if(query.get('plan')){plan=await json('/v1/video-style-plans/'+query.get('plan'));if(!plan.selected_frame)throw Error('该方案尚未选择风格首帧。');if(plan.frame_index!==0)throw Error('当前仅支持第0帧作为风格首帧，请使用切分后片段。');$('sourceId').value=plan.source_video.id;$('referenceId').value=plan.selected_frame.media.id;$('name').value=plan.case_title+' · '+plan.style_snapshot.name;$('prompt').value=plan.video_prompts.idv2v;$('planInfo').textContent=plan.case_title+' → '+plan.style_snapshot.name+' · 方案版本 '+plan.revision;$('preset').value=plan.source_video.width>plan.source_video.height?'landscape':'portrait';if(plan.source_video.fps==='25/1')$('fps').value='25';await loadInputs();}if(query.get('preparation')){const r=await json('/v1/idv2v/preparations/'+query.get('preparation'));$('sourceId').value=r.request.source_video_media_id;$('profile').value=r.request.model_config_id;$('preset').value=r.request.preset;$('fps').value=r.request.target_fps;restoreControl(r);await loadInputs();await showPreparation(r);}loaded=true;if(query.get('job'))await open(query.get('job'));}if(initial)await list();if(initial&&preparation)await showPreparation(await json('/v1/idv2v/preparations/'+preparation.id));}
 $('refresh').onclick=()=>action(async()=>{try{await refresh();status('执行配置已刷新。');}catch(e){$('runtime').textContent='配置读取失败，请重试';throw e;}});
 $('refreshTasks').onclick=()=>action(async()=>{await list();if(preparation)await showPreparation(await json('/v1/idv2v/preparations/'+preparation.id));if(active&&['queued','running'].includes(activeStatus))await open(active);status('任务已刷新。');});
 setInterval(async()=>{if(busy||history.loading||document.hidden)return;busy=true;try{if(preparation&&['running','queued'].includes(preparation.status)){const r=await json('/v1/idv2v/preparations/'+preparation.id);if(matches(r))await showPreparation(r);}if(active&&['running','queued'].includes(activeStatus)){if(offset===0)await list();const r=await json('/v1/idv2v/jobs/'+active);if(r.status!==activeStatus||r.status==='succeeded')await open(active);else{const p=$('detail').querySelector('p');if(p)p.textContent=(labels[r.status]||r.status)+' · '+r.phase;}}}catch(e){status(e.message);}finally{busy=false;update();}},5000);
 window.addEventListener('beforeunload',()=>{clearUrls(urls);clearUrls(detailUrls);});action(async()=>{try{await refresh(true);}catch(e){$('runtime').textContent='初始化读取失败，请重试';throw e;}});
})();
