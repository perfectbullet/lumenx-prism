'use strict';
// Local image cropping only. Uploads and task submission remain owned by the page.
class PrismFaceCrop {
 constructor(canvas,applyButton,resetButton,status,onChange){
  Object.assign(this,{canvas,applyButton,resetButton,status,onChange,version:0,disabled:false});
  this.clear();
  const point=e=>{const r=canvas.getBoundingClientRect();return{x:Math.max(0,Math.min(canvas.width,(e.clientX-r.left)*canvas.width/r.width)),y:Math.max(0,Math.min(canvas.height,(e.clientY-r.top)*canvas.height/r.height))};};
  canvas.addEventListener('pointerdown',e=>{if(this.disabled||this.loading||!this.image)return;++this.version;e.preventDefault();this.start=point(e);this.box=null;this.applyButton.disabled=true;canvas.setPointerCapture(e.pointerId);this.draw();});
  const move=e=>{if(!this.start)return;const p=point(e);this.box={x:Math.min(p.x,this.start.x),y:Math.min(p.y,this.start.y),width:Math.abs(p.x-this.start.x),height:Math.abs(p.y-this.start.y)};this.applyButton.disabled=this.box.width<20||this.box.height<20;this.draw();};
  canvas.addEventListener('pointermove',move);
  canvas.addEventListener('pointerup',e=>{move(e);this.start=null;});
  canvas.addEventListener('pointercancel',()=>{this.start=null;this.box=null;this.applyButton.disabled=true;this.draw();});
  applyButton.onclick=()=>this.apply();resetButton.onclick=()=>this.reset();
 }
 clear(){++this.version;this.loading=false;this.image=null;this.originalBlob=null;this.originalMediaId=null;this.box=null;this.applied=null;this.start=null;this.applyButton.disabled=true;this.resetButton.disabled=true;this.canvas.getContext('2d').clearRect(0,0,this.canvas.width,this.canvas.height);}
 async load(blob,mediaId=null,saved=null){
  const version=++this.version,image=new Image(),url=URL.createObjectURL(blob);this.loading=true;
  try{image.src=url;await image.decode();}finally{URL.revokeObjectURL(url);if(version===this.version)this.loading=false;}
  if(version!==this.version)return false;
  this.image=image;this.originalBlob=blob;this.originalMediaId=mediaId;this.start=null;
  const scale=Math.min(1,1000/image.naturalWidth,1000/image.naturalHeight);
  this.canvas.width=Math.max(1,Math.round(image.naturalWidth*scale));this.canvas.height=Math.max(1,Math.round(image.naturalHeight*scale));
  this.applied=saved?structuredClone(saved):null;this.box=saved?{x:saved.x*this.canvas.width/image.naturalWidth,y:saved.y*this.canvas.height/image.naturalHeight,width:saved.width*this.canvas.width/image.naturalWidth,height:saved.height*this.canvas.height/image.naturalHeight}:null;
  this.applyButton.disabled=!this.box;this.resetButton.disabled=false;
  this.status.textContent=saved?'已恢复原图裁剪范围；下方预览为本任务实际参考脸。':'当前使用整张图片；请框选一张清晰的人脸，保留额头、下巴和少量边缘。';this.draw();return true;
 }
 draw(){if(!this.image)return;const c=this.canvas.getContext('2d');c.clearRect(0,0,this.canvas.width,this.canvas.height);c.drawImage(this.image,0,0,this.canvas.width,this.canvas.height);if(this.box){c.strokeStyle='#83b2ff';c.lineWidth=3;c.strokeRect(this.box.x,this.box.y,this.box.width,this.box.height);}}
 async apply(){
  if(this.disabled||this.loading||!this.image||!this.box||this.applyButton.disabled)return;
  const version=this.version,box=this.box,w=this.image.naturalWidth,h=this.image.naturalHeight;
  const x=Math.max(0,Math.round(box.x*w/this.canvas.width)),y=Math.max(0,Math.round(box.y*h/this.canvas.height));
  const width=Math.min(w-x,Math.round(box.width*w/this.canvas.width)),height=Math.min(h-y,Math.round(box.height*h/this.canvas.height));
  if(width<1||height<1)return;
  const out=document.createElement('canvas');out.width=width;out.height=height;out.getContext('2d').drawImage(this.image,x,y,width,height,0,0,width,height);
  const blob=await new Promise(resolve=>out.toBlob(resolve,'image/png'));
  if(!blob||version!==this.version||this.disabled)return;
  this.applied={x,y,width,height};this.status.textContent='已使用框选人脸：'+width+' × '+height+'。原图保留，提交时保存裁剪图。';
  this.onChange({blob,crop:structuredClone(this.applied),originalBlob:this.originalBlob,originalMediaId:this.originalMediaId});
 }
 reset(){if(this.disabled||this.loading||!this.image)return;++this.version;this.applied=null;this.box=null;this.start=null;this.applyButton.disabled=true;this.draw();this.status.textContent='已重置为当前图片的原图，可重新框选。';this.onChange({blob:this.originalBlob,crop:null,originalBlob:this.originalBlob,originalMediaId:this.originalMediaId});}
}
window.PrismFaceCrop=PrismFaceCrop;
