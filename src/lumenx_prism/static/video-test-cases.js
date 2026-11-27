'use strict';
(()=>{
 const $=id=>document.getElementById(id),esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const names={needs_source:'待补原片',needs_style:'待选风格',needs_frame:'待选首帧',ready:'已有已选首帧'},suites={basic:'基本风格迁移',extended:'专项素材',integration:'历史整片',showcase:'展示素材'};
 let current=null,offset=0,listSeq=0,detailSeq=0,urls=[],disposeStyles,busy=false,searchTimer;
 async function api(path,options={}){
  const headers={...(options.body instanceof FormData?{}:{'Content-Type':'application/json'}),...options.headers};
  if($('token').value.trim())headers.Authorization='Bearer '+$('token').value.trim();
  const r=await fetch(path,{...options,headers,cache:'no-store',credentials:'omit'});
  if(!r.ok){let d;try{d=await r.json();}catch{}throw Error(d?.detail?.code||JSON.stringify(d?.detail)||'HTTP '+r.status);}return r;
 }
 function clearMedia(){disposeStyles?.();disposeStyles=null;for(const u of urls)URL.revokeObjectURL(u);urls=[];}
 function filters(limit,start){const p=new URLSearchParams({limit,offset:start});for(const [id,key] of [['project','project'],['suite','suite'],['status','input_status']])if($(id).value)p.set(key,$(id).value);if($('search').value.trim())p.set('q',$('search').value.trim());return p;}
 async function load(){const seq=++listSeq;try{
  const d=await(await api('/v1/video-test-cases?'+filters(50,offset))).json();if(seq!==listSeq)return;
  const c=d.input_counts||{};$('summary').textContent=`共 ${d.total} 条 · ${d.unique_sources} 份不同源文件（含同源切片） · 待补原片 ${c.needs_source||0} · 待选风格 ${c.needs_style||0} · 待选首帧 ${c.needs_frame||0} · 已有已选首帧 ${c.ready||0}`;
  $('connection').textContent='已连接';$('caseList').replaceChildren();
  for(const row of d.items){const b=document.createElement('button');b.className='case-row';b.dataset.id=row.id;b.setAttribute('aria-current',String(current?.id===row.id));b.innerHTML=`<strong>${esc(row.title)}</strong><span class="tag">${esc(names[row.input_status])}</span><small>${esc(suites[row.suite]||row.suite)} · ${row.style_plan_count||0} 个风格方案</small>`;b.onclick=()=>open(row.id);$('caseList').append(b);}
  if(!d.items.length)$('caseList').textContent='没有匹配用例。';$('prev').disabled=offset===0;$('next').disabled=!d.has_more;$('pageInfo').textContent=`第 ${Math.floor(offset/50)+1} 页`;
  const updated=d.items.find(r=>r.id===current?.id);if(updated&&$('inputState'))$('inputState').textContent=names[updated.input_status];
  const wanted=new URLSearchParams(location.search).get('case');if(wanted&&!current)open(wanted);
 }catch(e){if(seq===listSeq){$('summary').textContent=e.message;$('connection').textContent='连接失败';}}}
 async function display(row,seq){
  clearMedia();current=row;for(const b of $('caseList').children)b.setAttribute('aria-current',String(b.dataset.id===row.id));
  const source=row.source_media,duration=source?.video_duration_seconds??source?.duration_seconds;
  $('detail').innerHTML=`<div class="section-head"><div><h2>${esc(row.title)}</h2><span id="inputState" class="tag">${esc(names[row.input_status])}</span></div><span class="case-meta">${esc(suites[row.suite]||row.suite)}</span></div>
   ${source&&row.suite!=='showcase'?`<section class="case-source-strip"><figure class="case-preview"><h3>原视频 · 本用例共同输入</h3><video data-media="${esc(source.id)}" controls playsinline preload="metadata"></video><a data-download="${esc(source.id)}" download="source.mp4">下载原视频</a></figure><div><p class="case-meta">${esc(source.width)} × ${esc(source.height)} · ${esc(source.fps)} fps${source.frame_count?' · '+esc(source.frame_count)+' 帧':''}${duration?' · '+esc(duration)+' 秒':''}</p><p class="case-scope">仅转换整体画风，保留人物、服装款式、动作、嘴型节奏与场景布局。</p><p class="hint">在下方选择目标风格和对应首帧。各模型使用本段视频；在下方“输入与任务映射”中直接播放并评审结果。</p><p class="hint" data-source-error role="status"></p></div></section><section id="stylePlans" class="style-explorer"></section>`:'<p class="style-plan-placeholder">这条是展示索引，尚无可直接用于测试的独立原片。请用“新增用例”上传真正的源视频，再选择风格。</p>'}
   <details class="case-archive"><summary>素材来源与原始说明（备查）</summary><p class="hint">保留历史资料，不作为当前风格方案的实际提示词。</p><pre class="case-prompt">${esc(row.original_prompt||'原项目没有逐例原始说明。')}</pre><pre>${esc(JSON.stringify({key:row.key,provenance:row.provenance,source_sha256:row.source_sha256,original_prompt_sha256:row.original_prompt_sha256},null,2))}</pre></details>`;
  if($('stylePlans'))disposeStyles=PrismStylePlans.mount({container:$('stylePlans'),caseRow:row,api,onChange:load});
  if(source&&row.suite!=='showcase')try{const blob=await(await api('/v1/media/'+source.id+'/download')).blob();if(seq!==detailSeq)return;const u=URL.createObjectURL(blob);urls.push(u);$('detail').querySelector('video[data-media]').src=u;$('detail').querySelector('[data-download]').href=u;}catch(e){if(seq===detailSeq)$('detail').querySelector('[data-source-error]').textContent=e.message;}
 }
 async function open(id){if(busy)return;const seq=++detailSeq;clearMedia();$('detail').innerHTML='<p role="status">正在读取输入…</p>';try{const row=await(await api('/v1/video-test-cases/'+encodeURIComponent(id))).json();if(seq!==detailSeq)return;const u=new URL(location.href);u.searchParams.set('case',id);history.replaceState(null,'',u);await display(row,seq);}catch(e){if(seq===detailSeq)$('detail').textContent=e.message;}}
 $('createForm').onsubmit=async e=>{e.preventDefault();if(busy)return;busy=true;$('submitCreate').disabled=true;$('createStatus').textContent='正在保存源视频…';try{
  const form=new FormData();form.append('file',$('createVideo').files[0]);const source=await(await api('/v1/video-frames/media',{method:'POST',body:form})).json();
  const row=await(await api('/v1/video-test-cases',{method:'POST',body:JSON.stringify({title:$('createTitle').value,source_media_id:source.id,goal:'仅改变整体画风；具体风格以本次所选方案为准。',preserve:'保留人物、服装款式、动作、嘴型节奏、构图与场景布局。',original_prompt:$('createPrompt').value})})).json();
  $('createDialog').close();$('createForm').reset();busy=false;offset=0;await load();await open(row.id);
 }catch(err){$('createStatus').textContent=err.message;}finally{busy=false;$('submitCreate').disabled=false;}};
 $('closeCreate').onclick=()=>{if(!busy)$('createDialog').close();};$('newCase').onclick=()=>$('createDialog').showModal();$('connect').onclick=()=>{if(!busy){load();if(current)open(current.id);}};
 for(const id of ['project','suite','status'])$(id).onchange=()=>{offset=0;load();};$('search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{offset=0;load();},250);};
 $('prev').onclick=()=>{offset=Math.max(0,offset-50);load();};$('next').onclick=()=>{offset+=50;load();};
 $('exportCases').onclick=async()=>{try{const all=[];let start=0;while(true){const d=await(await api('/v1/video-test-cases?'+filters(100,start))).json();all.push(...d.items);if(!d.has_more)break;start+=100;}const u=URL.createObjectURL(new Blob([JSON.stringify({exported_at:new Date().toISOString(),items:all},null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=u;a.download='video-test-cases.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);}catch(e){$('summary').textContent=e.message;}};
 window.addEventListener('pagehide',clearMedia);load();
})();
