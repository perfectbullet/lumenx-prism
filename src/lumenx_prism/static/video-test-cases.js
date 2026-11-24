'use strict';
(() => {
 const $=id=>document.getElementById(id), names={basic:'基本风格迁移',extended:'专项能力',integration:'整片与历史输入',showcase:'待整理展示素材',needs_data:'待补数据',needs_review:'待人工检查',ready:'准备完成'};
 let items=[],current=null,offset=0,total=0,listSeq=0,detailSeq=0,urls=[],searchTimer,busy=false;
 const categories={restylization:'整体风格迁移',non_aligned_keyframe:'不完美关键帧',longer_video:'连续长镜头',first_last_frame:'首尾关键帧',relighting:'重打光',style_showcase:'画风演示'};
 const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 async function api(path,options={}){
  const headers={...(options.body instanceof FormData?{}:{'Content-Type':'application/json'}),...options.headers};
  if($('token').value.trim())headers.Authorization='Bearer '+$('token').value.trim();
  const r=await fetch(path,{...options,headers,cache:'no-store',credentials:'omit'});
  if(!r.ok){let d;try{d=await r.json();}catch{}const code=d?.detail?.code;throw Error(({unauthorized:'请填写正确的服务令牌。',video_test_case_revision_conflict:'此用例已被更新，请重新打开后编辑。',video_test_case_store_unavailable:'测试用例库暂时不可用，请检查数据库连接。',media_size_invalid:'文件大小超出限制。'}[code])||code||JSON.stringify(d?.detail)||`HTTP ${r.status}`);}
  return r;
 }
 function clearMedia(){for(const u of urls)URL.revokeObjectURL(u);urls=[];}
 async function load(){
  const seq=++listSeq,p=new URLSearchParams({limit:50,offset:String(offset)});
  for(const id of ['project','suite','status'])if($(id).value)p.set(id,$(id).value);
  if($('search').value.trim())p.set('q',$('search').value.trim());
  try{
   const d=await(await api('/v1/video-test-cases?'+p)).json();if(seq!==listSeq)return;
   items=d.items;total=d.total;$('summary').textContent=`共 ${d.total} 条 · 独立原片文件 ${d.unique_sources} 份（派生切片另计，非独立场景数） · 待补数据 ${d.counts.needs_data} · 待检查 ${d.counts.needs_review} · 准备完成 ${d.counts.ready}`;
   $('connection').textContent='已连接';$('caseList').replaceChildren();
   for(const row of items){const b=document.createElement('button');b.className='case-row';b.dataset.id=row.id;b.setAttribute('aria-current',String(current?.id===row.id));b.innerHTML=`<strong>${esc(row.title)}</strong><span class="tag">${esc(names[row.preparation_status])}</span> <small>${esc(names[row.suite])} · ${esc(categories[row.category]||row.category)}</small>`;b.onclick=()=>open(row.id);$('caseList').append(b);}
   if(!items.length)$('caseList').textContent='没有匹配用例。';
   $('prev').disabled=offset===0;$('next').disabled=!d.has_more;$('pageInfo').textContent=`第 ${Math.floor(offset/50)+1} 页`;
  }catch(e){if(seq===listSeq){$('summary').textContent=e.message;$('connection').textContent='连接失败';}}
 }
 function mediaCard(label,media,description=''){
  if(!media)return '';
  const type=media.kind==='video'?'video':'img';
  return `<figure class="case-preview"><h3>${esc(label)}</h3><${type} data-media="${esc(media.id)}" ${type==='video'?'controls playsinline preload="metadata"':'alt="'+esc(label)+'"'}></${type}><figcaption>${esc(description)}<br>${esc(media.width)} × ${esc(media.height)}${media.kind==='video'?' · '+esc(media.fps)+' fps · '+esc(media.video_duration_seconds??media.duration_seconds)+' 秒':''}</figcaption><a data-download="${esc(media.id)}" download="${esc(label)}.${type==='video'?'mp4':'png'}">下载文件</a><p class="hint" data-media-error="${esc(media.id)}"></p></figure>`;
 }
 async function display(row,seq){
  clearMedia();current=row;
  for(const b of $('caseList').children)b.setAttribute('aria-current',String(b.dataset.id===row.id));
  const ref=(row.references||[]).filter(r=>r.role==='first_frame'),extra=(row.references||[]).filter(r=>r.role!=='first_frame');
  $('detail').innerHTML=`<div class="section-head"><div><span class="tag">${esc(names[row.preparation_status])}</span> <span class="tag">${esc(names[row.suite])}</span><h2>${esc(row.title)}</h2></div><span class="case-meta">版本 ${row.revision}</span></div>
   <p class="case-meta">${esc(row.key)} · ${esc(row.category)}</p>
   <details class="case-preparation"><summary>准备清单 · ${row.data_gaps.length} 项待补数据 / ${row.pending_checks.length} 项待检查</summary><section><div class="case-steps"><div class="case-step">系统准备 <span>原片、首帧、文件指纹、原始提示词与来源记录</span></div><div class="case-step">你来检查 <span>片段边界、目标画风、参考帧对应关系与提示词意图</span></div></div>
   <ul>${row.data_gaps.map(x=>`<li>${esc(x)}</li>`).join('')}${row.pending_checks.map(x=>`<li>待检查：${esc(x)}</li>`).join('')}</ul>${!row.data_gaps.length&&!row.pending_checks.length?'<p>数据与人工检查已完成，可安排后续测试。</p>':''}
   ${(row.notes||[]).map(x=>`<p class="hint">${esc(x)}</p>`).join('')}</section></details>
   <section><h2>原片与目标首帧</h2><div class="case-preview-grid">${mediaCard('原始视频',row.source_media,'共同输入；保留原始规格')}${mediaCard('原片起始帧',row.first_frame)}${ref.map(r=>mediaCard(r.label,r.media,'目标外观，需人工检查')).join('')}</div>
   <label>补充或替换目标首帧<input id="replacementReference" type="file" accept="image/png,image/jpeg,image/webp"></label><button id="attachReference">保存新首帧</button><p class="hint">替换后需要重新检查参考图与提示词；原参考关系保留在修订记录中。</p></section>
   ${extra.length?`<section><h2>额外关键帧或替代画风</h2><div class="case-preview-grid">${extra.map(r=>mediaCard(r.label,r.media,r.role==='keyframe'?'额外关键帧，不能当作单首帧测试条件':'替代目标，仅供比较；采用前请替换目标首帧并核对提示词')).join('')}</div></section>`:''}
   <section><h2>目标与保留项</h2><label>用例名称<input id="editTitle" maxlength="180" value="${esc(row.title)}"></label><label>允许修改的内容<textarea id="goal">${esc(row.goal)}</textarea></label><label>必须保留的内容<textarea id="preserve">${esc(row.preserve)}</textarea></label></section>
   <section><h2>提示词</h2><details open><summary>原始提示词（保留原文）</summary><pre class="case-prompt">${esc(row.original_prompt||'原项目未提供逐例文本提示词。')}</pre></details>
   <p class="hint">下方为各模型实际输入的准备稿，保存不会运行模型。修改原始任务时请核对人物、动作与时间描述。</p>
   ${[['idv2v','ID-V2V'],['remake','Viggle Remake'],['ltx','LTX-2.5']].map(([k,label])=>`<label>${label} 提示词<textarea id="prompt_${k}" rows="5">${esc(row.prompts?.[k]||'')}</textarea></label>`).join('')}
   <p class="sample-note">TeleStyle Video：无逐例文本输入，使用固定 prompt embedding；目标外观通过风格化首帧表达。</p></section>
   <section><h2>已有结果参考</h2><p class="hint">这些是随项目提供或历史生成的演示，不是标准答案，也不代表当前部署已通过同条件评测。</p><div class="case-preview-grid">${(row.demonstrations||[]).map(r=>mediaCard(r.label,r.media,r.note||'仅作效果参考，运行条件待核对')).join('')||'<p class="hint">尚无已导入的演示结果。</p>'}</div></section>
   <section><h2>模型输入适配计划</h2><p class="hint">以下为后续执行规则，当前媒体保留原始规格；尚未据此重采样、补帧或提交推理。</p><div class="case-steps">${(row.model_preparation||[]).map(p=>`<div class="case-step"><strong>${esc(p.model)}</strong><br><span>${esc(p.instructions)}</span></div>`).join('')}</div></section>
   <section><h2>人工检查</h2>${[['segment_checked','片段边界、动作内容与时长符合测试目标'],['reference_checked','目标首帧与片段起点、人数及构图相符'],['intent_checked','修改目标、保留项与各模型提示词已核对']].map(([k,label])=>`<label class="review-item"><input id="${k}" type="checkbox" ${row.review?.[k]?'checked':''}>${label}</label>`).join('')}<label>检查意见与待办<textarea id="reviewNotes" maxlength="6000">${esc(row.review?.notes||'')}</textarea></label></section>
   <details><summary>来源、切分与文件指纹</summary><pre>${esc(JSON.stringify({provenance:row.provenance,source_sha256:row.source_sha256,original_prompt_sha256:row.original_prompt_sha256,updated_at:row.updated_at,review_count:row.review_count},null,2))}</pre></details>
   <div class="case-actions"><button class="primary" id="saveCase">保存准备信息与检查意见</button><span id="saveStatus" role="status">仅保存用例，不启动生成。</span></div>`;
  $('saveCase').onclick=save;$('attachReference').onclick=attachReference;
  for(const id of ['goal','preserve','prompt_idv2v','prompt_remake','prompt_ltx'])$(id).addEventListener('input',()=>{$('intent_checked').checked=false;});
  const ids=[...new Set([...$('detail').querySelectorAll('[data-media]')].map(el=>el.dataset.media))];
  // Serial reads bound browser/server memory when a case has several demonstration videos.
  for(const id of ids){
   if(seq!==detailSeq)return;
   try{const r=await api(`/v1/media/${encodeURIComponent(id)}/download`);if(seq!==detailSeq)return;const blob=await r.blob();if(seq!==detailSeq)return;const url=URL.createObjectURL(blob);urls.push(url);
    for(const el of $('detail').querySelectorAll('[data-media]'))if(el.dataset.media===id)el.src=url;
    for(const el of $('detail').querySelectorAll('[data-download]'))if(el.dataset.download===id)el.href=url;
   }catch(e){if(seq!==detailSeq)return;for(const el of $('detail').querySelectorAll('[data-media-error]'))if(el.dataset.mediaError===id)el.textContent=e.message;}
  }
 }
 async function open(id){
  if(busy)return;const seq=++detailSeq;clearMedia();$('detail').innerHTML='<p role="status">正在读取用例…</p>';
  try{const row=await(await api('/v1/video-test-cases/'+encodeURIComponent(id))).json();if(seq===detailSeq)await display(row,seq);}catch(e){if(seq===detailSeq)$('detail').textContent=e.message;}
 }
 async function save(){
  if(busy||!current)return;busy=true;$('saveCase').disabled=true;
  const payload={expected_revision:current.revision,title:$('editTitle').value,goal:$('goal').value,preserve:$('preserve').value,
   idv2v_prompt:$('prompt_idv2v').value,remake_prompt:$('prompt_remake').value,ltx_prompt:$('prompt_ltx').value,
   review:{notes:$('reviewNotes').value,...Object.fromEntries(['segment_checked','reference_checked','intent_checked'].map(k=>[k,$(k).checked]))}};
  try{const row=await(await api('/v1/video-test-cases/'+current.id,{method:'PUT',body:JSON.stringify(payload)})).json();current=row;await display(row,++detailSeq);$('saveStatus').textContent='已保存 · '+names[row.preparation_status];await load();}
  catch(e){$('saveStatus').textContent=e.message;}finally{busy=false;$('saveCase').disabled=false;}
 }
 async function upload(file,path){const form=new FormData();form.append('file',file);return(await api(path,{method:'POST',body:form})).json();}
 async function attachReference(){
  if(busy||!current)return;const file=$('replacementReference').files[0];if(!file){$('saveStatus').textContent='请先选择参考图片。';return;}
  busy=true;const id=current.id,revision=current.revision;
  try{const media=await upload(file,'/v1/media');await api('/v1/video-test-cases/'+id+'/reference',{method:'POST',body:JSON.stringify({expected_revision:revision,media_id:media.id})});busy=false;await load();await open(id);}
  catch(e){$('saveStatus').textContent=e.message;}finally{busy=false;}
 }
 $('createForm').onsubmit=async e=>{
  e.preventDefault();if(busy)return;busy=true;$('submitCreate').disabled=true;$('createStatus').textContent='正在导入素材…';
  try{const source=await upload($('createVideo').files[0],'/v1/video-frames/media');const file=$('createReference').files[0],ref=file?await upload(file,'/v1/media'):null;
   const row=await(await api('/v1/video-test-cases',{method:'POST',body:JSON.stringify({title:$('createTitle').value,goal:$('createGoal').value,preserve:$('createPreserve').value,original_prompt:$('createPrompt').value,source_media_id:source.id,reference_media_id:ref?.id||null})})).json();
   $('createDialog').close();$('createForm').reset();busy=false;offset=0;await load();await open(row.id);
  }catch(err){$('createStatus').textContent=err.message;}finally{busy=false;$('submitCreate').disabled=false;}
 };
 $('closeCreate').onclick=()=>{if(!busy)$('createDialog').close();};$('newCase').onclick=()=>$('createDialog').showModal();
 $('connect').onclick=()=>{if(!busy){offset=0;load();if(current)open(current.id);}};
 for(const id of ['project','suite','status'])$(id).onchange=()=>{offset=0;load();};
 $('search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{offset=0;load();},250);};
 $('prev').onclick=()=>{offset=Math.max(0,offset-50);load();};$('next').onclick=()=>{offset+=50;load();};
 $('exportCases').onclick=async()=>{
  try{const all=[];let page=0;while(true){const p=new URLSearchParams({limit:100,offset:page});for(const id of ['project','suite','status'])if($(id).value)p.set(id,$(id).value);if($('search').value.trim())p.set('q',$('search').value.trim());const d=await(await api('/v1/video-test-cases?'+p)).json();all.push(...d.items);if(!d.has_more)break;page+=100;}
   const url=URL.createObjectURL(new Blob([JSON.stringify({exported_at:new Date().toISOString(),items:all},null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=url;a.download='video-test-cases.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){$('summary').textContent=e.message;}
 };
 window.addEventListener('beforeunload',clearMedia);load();
})();
