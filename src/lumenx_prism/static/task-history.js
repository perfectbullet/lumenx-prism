'use strict';
window.PrismTaskHistory={
 mount({key,api,onChange,onDelete,onPage,scope=()=>({})}){
  const root=document.getElementById('taskFilters'),fields={},labels={pending_review:'待评审',accepted:'效果通过',rejected:'效果不通过'};
  const form=document.createElement('form');form.className='task-filters';
  const add=(id,title,options,type='text')=>{
   const label=document.createElement('label');label.textContent=title;
   const input=document.createElement(options?'select':'input');input.id='filter-'+id;
   if(options)for(const [value,text]of options)input.add(new Option(text,value));else input.type=type;
   label.append(input);form.append(label);fields[id]=input;return input;
  };
  add('status','任务状态',[['','全部状态'],['queued','等待执行'],['running','执行中'],['succeeded','已完成'],['failed','失败'],['cancelled','已取消']]);
  add('review','手动评审',[['unreviewed','未手动评审'],['reviewed','已手动评审'],['all','全部任务']]);
  add('quality_status','评审效果',[['','全部效果'],...Object.entries(labels)]);
  add('sort','排序',[['created_desc','提交时间：从新到旧'],['created_asc','提交时间：从旧到新']]);
  add('created_after','提交开始时间',null,'datetime-local');add('created_before','提交结束时间',null,'datetime-local');
  const prefix=add('name_prefix','名称开头');prefix.maxLength=150;prefix.parentElement.className='history-prefix';
  const actions=document.createElement('div');actions.className='history-filter-actions';
  const button=(title,type='button')=>{const b=document.createElement('button');b.type=type;b.textContent=title;actions.append(b);return b;};
  const apply=button('应用筛选','submit'),reset=button('重置');
  const count=document.createElement('span');count.className='hint';count.setAttribute('role','status');actions.append(count);form.append(actions);root.append(form);
  let applied={review:'unreviewed',sort:'created_desc'};
  try{const saved=JSON.parse(localStorage.getItem(key)||'null');if(saved&&typeof saved==='object')applied={...applied,...saved};}catch{}
  const fill=()=>{for(const [k,e]of Object.entries(fields))e.value=applied[k]||'';};fill();
  const error=e=>{document.getElementById('status').textContent=e.message;};
  const pager=document.getElementById('taskPagination');pager.className='history-pages';pager.setAttribute('aria-label','任务翻页');
  const pageButton=(id,title)=>{const b=document.createElement('button');b.id=id;b.type='button';b.textContent=title;b.disabled=true;pager.append(b);return b;};
  const prev=pageButton('historyPrev','上一页'),pageText=document.createElement('span');pageText.id='historyPage';pageText.setAttribute('role','status');pager.append(pageText);
  const next=pageButton('historyNext','下一页'),jumpLabel=document.createElement('label');jumpLabel.textContent='跳至';
  const jumpInput=document.createElement('input');jumpInput.id='historyJump';jumpInput.type='number';jumpInput.min='1';jumpInput.step='1';jumpInput.value='1';jumpInput.setAttribute('aria-label','跳转页码');jumpLabel.append(jumpInput);pager.append(jumpLabel);
  const jump=pageButton('historyGo','跳转');let pageOffset=0,total=0,pages=1,loading=false;const pageSize=12;
  const renderPager=()=>{const page=Math.floor(pageOffset/pageSize)+1;pageText.textContent='第 '+page+' / '+pages+' 页 · 共 '+total+' 条';prev.disabled=loading||pageOffset===0;next.disabled=loading||page>=pages;jump.disabled=loading||total===0;jumpInput.disabled=loading||total===0;jumpInput.max=String(pages);pager.setAttribute('aria-busy',String(loading));for(const b of actions.querySelectorAll('button'))b.disabled=loading;for(const id of ['status','review','quality_status','sort'])fields[id].disabled=loading;};renderPager();
  const navigate=async page=>{
   if(loading)return;if(!Number.isInteger(page)||page<1||page>pages){error(Error('请输入 1～'+pages+' 之间的页码。'));return;}
   if((page-1)*pageSize===pageOffset)return;
   loading=true;renderPager();try{await onPage((page-1)*pageSize);}catch(e){error(e);}finally{loading=false;renderPager();}
  };
  prev.onclick=()=>navigate(Math.floor(pageOffset/pageSize));next.onclick=()=>navigate(Math.floor(pageOffset/pageSize)+2);jump.onclick=()=>navigate(Number(jumpInput.value));
  jumpInput.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();navigate(Number(jumpInput.value));}};
  const run=async fn=>{if(loading)return;loading=true;renderPager();try{await fn();}catch(e){error(e);}finally{loading=false;renderPager();}};
  const query=()=>{const params=new URLSearchParams(scope());for(const [k,v]of Object.entries(applied)){if(!v)continue;params.set(k,k.startsWith('created_')?new Date(v).toISOString():v);}return params;};
  const save=()=>{try{localStorage.setItem(key,JSON.stringify(applied));}catch{}};
  const applyFilters=()=>run(async()=>{
   if(fields.created_after.value&&fields.created_before.value&&fields.created_after.value>fields.created_before.value)throw Error('开始时间不能晚于结束时间。');
   applied=Object.fromEntries(Object.entries(fields).map(([k,e])=>[k,e.value]));save();await onChange();
  });
  form.onsubmit=e=>{e.preventDefault();applyFilters();};
  // Discrete choices apply immediately, so the visible selection always matches
  // the requested history. Text/date fields remain drafts until explicitly applied.
  for(const id of ['status','review','quality_status','sort'])fields[id].onchange=()=>applyFilters();
  reset.onclick=()=>run(async()=>{applied={review:'unreviewed',sort:'created_desc'};fill();save();await onChange();});
  if(onDelete){const remove=button('批量删除筛选结果');remove.className='history-delete';remove.onclick=()=>run(async()=>{
   if(!applied.name_prefix)throw Error('请先填写任务名称开头并应用筛选，再批量删除。');
   const ids=[];let total=0;
   for(let offset=0;;offset+=50){const params=query();params.set('limit','50');params.set('offset',String(offset));const data=await api('/v1/idv2v/jobs?'+params);total=data.total;
    if(total>500)throw Error('匹配超过500条，请缩小筛选范围后删除。');ids.push(...data.items.map(r=>r.id));if(ids.length>=total||!data.items.length)break;
   }
   if(!ids.length)throw Error('当前筛选没有可删除的任务。');
   if(!confirm('删除当前筛选的 '+ids.length+' 个任务？名称开头：'+applied.name_prefix+'。排队中和执行中的任务将跳过；保留媒体文件和删除记录。'))return;
   const result=await api('/v1/idv2v/jobs/bulk-delete',{method:'POST',body:JSON.stringify({name_prefix:applied.name_prefix,job_ids:ids})});
   onDelete(result.deleted_ids);await onChange();document.getElementById('status').textContent='已删除 '+result.deleted_count+' 个任务，跳过 '+result.skipped_count+' 个任务。';
  });}
  return {query,pageSize,get loading(){return loading;},summary(data,offset=0){count.textContent=({unreviewed:'未手动评审',reviewed:'已手动评审',all:'全部评审状态'}[applied.review]||'全部评审状态')+' · 匹配 '+data.total+' 个任务';pageOffset=data.offset??offset;total=data.total;pages=Math.max(1,Math.ceil(total/pageSize));jumpInput.value=String(Math.floor(pageOffset/pageSize)+1);renderPager();},caption(row){
   const reviewed=!!row.reviewed_at||['accepted','rejected'].includes(row.quality_status);
   const when=row.created_at?new Date(row.created_at).toLocaleString('zh-CN',{hour12:false}):'时间未知';
   return (reviewed?'已手动评审':'未手动评审')+' · '+(labels[row.quality_status]||'待评审')+' · 提交于 '+when;
  }};
 }
};
