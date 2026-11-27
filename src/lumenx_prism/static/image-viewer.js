'use strict';
window.PrismImageViewer={
 mount(ids=['firstPreview','referencePreview']){
  const sources=ids.map(id=>document.getElementById(id)).filter(Boolean),dialog=document.createElement('dialog');dialog.className='prism-image-viewer';dialog.setAttribute('aria-label','图片放大查看');
  const bar=document.createElement('div');bar.className='viewer-toolbar';const title=document.createElement('strong');bar.append(title);
  const button=(label,fn)=>{const b=document.createElement('button');b.type='button';b.textContent=label;b.onclick=fn;bar.append(b);return b;};
  const stage=document.createElement('div');stage.className='viewer-stage';const picture=document.createElement('img');picture.draggable=false;stage.append(picture);
  const hint=document.createElement('p');hint.className='viewer-help';hint.textContent='滚轮或按钮缩放 · 拖动查看 · ← → 切换图片 · Esc 关闭';
  dialog.append(bar,stage,hint);document.body.append(dialog);
  let items=[],index=0,scale=1,x=0,y=0,drag=null,opener=null,fitMode=true,bodyOverflow='';
  const percent=document.createElement('span');percent.className='viewer-percent';percent.setAttribute('role','status');
  const render=()=>{picture.style.transform=`translate(${x}px,${y}px) scale(${scale})`;percent.textContent=Math.round(scale*100)+'%';};
  const fit=()=>{if(!picture.naturalWidth)return;scale=Math.min(1,Math.max(.001,Math.min((stage.clientWidth-24)/picture.naturalWidth,(stage.clientHeight-24)/picture.naturalHeight)));x=0;y=0;fitMode=true;render();};
  const zoom=(factor,px=0,py=0)=>{const next=Math.max(.001,Math.min(8,scale*factor)),ratio=next/scale;x=px-(px-x)*ratio;y=py-(py-y)*ratio;scale=next;fitMode=false;render();};
  const show=i=>{index=(i+items.length)%items.length;const source=items[index];title.textContent=source.alt+' · '+(index+1)+' / '+items.length;picture.alt=source.alt;picture.onload=fit;picture.src=source.currentSrc||source.src;drag=null;fitMode=true;};
  const prev=button('上一张',()=>show(index-1)),next=button('下一张',()=>show(index+1));
  button('缩小',()=>zoom(1/1.25));bar.append(percent);button('放大',()=>zoom(1.25));button('适应屏幕',fit);button('原尺寸',()=>{scale=1;x=0;y=0;fitMode=false;render();});button('关闭',()=>dialog.close());
  for(const source of sources){source.tabIndex=0;source.setAttribute('role','button');source.title='点击放大查看';source.classList.add('image-zoom-trigger');
   const open=()=>{items=sources.filter(e=>!e.hidden&&!!e.getAttribute('src'));if(!items.includes(source))return;opener=source;bodyOverflow=document.body.style.overflow;document.body.style.overflow='hidden';dialog.showModal();prev.disabled=next.disabled=items.length<2;show(items.indexOf(source));};
   source.onclick=open;source.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();open();}};
  }
  stage.onwheel=e=>{e.preventDefault();const rect=stage.getBoundingClientRect();zoom(e.deltaY<0?1.15:1/1.15,e.clientX-rect.left-rect.width/2,e.clientY-rect.top-rect.height/2);};
  stage.onpointerdown=e=>{if(e.button!==0)return;drag={id:e.pointerId,x:e.clientX,y:e.clientY};stage.setPointerCapture(e.pointerId);stage.classList.add('dragging');};
  stage.onpointermove=e=>{if(!drag||drag.id!==e.pointerId)return;x+=e.clientX-drag.x;y+=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;fitMode=false;render();};
  const stop=()=>{drag=null;stage.classList.remove('dragging');};stage.onpointerup=stage.onpointercancel=stage.onlostpointercapture=stop;
  dialog.onkeydown=e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();show(index+(e.key==='ArrowLeft'?-1:1));}};
  dialog.onclick=e=>{const r=dialog.getBoundingClientRect();if(e.target===dialog&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom))dialog.close();};
  dialog.onclose=()=>{document.body.style.overflow=bodyOverflow;stop();picture.removeAttribute('src');opener?.focus();};
  window.addEventListener('resize',()=>{if(dialog.open&&fitMode)fit();});
 }
};
