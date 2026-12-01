'use strict';
(()=>{
const $=id=>document.getElementById(id),states={queued:'排队中',running:'处理中',succeeded:'成功',failed:'失败',cancelled:'已取消／归档'},storage='prism.prompt-images.';
let references=[],referenceURLs=[],referenceSeq=0,firstReferenceSize=null;
let imageModels=[],defaultModel='';
const wanSeedMax=2147483647;
const isWan=()=>imageModels.find(model=>model.id===$('model').value)?.provider==='dashscope';
const matchingReference=()=>references.length>0&&$('matchReference').checked;
const errorMessages={
 wan_reference_invalid:'万相参考图需为 240～8000 像素，宽高比在 1:8～8:1 之间，每张不超过 20 MB。',
 wan_prompt_too_long:'万相提示词最多 5000 字。',
 wan_request_rejected:'百炼拒绝了生图参数，请检查参考图与宽高。',
 wan_auth_failed:'百炼鉴权失败，请检查在线模型凭据。',
 wan_content_rejected:'百炼未接受本次请求内容。',
 wan_rate_limited:'百炼请求过于频繁，请稍后提交。',
 wan_execution_failed:'百炼生图失败。',
 wan_execution_timeout:'百炼出图超时。',
 wan_download_failed:'万相图片下载失败。',
 execution_outcome_unknown:'上游请求结果未知，请保留任务编号排查。',
};
const readableError=code=>errorMessages[code]||code;
let busy=false,current=null,offset=0,historySeq=0,detailSeq=0,urls=[],pending=null,sourceContext={},assetScope=null;
const get=k=>{try{return sessionStorage.getItem(storage+k);}catch{return null;}},put=(k,v)=>{try{v===null?sessionStorage.removeItem(storage+k):sessionStorage.setItem(storage+k,v);}catch{}};
try{pending=JSON.parse(get('pending')||'null');$('token').value=sessionStorage.getItem('prism.images.serviceToken')||'';}catch{}
function status(message,error=false){$('status').textContent=message;$('status').className=error?'error':'';}
function node(tag,text){const n=document.createElement(tag);n.textContent=text;return n;}
async function api(path,options={}){const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),45000),headers={...options.headers},token=$('token').value.trim();if(token)headers.Authorization='Bearer '+token;if(options.body&&!(options.body instanceof FormData))headers['Content-Type']='application/json';try{const r=await fetch(path,{...options,headers,signal:controller.signal,cache:'no-store',credentials:'omit'});if(!r.ok){let d;try{d=await r.json();}catch{}throw Error(r.status===401?'请在服务访问设置中填写正确的服务令牌。':readableError(d?.detail?.code)||JSON.stringify(d?.detail)||'请求失败 '+r.status);}return r;}catch(e){if(e.name==='AbortError')throw Error('请求超时，请重试；相同输入将复用提交标识。');throw e;}finally{clearTimeout(timeout);}}
function updateModelControls(){
 const wan=isWan(),auto=matchingReference();
 $('modelHint').textContent=wan?'在线调用阿里云百炼，按生成张数计费。':'使用 Prism 当前配置的本地 Qwen 模型。';
 $('referenceLimits').textContent=wan?'选填，每张不超过 20 MB。宽高 240～8000 像素，宽高比 1:8～8:1。':'选填，支持 PNG、JPEG、WebP，每张不超过 32 MiB。';
 $('prompt').maxLength=wan?5000:12000;
 $('negativeField').hidden=wan;
 $('negative').disabled=wan;
 $('matchField').hidden=!references.length;
 const max=wan?wanSeedMax:Number.MAX_SAFE_INTEGER;
 $('seed').max=max;
 $('seedHint').textContent='可手动指定种子。范围 0～'+max+'，多张候选依次递增。';
 for(const field of ['width','height']){
  const input=$(field);
  input.min=wan?1:256;input.max=wan?16384:2048;input.step=wan?1:32;
  input.disabled=auto;
 }
 $('sizeLimits').textContent=wan
  ?'手动尺寸的宽高比为 1:8～8:1；总像素至少 768 × 768，'+(references.length?'有参考图时最多 2048 × 2048。':'纯文字生图最多 4096 × 4096。')
  :'手动宽高为 256～2048 内的 32 倍数，每张最多 2,097,152 像素。';
 $('referenceSizeHint').textContent=auto
  ?(firstReferenceSize?'使用第一张参考图尺寸 '+firstReferenceSize.join(' × ')+'。':'使用第一张参考图的像素尺寸。')
  :'';
 if(auto&&firstReferenceSize){$('width').value=firstReferenceSize[0];$('height').value=firstReferenceSize[1];}
}
async function loadModels(){
 const selected=$('model').value;
 const data=await(await api('/v1/images/prompt-models')).json();
 imageModels=data.items;defaultModel=data.default_id||'';
 $('model').replaceChildren(new Option(imageModels.length?'请选择模型':'暂无可用模型',''));
 for(const model of imageModels){
  const suffix=model.provider==='dashscope'?'（在线）':'（本地）';
  $('model').add(new Option((model.provider==='dashscope'?model.model:(model.name||model.model))+suffix,model.id));
 }
 $('model').value=imageModels.some(model=>model.id===selected)?selected:defaultModel;
 updateModelControls();
}
function payload(){
 const model_config_id=$('model').value,wan=isWan(),auto=matchingReference();
 if(!imageModels.some(model=>model.id===model_config_id))throw Error('请选择可用的生成模型。');
 const seed=Number($('seed').value),width=auto?1344:Number($('width').value),height=auto?768:Number($('height').value);
 if(!/^\d+$/.test($('seed').value)||!Number.isSafeInteger(seed)||seed<0||seed>(wan?wanSeedMax:Number.MAX_SAFE_INTEGER))throw Error('请填写模型支持的整数种子。');
 if(!auto&&wan){
  const area=width*height,max=(references.length?2048:4096)**2;
  if(area<768**2||area>max||Math.max(width,height)>8*Math.min(width,height))throw Error('请输入符合万相总像素和宽高比限制的尺寸。');
 }
 if(!auto&&!wan&&(![width,height].every(v=>Number.isInteger(v)&&v>=256&&v<=2048&&v%32===0)||width*height>2097152))throw Error('宽高须为 256～2048 内 32 的倍数，总像素不超过 2,097,152。');
 const prompt=$('prompt').value.trim();
 if(!prompt)throw Error('请填写正面提示词。');
 if(wan&&Array.from(prompt).length>5000)throw Error(readableError('wan_prompt_too_long'));
 return {prompt_mode:'raw',asset_type:'image',generation_type:'image',model_config_id,name:$('name').value.trim(),prompt,
  negative_prompt:wan?'':$('negative').value.trim(),width,height,seed,batch_size:Number($('batch').value),
  source_context:{...sourceContext},reference_media_ids:[...references],...(auto?{match_reference_size:true}:{})};
}
async function history(){const seq=++historySeq;const q=new URLSearchParams({type:'image_generation',prompt_mode:'raw',limit:12,offset});if(assetScope){q.set('work_id',assetScope.work_id);q.set('variant_id',assetScope.variant_id);}if($('filter').value)q.set('status',$('filter').value);const d=await(await api('/v1/jobs?'+q)).json();if(seq!==historySeq)return;$('history').replaceChildren();for(const j of d.items){const b=node('button','');b.type='button';b.dataset.id=j.id;b.title=j.display_title||'提示词图片';b.setAttribute('aria-current',String(j.id===current?.id));b.append(node('strong',j.display_title||'提示词图片'),node('small',(j.scheduling_paused?'已暂缓':states[j.status]||j.status)+' · '+new Date(j.created_at).toLocaleString('zh-CN',{hour12:false})));b.onclick=()=>select(j.id).catch(e=>status(e.message,true));$('history').append(b);}if(!d.items.length)$('history').append(node('p','暂无符合条件的提示词生图任务。'));$('page').textContent='第 '+(offset/12+1)+' 页 · 共 '+d.total+' 条';$('prev').disabled=offset===0;$('next').disabled=!d.has_more;}
function imageFileName(id,mime){
 return id+({'image/jpeg':'.jpg','image/webp':'.webp'}[mime]||'.png');
}
function openImageViewer(source,title,url,fileName){
 const viewer=$('viewer');
 viewer.dataset.source=source;
 $('viewerTitle').textContent=title;
 $('original').alt=title;
 $('original').src=url;
 $('download').href=url;
 $('download').download=fileName;
 viewer.showModal();
}
function closeViewerFor(source){
 const viewer=$('viewer');
 if(viewer.open&&viewer.dataset.source===source)viewer.close();
}
function clearImages(){
 closeViewerFor('result');
 for(const url of urls)URL.revokeObjectURL(url);
 urls=[];$('results').replaceChildren();
}
async function select(id){const seq=++detailSeq;const j=await(await api('/v1/jobs/'+encodeURIComponent(id))).json();if(seq!==detailSeq)return;if(j.type!=='image_generation'||j.request?.prompt_mode!=='raw')throw Error('此任务不属于提示词生图页面。');if(assetScope&&(j.request.source_context?.work_id!==assetScope.work_id||j.request.source_context?.variant_id!==assetScope.variant_id))throw Error('此任务不属于当前素材。');const previous=current;current=j;put('job',j.id);$('restore').disabled=false;$('meta').textContent=(states[j.status]||j.status)+(j.scheduling_paused?' · 已暂缓':'')+' · 任务编号：'+j.id+(j.requested_model?' · '+j.requested_model:'')+(j.error_code?' · 原因：'+readableError(j.error_code):'');$('snapshot').textContent=JSON.stringify({input:j.request,prompt:j.effective_prompt,negative_prompt:j.negative_prompt,model:j.requested_model,prompt_version:j.prompt_version,status:j.status},null,2);for(const b of $('history').querySelectorAll('button'))b.setAttribute('aria-current',String(b.dataset.id===id));
const artifacts=j.result?.artifacts||[];if(previous?.id===j.id&&JSON.stringify(previous.result?.artifacts)===JSON.stringify(j.result?.artifacts))return;clearImages();if(!artifacts.length){$('results').append(node('p',j.status==='failed'?'生成失败，可恢复输入后调整并新建任务。':'任务已记录，排队和执行过程中会自动更新。'));return;}
for(let i=0;i<artifacts.length;i++){
 const a=artifacts[i];
 try{
  const blob=await(await api('/v1/media/'+encodeURIComponent(a.id)+'/download')).blob();
  if(seq!==detailSeq)return;
  const url=URL.createObjectURL(blob),title='生成候选 '+(i+1),fileName=imageFileName(a.id,a.mime_type);
  urls.push(url);
  const figure=node('figure',''),button=node('button',''),img=node('img','');
  button.type='button';img.src=url;img.alt=title;
  button.setAttribute('aria-label','查看第 '+(i+1)+' 张原图');
  button.append(img);
  button.onclick=()=>openImageViewer('result',title,url,fileName);
  const caption=node('figcaption',''),download=node('a','下载原图');
  download.href=url;download.download=fileName;
  caption.append(download);figure.append(button,caption);$('results').append(figure);
 }catch(e){
  if(seq!==detailSeq)return;
  $('results').append(node('p','第 '+(i+1)+' 张加载失败：'+e.message));
 }
}
}
function randomizeSeed(){
 const seed=PrismRequests.randomSeed();
 $('seed').value=isWan()?seed%(wanSeedMax+1):seed;
}
function setManualSize(width=1344,height=768){
 $('width').value=width;
 $('height').value=height;
}
async function renderReferences(){
 const seq=++referenceSeq;
 firstReferenceSize=null;
 updateModelControls();
 closeViewerFor('reference');
 for(const url of referenceURLs)URL.revokeObjectURL(url);
 referenceURLs=[];$('references').replaceChildren();
 await Promise.all(references.map(async (id,index)=>{
  const title='参考图 '+(index+1);
  const card=node('div',''),preview=node('button','加载中…'),img=node('img','');
  card.className='reference-card';
  preview.type='button';preview.className='reference-preview';preview.disabled=true;
  preview.setAttribute('aria-label','查看'+title);
  img.alt='';
  const badge=node('span','图 '+(index+1)),remove=node('button','×');
  badge.className='reference-index';badge.setAttribute('aria-hidden','true');
  remove.type='button';remove.className='reference-remove';remove.title='移除'+title;
  remove.setAttribute('aria-label',remove.title);
  remove.onclick=()=>{
   if(busy)return;
   references=references.filter(x=>x!==id);
   if(!references.length&&$('matchReference').checked)setManualSize();
   renderReferences().catch(e=>status(e.message,true));
   const buttons=$('references').querySelectorAll('.reference-remove');
   (buttons[Math.min(index,buttons.length-1)]||$('referenceFiles')).focus();
  };
  card.append(preview,badge,remove);$('references').append(card);
  try{
   const blob=await(await api('/v1/media/'+encodeURIComponent(id)+'/download')).blob();
   if(seq!==referenceSeq)return;
   const url=URL.createObjectURL(blob);
   referenceURLs.push(url);img.src=url;
   await img.decode();
   if(seq!==referenceSeq)return;
   preview.replaceChildren(img);preview.disabled=false;
   preview.onclick=()=>openImageViewer('reference',title,url,imageFileName(id,blob.type));
   if(index===0){
    firstReferenceSize=[img.naturalWidth,img.naturalHeight];
    updateModelControls();
   }
  }catch(e){
   if(seq!==referenceSeq)return;
   preview.textContent='图片不可读取';
  }
 }));
}
$('model').onchange=()=>{
 if(Number($('seed').value)>(isWan()?wanSeedMax:Number.MAX_SAFE_INTEGER))randomizeSeed();
 if(!matchingReference()&&!isWan()){
  const width=Number($('width').value),height=Number($('height').value);
  if([width,height].some(side=>side<256||side>2048||side%32)||width*height>2097152)setManualSize();
 }
 updateModelControls();
};
$('matchReference').onchange=()=>{
 if(!$('matchReference').checked){
  const [width,height]=firstReferenceSize||[1344,768],area=width*height;
  const valid=isWan()?area>=768**2&&area<=2048**2&&Math.max(width,height)<=8*Math.min(width,height)
   :[width,height].every(side=>side>=256&&side<=2048&&side%32===0)&&area<=2097152;
  if(!valid)setManualSize();
 }
 updateModelControls();
};
$('token').addEventListener('change',()=>loadModels().then(history).catch(e=>status(e.message,true)));
$('referenceFiles').onchange=async()=>{
 if(busy)return;
 const files=[...$('referenceFiles').files],wasEmpty=!references.length,wan=isWan();
 if(!files.length)return;
 busy=true;$('generate').disabled=true;$('restore').disabled=true;$('referenceFiles').disabled=true;
 try{
  if(files.length+references.length>4)throw Error('最多4张参考图片');
  const byteLimit=wan?20000000:32*1024*1024;
  if(files.some(file=>file.size>byteLimit))throw Error(wan?'每张参考图不能超过 20 MB。':'每张参考图不能超过 32 MiB。');
  for(const file of files){
   status('正在上传参考图…');
   const body=new FormData();body.append('file',file);
   const row=await(await api('/v1/media',{method:'POST',body})).json();
   references.push(row.id);
  }
  randomizeSeed();
  status('参考图已上传，种子已随机。');
 }catch(e){status(e.message,true);}
 finally{
  if(wasEmpty&&references.length)$('matchReference').checked=true;
  await renderReferences();
  busy=false;$('generate').disabled=false;$('restore').disabled=!current;
  $('referenceFiles').disabled=false;$('referenceFiles').value='';
 }
};
$('imageForm').onsubmit=async e=>{e.preventDefault();if(busy)return;busy=true;$('generate').disabled=true;let submitted=false;try{const p=payload(),fp=await PrismRequests.fingerprint(JSON.stringify(p));if(!pending||pending.fingerprint!==fp){pending={fingerprint:fp,key:PrismRequests.createRequestId()};put('pending',JSON.stringify(pending));}status('正在提交任务…');const j=await(await api('/v1/images/generate/jobs',{method:'POST',headers:{'Idempotency-Key':pending.key},body:JSON.stringify(p)})).json();submitted=true;pending=null;put('pending',null);put('job',j.id);status('已提交，任务在后台执行。');await select(j.id);offset=0;await history();}catch(e){status((submitted?'任务已提交，读取结果失败：':'')+e.message+(!submitted?' 相同输入重试会复用提交标识。':''),true);}finally{busy=false;$('generate').disabled=false;}};
$('restore').onclick=()=>{if(!current)return;const r=current.request;references=[...(r.reference_media_ids||[])];restoreModel(r.model_config_id||current.model_config?.id);$('matchReference').checked=Boolean(r.match_reference_size);sourceContext={...(r.source_context||{})};for(const [id,key]of [['name','name'],['prompt','prompt'],['negative','negative_prompt'],['width','width'],['height','height'],['seed','seed'],['batch','batch_size']])$(id).value=r[key]??'';renderReferences().catch(e=>status(e.message,true));if(sourceContext.work_id&&sourceContext.variant_id){assetScope={work_id:sourceContext.work_id,variant_id:sourceContext.variant_id};$('assetContext').hidden=false;$('assetContextText').textContent='已恢复历史任务的作品素材关联';$('promptSource').textContent='提示词来自当前历史任务原输入，编辑后按原文提交。';$('backToAssets').href='/tools/assets?work='+sourceContext.work_id+'&variant='+sourceContext.variant_id;$('historyScope').textContent='仅显示关联素材的提示词生图任务。';offset=0;history().catch(e=>status(e.message,true));}status($('model').value?'已恢复原输入和素材归属，编辑后可提交新任务。':'已恢复原输入；原模型当前不可用，请选择可用模型。');};
$('random').onclick=()=>{try{randomizeSeed();}catch(e){status(e.message,true);}};
$('refresh').onclick=()=>history().catch(e=>status(e.message,true));$('filter').onchange=()=>{offset=0;history().catch(e=>status(e.message,true));};$('prev').onclick=()=>{offset=Math.max(0,offset-12);history().catch(e=>status(e.message,true));};$('next').onclick=()=>{offset+=12;history().catch(e=>status(e.message,true));};$('closeViewer').onclick=()=>$('viewer').close();
$('viewer').addEventListener('close',()=>{
 if($('viewer').open)return;
 $('original').removeAttribute('src');
 $('download').removeAttribute('href');
});
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&!$('viewer').open){e.preventDefault();$('imageForm').requestSubmit();}});
function restoreModel(id){
 $('model').value=id||defaultModel;
 updateModelControls();
}
async function loadLibraryContext(){
 const q=new URLSearchParams(location.search),work=q.get('work_id'),variant=q.get('library_variant');if(!work&&!variant)return;
 if(!work||!variant)throw Error('素材链接缺少作品或外观编号。');
 const d=await(await api('/v1/works/'+work+'/assets/'+variant+'/library')).json(),input=d.generation_input;
 references=[...(input.reference_media_ids||[])];$('matchReference').checked=input.match_reference_size??Boolean(references.length);restoreModel(input.model_config_id);sourceContext={...input.source_context};assetScope={work_id:work,variant_id:variant};
 for(const [id,key] of [['name','name'],['prompt','prompt'],['negative','negative_prompt'],['width','width'],['height','height'],['seed','seed'],['batch','batch_size']])$(id).value=input[key]??'';
 await renderReferences();
 $('assetContext').hidden=false;$('assetContextText').textContent='当前素材：'+d.variant.name+' · '+d.variant.variant_name+'。新候选会保存到同一作品素材。';
 $('promptSource').textContent=input.source_job_id?'已载入原始生图提示词，来源任务：'+input.source_job_id+'。可编辑后重新生成。':'未找到原始提示词，已载入素材描述作为起点，请检查并补充后提交。';
 $('backToAssets').href='/tools/assets?work='+work+'&variant='+variant;$('historyScope').textContent='仅显示当前素材的提示词生图任务；生成结果回素材库选用。';
 status('已载入素材与提示词，按原文生成，不自动润色或叠加资产模板。');
}
function loadStylePrompt(){
 const q=new URLSearchParams(location.hash.slice(1)),prompt=q.get('style_prompt');if(!prompt)return;
 if(assetScope)throw Error('请单独从风格库进入图片制作，不要同时关联作品素材。');
 if(prompt.length>12000)throw Error('风格提示词超过长度限制。');
 $('prompt').value=prompt;$('name').value=((q.get('style_name')||'风格化')+' · 图片风格化').slice(0,100);
 $('stylePromptHint').hidden=false;$('stylePromptHint').textContent='已带入「'+(q.get('style_name')||'所选风格')+'」提示词。请先上传需要转换风格的原图，并按原图设置宽高，再手动提交生成。';
 status('风格提示词已就绪，请上传原图后提交。');
}
$('clearAssetContext').onclick=()=>{sourceContext={};assetScope=null;current=null;put('job',null);$('assetContext').hidden=true;$('historyScope').textContent='独立提示词生图任务';const u=new URL(location.href);u.searchParams.delete('work_id');u.searchParams.delete('library_variant');window.history.replaceState(null,'',u);offset=0;history().catch(e=>status(e.message,true));status('已取消作品素材关联；当前文字保留，后续作为独立任务生成。');};
(async()=>{try{await loadModels();randomizeSeed();await loadLibraryContext();loadStylePrompt();await history();const id=get('job');if(id&&!assetScope)await select(id);}catch(e){status(e.message,true);}})();
setInterval(async()=>{if(busy||document.hidden)return;try{if(current&&['queued','running'].includes(current.status))await select(current.id);if(!imageModels.length)await loadModels();await history();}catch(e){status('状态更新失败：'+e.message,true);}},5000);
window.addEventListener('pagehide',()=>{for(const u of [...urls,...referenceURLs])URL.revokeObjectURL(u);});
})();
