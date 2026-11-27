'use strict';
(()=>{
 const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const states={queued:'排队中',running:'生成中',succeeded:'生成完成，待评审',failed:'失败',cancelled:'已取消',pending_review:'待评审',accepted:'效果通过',rejected:'效果不通过'};
 const models={telestyle:'TeleStyle',idv2v:'ID-V2V',remake:'Viggle Remake'};
 function mount({container,caseRow,api,onChange=()=>{}}){
  let dead=false,plans=[],catalog=[],qwen=[],active=null,urls=[],timer,dirty=false,busy=false,sequence=0,dialog,previewDialog,defaultModel;
  let reviewSession=null;const reviewDrafts=new Map();
  const $=s=>container.querySelector(s),json=async(path,options)=> (await api(path,options)).json();
  const write=(path,method,data,headers={})=>json(path,{method,headers,body:JSON.stringify(data)});
  function clean(){for(const u of urls)URL.revokeObjectURL(u);urls=[];}
  function message(s,error=false){const el=$('[data-message]');if(el){el.textContent=s;el.classList.toggle('error',error);}}
  function closeReview(){
   const old=reviewSession;reviewSession=null;
   if(old){old.video?.pause();old.video?.removeAttribute('src');old.video?.load();for(const url of old.urls.values())URL.revokeObjectURL(url);}
   const panel=$('[data-inline-review]');if(panel){panel.hidden=true;panel.replaceChildren();}
   for(const b of container.querySelectorAll('[data-review]'))b.setAttribute('aria-expanded','false');
  }
  async function openReview(run){
   if(reviewSession?.id===run.id){closeReview();schedule();return;}
   closeReview();
   const panel=$('[data-inline-review]'),session={id:run.id,urls:new Map(),mediaSequence:0};reviewSession=session;
   const current=()=>!dead&&reviewSession===session;
   const endpoint='/v1/'+({telestyle:'style-transfer',idv2v:'idv2v',remake:'remake'})[run.model]+'/jobs/'+encodeURIComponent(run.id);
   panel.hidden=false;panel.innerHTML='<p role="status">正在读取任务结果…</p>';
   for(const b of container.querySelectorAll('[data-review]'))b.setAttribute('aria-expanded',String(b.dataset.review===run.id));
   try{
    const job=await json(endpoint);if(!current())return;
    const artifacts=(job.result?.artifacts||[]).filter(a=>a.kind==='video'),draft=reviewDrafts.get(run.id);
    panel.innerHTML=`<div class="style-review-head"><h4>${esc(models[run.model])} · ${esc(active.style_snapshot.name)} · 方案版本 ${esc(run.plan_revision??'未记录')}</h4><button type="button" data-review-close>收起</button></div>
     <small class="hint">任务 ${esc(run.id)}</small><div class="style-review-grid"><div class="style-review-playback">${artifacts.length?`<label>播放内容<select data-review-artifact>${artifacts.map(a=>`<option value="${esc(a.id)}" ${a.role==='comparison_video'?'selected':''}>${esc(({generated_video:'生成视频',comparison_video:'左右对照：左原片／右生成'})[a.role]||a.role||'视频')}</option>`).join('')}</select></label><video controls playsinline preload="metadata" data-review-video></video>`:'<p class="hint">'+esc(job.status==='failed'?'生成失败：'+(job.error_code||'未知错误'):'任务尚未生成可播放的视频。')+'</p>'}<p data-review-media-status class="hint" role="status"></p></div>
     <div class="style-review-form">${job.status==='succeeded'?`<label>效果评审<select data-review-quality><option value="pending_review">待评审</option><option value="accepted">效果通过</option><option value="rejected">效果不通过</option></select></label><label>评论（选填）<textarea data-review-notes rows="4" placeholder="有问题时写明画风／嘴型／动作／背景，最好带时间点"></textarea></label><p class="hint">没有问题：选“效果通过”直接保存，评论可留空。</p><button type="button" data-review-save class="primary">保存效果评审</button>`:'<p class="hint">生成成功后可在这里保存效果评审。</p>'}<p data-review-status role="status" aria-live="polite"></p></div></div>`;
    panel.querySelector('[data-review-close]').onclick=()=>{closeReview();schedule();};
    const status=panel.querySelector('[data-review-status]');
    if(job.status==='succeeded'){
     const quality=panel.querySelector('[data-review-quality]'),notes=panel.querySelector('[data-review-notes]'),saveButton=panel.querySelector('[data-review-save]');
     quality.value=draft?.quality_status??job.quality_status??'pending_review';notes.value=draft?.notes??job.review_notes??'';
     if(draft)status.textContent='已恢复尚未保存的评审草稿。';
     const remember=()=>{reviewDrafts.set(run.id,{quality_status:quality.value,notes:notes.value});status.textContent='评审有未保存修改。';status.classList.remove('error');};
     quality.onchange=remember;notes.oninput=remember;
     saveButton.onclick=async()=>{
      const payload={quality_status:quality.value,notes:notes.value};saveButton.disabled=true;quality.disabled=true;notes.disabled=true;status.textContent='正在保存…';status.classList.remove('error');
      try{
       await write(endpoint+'/review','PUT',payload);reviewDrafts.delete(run.id);
       for(const p of plans)for(const r of p.video_runs)if(r.id===run.id){r.quality_status=payload.quality_status;r.review_notes=payload.notes;}
       if(current()){
        for(const el of container.querySelectorAll('[data-run-quality]'))if(el.dataset.runQuality===run.id)el.textContent=states[payload.quality_status];
        status.textContent='效果评审已保存。';
       }
      }catch(e){if(current()){status.textContent='保存失败：'+e.message;status.classList.add('error');}}
      finally{if(current()){saveButton.disabled=false;quality.disabled=false;notes.disabled=false;}}
     };
    }
    if(artifacts.length){
     const select=panel.querySelector('[data-review-artifact]'),video=panel.querySelector('[data-review-video]'),mediaStatus=panel.querySelector('[data-review-media-status]');session.video=video;
     const play=async()=>{
      const id=select.value,version=++session.mediaSequence;video.pause();video.removeAttribute('src');video.load();mediaStatus.textContent='正在读取视频…';
      try{
       let url=session.urls.get(id);
       if(!url){const blob=await(await api('/v1/media/'+encodeURIComponent(id)+'/download')).blob();if(!current())return;url=URL.createObjectURL(blob);session.urls.set(id,url);}
       if(!current()||version!==session.mediaSequence)return;
       video.src=url;mediaStatus.textContent='';
      }catch(e){if(current()&&version===session.mediaSequence)mediaStatus.textContent='视频读取失败：'+e.message;}
     };
     select.onchange=play;await play();
    }
   }catch(e){if(current()){panel.replaceChildren();const p=document.createElement('p');p.className='error';p.textContent='读取任务失败：'+e.message;const close=document.createElement('button');close.textContent='收起';close.onclick=()=>{closeReview();schedule();};panel.append(p,close);}}
  }
  async function media(root){const seq=sequence;for(const el of root.querySelectorAll('[data-style-media]')){try{const blob=await(await api('/v1/media/'+el.dataset.styleMedia+'/download')).blob();if(dead||seq!==sequence)return;const u=URL.createObjectURL(blob);urls.push(u);el.src=u;if(el.tagName==='IMG'){el.style.cursor='zoom-in';el.title='点击查看原尺寸图片';el.onclick=()=>{previewDialog?.remove();previewDialog=document.createElement('dialog');previewDialog.className='style-preview-dialog';previewDialog.innerHTML='<div class="section-head"><h2>图片检查</h2><button>关闭</button></div>';const img=document.createElement('img');img.src=u;img.alt=el.alt;previewDialog.append(img);previewDialog.querySelector('button').onclick=()=>previewDialog.close();document.body.append(previewDialog);previewDialog.showModal();};}if(el.nextElementSibling?.hasAttribute('download'))el.nextElementSibling.href=u;}catch(e){if(!dead&&seq===sequence)el.alt='媒体读取失败：'+e.message;}}}
  const image=(label,m)=>`<figure><strong>${esc(label)}</strong>${m?`<img data-style-media="${esc(m.id)}" alt="${esc(label)}"><a download="${esc(label)}.png">下载图片</a>`:'<div class="style-plan-placeholder">尚未生成或确认</div>'}<figcaption>${m?.width?esc(m.width)+' × '+esc(m.height):m?'风格画面示例':'先生成候选图，再人工检查'}</figcaption></figure>`;
  async function requestJob(kind,payload){
   const signature=await PrismRequests.fingerprint(JSON.stringify(payload)),slot='prism-style-submit:'+active.id+':'+kind;
   let old;try{old=JSON.parse(sessionStorage.getItem(slot)||'null');}catch{}
   const key=old?.signature===signature?old.key:PrismRequests.createRequestId();
   sessionStorage.setItem(slot,JSON.stringify({signature,key}));
   const job=await write('/v1/video-style-plans/'+active.id+'/'+kind,'POST',payload,{'Idempotency-Key':key});
   sessionStorage.removeItem(slot);return job;
  }
  function editing(){return {expected_revision:active.revision,image_prompt:$('[data-prompt]').value,negative_prompt:$('[data-negative]').value,reference_mode:$('[data-reference]').value,video_prompts:Object.fromEntries(['idv2v','remake'].map(k=>[k,$('[data-prompt-'+k+']').value]))};}
  async function save(){if(!dirty)return;active=await write('/v1/video-style-plans/'+active.id,'PUT',editing());plans=plans.map(p=>p.id===active.id?active:p);dirty=false;onChange();}
  async function action(fn){if(busy)return;busy=true;container.setAttribute('aria-busy','true');for(const b of container.querySelectorAll('button'))b.disabled=true;try{await fn();}catch(e){message(e.message,true);}finally{busy=false;container.removeAttribute('aria-busy');for(const b of container.querySelectorAll('button'))b.disabled=b.hasAttribute('data-selected-current');const video=$('[data-video]');if(video)video.disabled=!active?.selected_frame;}}
  async function refresh(preserve=false){
   const rows=(await json('/v1/video-test-cases/'+caseRow.id+'/style-plans')).items;if(dead)return;plans=rows;
   if(preserve&&reviewSession){schedule();return;}
   if(preserve&&dirty){message('生成状态已更新；编辑中的提示词尚未保存。');schedule();return;}
   active=plans.find(p=>p.id===active?.id)||plans[0]||null;render();
  }
  function schedule(){clearTimeout(timer);if(plans.some(p=>[...p.image_jobs,...p.video_runs].some(j=>['queued','running'].includes(j.status))))timer=setTimeout(()=>{if(!dead&&!busy)refresh(true).catch(e=>message(e.message,true));else if(!dead)schedule();},6000);}
  function render(){
   if(dead)return;closeReview();sequence++;previewDialog?.remove();clean();dirty=false;
   container.innerHTML=`<div class="style-explorer-top"><h2>目标风格方案</h2><button data-add>添加风格</button><button data-refresh>刷新方案</button><a href="/tools/video-style-library?case=${esc(caseRow.id)}" target="_blank" rel="noopener">浏览风格库 ↗</a></div><div class="style-plan-tabs">${plans.map(p=>`<button data-plan="${esc(p.id)}" aria-current="${p.id===active?.id}">${esc(p.style_snapshot.name)}${p.selected_frame?' · 已确认首帧':''}</button>`).join('')}</div><p data-message class="style-inline-note" role="status">${active?'同一原片的独立方案；当前方案独立保存首帧和提示词。':'添加风格只保存方案，不启动生成。'}</p><div data-content></div>`;
   $('[data-add]').onclick=picker;$('[data-refresh]').onclick=()=>action(async()=>{await save();await refresh();});
   for(const b of container.querySelectorAll('[data-plan]'))b.onclick=()=>action(async()=>{await save();active=plans.find(p=>p.id===b.dataset.plan);render();});
   if(!active){$('[data-content]').innerHTML='<p class="style-plan-placeholder">选择一个风格，即可为这条视频准备 Qwen-Image 2.1 首帧试图。</p>';return;}
   const p=active,candidates=p.image_jobs.flatMap(j=>j.artifacts.filter(a=>a.kind==='image').map(a=>({job:j,media:a}))),preview=p.selected_frame?.media||candidates[0]?.media;
   $('[data-content]').innerHTML=`<div class="style-compare">${image('风格样例（仅示意）',{id:p.style_snapshot.original_media_id})}${image('原视频抽帧 · 第 '+p.frame_index+' 帧',p.source_frame)}${image(p.selected_frame?'已选用的风格化首帧':'Qwen 候选图 · 待确认',preview)}</div>
    <details class="style-plan-editor"><summary>本方案提示词（图像＋视频） · 版本 ${p.revision}</summary><label>参考方式<select data-reference><option value="source_only">原视频抽帧 + 风格文字（单参考）</option><option value="source_and_style">原视频抽帧 + 风格样例图（双参考）</option></select></label><p class="hint">第一张图决定内容与构图；第二张图仅提供画风。样例场景描述不会复制到提示词中。</p><label>Qwen 编辑提示词<textarea data-prompt rows="7">${esc(p.image_prompt)}</textarea></label><label>负向提示词<textarea data-negative rows="2">${esc(p.negative_prompt)}</textarea></label>${['idv2v','remake'].map(k=>`<label>${models[k]} 视频提示词（准备稿，需逐例核对）<textarea data-prompt-${k} rows="4">${esc(p.video_prompts[k])}</textarea></label>`).join('')}<p class="hint">TeleStyle 使用固定提示词嵌入，通过选定的风格化首帧表达目标画风。</p><button data-save>保存方案草稿</button></details>
    <div class="style-plan-actions"><label>Qwen-Image 2.1 配置<select data-model>${qwen.map(m=>`<option value="${esc(m.id)}">${esc(m.name)}</option>`).join('')}</select></label><label>种子<input data-seed type="number" min="0" max="9007199254740991" step="1" value="42"></label><label>候选数量<select data-batch><option>1</option><option>2</option><option>3</option><option>4</option></select></label><button data-generate class="primary">生成风格化候选图</button></div>
    <p class="style-inline-note">生成会提交真实 Qwen 推理。提示词修改会取消当前首帧选择，历史任务仍保留。已有 ${p.image_jobs.length} 次图像任务。</p>
    <p class="style-inline-note">点击“选用此图”即确认将该图作为本方案的视频首帧。</p><div class="style-candidates">${candidates.map(({job,media:m})=>`<div class="style-candidate"><img data-style-media="${esc(m.id)}" alt="Qwen 风格化候选图"><a download="${esc(m.id)}.png">下载候选图</a><p>种子 ${esc(job.seed)} · 草稿版本 ${esc(job.plan_revision)}</p><button data-select="${esc(m.id)}" data-job="${esc(job.id)}" ${p.selected_frame?.media.id===m.id?'data-selected-current disabled':''}>${p.selected_frame?.media.id===m.id?'已选用':'选用此图'}</button></div>`).join('')}</div>
    <details><summary>图像任务记录（${p.image_jobs.length}）</summary>${p.image_jobs.map(j=>`<div class="style-run-row">${esc(states[j.status]||j.status)} · ${esc(j.model)} · ${esc(j.id)} ${esc(j.error_code||'')}<details><summary>本次实际提示词</summary><pre>${esc(j.prompt)}</pre></details></div>`).join('')||'<p class="hint">尚未提交。</p>'}</details>
    <div class="style-model-grid">${Object.entries(models).map(([k,n])=>`<div>${n}<span>${p.video_runs.filter(r=>r.model===k).length} 条关联记录</span></div>`).join('')}</div>
    <div class="style-plan-actions"><button data-video ${!p.selected_frame?'disabled':''}>用 TeleStyle 生成视频</button>${p.selected_frame?`<a class="button" href="/tools/idv2v-video?plan=${esc(p.id)}" target="_blank" rel="noopener">用 ID-V2V 生成视频 ↗</a><a class="button" href="/tools/remake-video?plan=${esc(p.id)}" target="_blank" rel="noopener">用 Remake 生成视频 ↗</a>`:''}<span class="hint">使用本用例原视频与当前已选首帧。</span></div>
    <section class="style-task-mapping"><h3>输入与任务映射</h3><p class="hint">点击“播放／评审”即可在本页看视频并保存意见；评审同步到原任务。历史任务保留提交时的首帧和版本。</p>
    <div class="style-mapping-scroll"><table><thead><tr><th>模型／任务</th><th>风格方案</th><th>实际输入</th><th>状态／效果</th><th>执行时间</th><th>显存观察值</th></tr></thead><tbody>${p.video_runs.filter(r=>models[r.model]).map(r=>{const frame=r.selected_frame_media_id||r.selected_frame_snapshot?.media?.id||(Array.isArray(r.selected_frame_snapshot)?r.selected_frame_snapshot.find(m=>m.kind==='image')?.id:null);const ms=r.execution_timing?.duration_ms,mem=r.resource_usage?.observed_gpu_used_peak_bytes;return `<tr><td><strong>${esc(models[r.model])}</strong><br>${r.origin==='prism_job'?`<button type="button" class="style-review-toggle" data-review="${esc(r.id)}" aria-expanded="false">${r.status==='succeeded'?'播放／评审':'查看状态'}</button>`:'历史外部记录'}<small>${esc(r.id)}</small></td><td><strong>${esc(p.style_snapshot.name)}</strong><small>方案版本 ${esc(r.plan_revision??'未记录')}</small></td><td><small>源片 ${esc(r.source_video_media_id||r.source_snapshot?.id||'未记录')}</small><small>首帧 ${esc(frame||'未记录')}</small></td><td>${esc(r.status==='succeeded'?'生成成功':states[r.status]||r.status)}<br><span data-run-quality="${esc(r.id)}">${esc(states[r.quality_status]||r.quality_status||'待评审')}</span>${r.error_code?`<small>${esc(r.error_code)}</small>`:''}</td><td>${ms==null?'未采集':esc((ms/1000).toFixed(3))+' 秒'}</td><td>${mem==null?'未采集':esc((mem/1024**3).toFixed(2))+' GiB'}<small>整卡轮询，非精确进程峰值</small></td></tr>`;}).join('')||'<tr><td colspan="6">本方案尚无关联任务。生成后自动关联；效果评价保存在任务中。</td></tr>'}</tbody></table></div><div class="style-inline-review" data-inline-review hidden></div></section>`;

   $('[data-reference]').value=p.reference_mode;if(qwen.some(m=>m.id===defaultModel))$('[data-model]').value=defaultModel;
   for(const el of container.querySelectorAll('.style-plan-editor textarea,.style-plan-editor select'))el.oninput=()=>{dirty=true;message('草稿有未保存修改。');};
   $('[data-save]').onclick=()=>action(async()=>{await save();render();message('方案草稿已保存。');});
   $('[data-generate]').onclick=()=>action(async()=>{if(!qwen.length)throw Error('尚无可用的 Qwen-Image 2.1 模型配置。');const seed=Number($('[data-seed]').value),batch_size=Number($('[data-batch]').value),model_config_id=$('[data-model]').value;await save();const job=await requestJob('images',{expected_revision:active.revision,seed,batch_size,model_config_id});await refresh();message('已提交 Qwen 图像任务：'+job.id);});
   for(const b of container.querySelectorAll('[data-select]'))b.onclick=()=>action(async()=>{if(dirty)throw Error('请先保存提示词修改，并用最新提示词生成候选图。');active=await write('/v1/video-style-plans/'+active.id+'/selection','PUT',{expected_revision:active.revision,image_job_id:b.dataset.job,media_id:b.dataset.select,aligned:true});await refresh();message('已记录你的首帧选择。下一步可提交模型测试；评价请写在任务中。');onChange();});
   $('[data-video]').onclick=()=>action(async()=>{const seed=Number($('[data-seed]').value);await save();const job=await requestJob('video',{expected_revision:active.revision,seed});await refresh();message('已用 TeleStyle 生成视频：'+job.id);});
   for(const button of container.querySelectorAll('[data-review]'))button.onclick=()=>openReview(p.video_runs.find(r=>r.id===button.dataset.review));
   media($('[data-content]'));schedule();
  }
  function picker(){
   if(busy||dead)return;dialog?.remove();dialog=document.createElement('dialog');dialog.className='style-picker';dialog.innerHTML='<div class="section-head"><h2>选择风格 · 新建独立方案</h2><button data-close>关闭</button></div><p class="hint">使用视频起始帧；添加方案不会运行模型。</p><div class="style-gallery">'+catalog.map(s=>`<article class="style-card"><img data-style-media="${esc(s.preview_media_id)}" alt="${esc(s.name)}"><div class="style-card-content"><h3>${esc(s.name)}</h3><p>${esc(s.description)}</p><button data-style="${esc(s.id)}">添加此风格方案</button></div></article>`).join('')+'</div><p data-picker-status role="status"></p>';document.body.append(dialog);dialog.querySelector('[data-close]').onclick=()=>dialog.close();dialog.showModal();media(dialog);
   for(const b of dialog.querySelectorAll('[data-style]'))b.onclick=()=>action(async()=>{try{await save();const row=await write('/v1/video-test-cases/'+caseRow.id+'/style-plans','POST',{style_sample_id:b.dataset.style});active=row;onChange();dialog.close();await refresh();message('已创建方案；可检查提示词后生成 Qwen 候选图。');}catch(e){dialog.querySelector('[data-picker-status]').textContent=e.message;throw e;}});
  }
  (async()=>{try{container.innerHTML='<p class="hint">正在读取风格方案…</p>';const lib=await json('/v1/video-style-library');if(dead)return;catalog=lib.items;qwen=lib.qwen_models;defaultModel=lib.default_image_model_id;await refresh();const style=new URLSearchParams(location.search).get('style');if(style){const match=plans.find(p=>p.style_sample_id===style);if(match){active=match;render();}else picker();}}catch(e){if(!dead)container.textContent=e.message;}})();
  return ()=>{dead=true;closeReview();sequence++;clearTimeout(timer);clean();dialog?.remove();previewDialog?.remove();};
 }
 globalThis.PrismStylePlans={mount};
})();
