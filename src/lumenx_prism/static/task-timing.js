"use strict";
window.PrismTiming={format(ms){let seconds=Math.round(ms/1000);const hours=Math.floor(seconds/3600);seconds%=3600;const minutes=Math.floor(seconds/60);seconds%=60;return (hours?hours+' 小时 ':'')+(minutes?minutes+' 分 ':'')+seconds+' 秒';},text(job){const t=job.execution_timing;if(t&&Number.isFinite(t.duration_ms))return (t.complete?'实际执行：':'已执行部分：')+this.format(t.duration_ms)+(t.complete?'':'（'+t.completed_executions+'/'+t.expected_executions+' 次）');if(job.status==='queued')return '实际执行：尚未执行';if(job.status==='running')return '实际执行：统计中，完成后显示';return '实际执行：暂无 ComfyUI 时间记录';}};

window.PrismTiming.waitText=function(job){
 if(job.status!=='queued')return '';
 if(job.scheduling_paused)return '已单独暂缓，需手动恢复';
 if(job.waiting_reason==='comfy_peer_unavailable')return '关联 ComfyUI 暂不可用，等待下一次检查';
 if(job.waiting_reason==='comfy_service_unavailable')return '推理服务连接异常，等待下一次检查';
 if(job.waiting_reason==='insufficient_vram'){
  const m=job.memory_wait;
  if(!m)return '等待显存复查';
  const format=b=>Number.isFinite(b)?(b/1024**3).toFixed(2)+' GiB':'未知';
  const checked=m.checked_at?new Date(m.checked_at):null;
  const time=checked&&Number.isFinite(checked.getTime())?' '+checked.toLocaleTimeString('zh-CN',{hour12:false}):'';
  const interval=Number.isFinite(m.check_interval_seconds)?'，每 '+m.check_interval_seconds+' 秒复查':'';
  return '等待显存复查（上次检查'+time+' 可用 '+format(m.available_bytes)+'，启动需 '+format(m.required_bytes)+interval+'）';
 }
 return job.phase==='waiting_for_resource'?'等待 GPU／ComfyUI 空闲':'';
};
