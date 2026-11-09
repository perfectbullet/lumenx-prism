/* Load an existing work asset without requiring an episode edition or AI extraction. */
(async()=>{
const q=new URLSearchParams(location.search),variant=q.get('library_variant'),work=q.get('work_id');
if(!variant||!work)return;
try{
 await window.PrismWorkPickerReady;
 const [d,w]=await Promise.all([api('/v1/works/'+work+'/assets/'+variant+'/library').then(r=>r.json()),api('/v1/works/'+work).then(r=>r.json())]);
 const a=d.variant;$('assetType').value=a.kind;$('name').value=a.name;$('description').value=a.description;
 $('costume').value=a.costume||'';$('traits').value=(a.identity_traits||[]).join('\n');$('generationType').value=a.kind==='character'?'full_body':'image';
 sourceContext={work_id:work,asset_id:a.asset_id,variant_id:a.id};references=a.selected?[a.selected.media]:[];refLabel();updateAssetFields();useRecommendedSize();
 window.PrismSelectedWork={work,edition:'',episodes:[],library:true,title:w.title};
 const notice=document.createElement('p');notice.textContent='作品素材库：'+w.title+' · '+a.name+' · '+a.variant_name+'。生成结果自动归属此素材，可回素材库选用。';
 const link=document.createElement('a');link.textContent='返回素材库';link.href='/tools/assets?work='+work+'&variant='+variant;notice.append(' ',link);$('workSource').prepend(notice);
 await loadImageHistory();$('status').textContent='已载入作品素材与当前选图，可编辑描述后生成候选。';
}catch(e){$('status').textContent='素材载入失败：'+e.message;}
})();
