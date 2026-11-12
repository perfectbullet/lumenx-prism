const field = id => document.getElementById(id);
const statusLine = field('status');
// Same-origin session storage is shared with H3 pages; URL parameters never contain tokens.
try { field('token').value = sessionStorage.getItem('prism.images.serviceToken') || ''; } catch {}
field('token').addEventListener('change', () => {
  try { sessionStorage.setItem('prism.images.serviceToken', field('token').value.trim()); } catch {}
});

async function fetchWithToken(path, options = {}) {
  const headers = new Headers(options.headers);
  const token = field('token').value.trim();
  if (token) headers.set('Authorization', 'Bearer ' + token);
  return fetch(path, {...options, headers, cache: 'no-store'});
}

async function request(path, options = {}) {
  // Bound the whole response, including JSON download, not just response headers.
  const controller = new AbortController();
  const parent = options.signal;
  const abort = () => controller.abort();
  if (parent?.aborted) controller.abort();
  parent?.addEventListener('abort', abort, {once:true});
  const timer = setTimeout(abort, path === '/v1/videos/identity-detection/media' ? 660000 : options.body instanceof FormData ? 180000 : 30000);
  try {
    const response = await fetchWithToken(path, {...options, signal:controller.signal});
    const body = await response.json();
    if (!response.ok) throw new Error(body.detail?.code || JSON.stringify(body.detail) || String(response.status));
    return body;
  } catch(error) {
    if (controller.signal.aborted && !parent?.aborted) throw new Error('请求超时，请重试；已提交的任务仍在后台执行。');
    throw error;
  } finally {clearTimeout(timer);parent?.removeEventListener('abort',abort);}
}

function upload(path, input) {
  const data = new FormData();
  data.append('file', field(input).files[0]);
  return request(path, {method: 'POST', body: data});
}

let modelLoadSequence = 0;
let restoredModelId;

async function loadModels() {
  const sequence = ++modelLoadSequence;
  const select = field('model');
  select.disabled = true;
  const message = field('modelStatus');
  message.textContent = '正在读取模型配置…';
  try {
    const models = [];
    for (let offset = 0; offset <= 10000; offset += 100) {
      const page = await request('/v1/model-configs?limit=100&offset=' + offset);
      if (sequence !== modelLoadSequence) return;
      models.push(...page.items.filter(model => model.enabled && model.kind === 'video'
        && model.provider === 'insightface' && model.protocol === 'custom_http' && model.base_url));
      if (!page.has_more) break;
    }
    const selected = restoredModelId || select.value;
    select.replaceChildren(new Option('请选择模型', ''), ...models.map(model =>
      new Option(model.name + ' · ' + model.model, model.id)));
    if (models.some(model => model.id === selected)) select.value = selected;
    else if (restoredModelId) select.value = '';
    else if (models.length === 1) select.value = models[0].id;
    message.textContent = models.length ? '' : '暂无可用的 InsightFace 模型，请到模型配置页启用。';
  } catch (error) {
    if (sequence !== modelLoadSequence) return;
    select.replaceChildren(new Option('模型列表加载失败', ''));
    message.textContent = '请检查服务令牌后刷新模型列表。' + error.message;
  } finally {
    if (sequence === modelLoadSequence) select.disabled = false;
  }
}

field('model').addEventListener('change', () => { restoredModelId = undefined; });
field('reloadModels').addEventListener('click', loadModels);
field('token').addEventListener('change', loadModels);
loadModels();

const referenceErrors = {
  identity_video_duration_invalid: '视频上传未通过校验，尚未创建任务：请使用 2～150 秒视频。',
  h3_reference_decode_failed: '视频读取失败，尚未创建任务：请使用可正常播放的 MP4 / WebM 视频。',
  media_size_invalid: '素材超过上传大小限制，尚未创建任务：视频最多 128 MB，图片最多 20 MB。',
  identity_reference_no_face: '参考图中未检测到人脸。请换一张清晰的单人近景图。',
  identity_reference_multiple_faces: '参考图中检测到多张脸。请裁出要比对的目标人物后重新提交。',
  identity_reference_requires_single_face: '参考图须恰好检测到一张脸。请使用清晰的单人近景图。',
};

const labels = {
  matched: '匹配',
  suspected_mismatch: '疑似错脸',
  no_face: '未检测到人脸',
  multiple_faces: '检测到多张脸',
  unscorable_face: '检测到脸，无法比对',
};

function jumpButton(label, seconds) {
  const button = document.createElement('button');
  button.type = 'button';
  button.textContent = label;
  button.addEventListener('click', () => {
    for (const video of [field('preview'), field('annotated')]) {
      if (!Number.isFinite(video.duration)) continue;
      video.pause();
      video.currentTime = Math.min(seconds, video.duration);
    }
    field('comparison').scrollIntoView({block: 'nearest'});
  });
  return button;
}

let reviewJob;
let selectedRequest;
let pendingSubmission;
const h3VideoId = new URLSearchParams(location.search).get('video_media_id');
let videoMediaId = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(h3VideoId ?? '') ? h3VideoId : undefined;
let referenceMediaId;
let inputSource;
let originalReferenceMediaId;
let appliedCrop;

function updateInputSources() {
  field('videoSource').textContent = videoMediaId ? '使用已保存的视频：' + videoMediaId : '';
  field('referenceSource').textContent = referenceMediaId ? '使用已保存的参考图：' + referenceMediaId : '';
}
updateInputSources();

field('video').addEventListener('change', () => {
  inputSource=undefined;
  videoMediaId = undefined; pendingSubmission = undefined; updateInputSources();
  const file = field('video').files[0];
  if (file) previewBlob(field('inputVideo'), file);
});
field('reference').addEventListener('change', async () => {
  if(inputSource)delete inputSource.picture_number;
  referenceMediaId = undefined; pendingSubmission = undefined; updateInputSources();
  const file = field('reference').files[0];
  if (file) await editReference(file);
});

field('restoreInput').addEventListener('click', () => {
  if (pageBusy || !selectedRequest) return;
  deepLinkPending=false; ++sourceDetailSequence; sourceLoading=false; field('linkedSource').hidden=true;
  const input = selectedRequest;
  pendingSubmission = undefined;
  videoMediaId = input.video_media_id;
  referenceMediaId = input.reference_media_id;
  inputSource=input.source ? structuredClone(input.source) : undefined;
  field('characterName').value=input.source?.character_name || '';
  field('video').value = '';
  field('reference').value = '';
  field('threshold').value = input.threshold;
  restoredModelId = input.model_config_id;
  const model = field('model');
  model.value = restoredModelId;
  if (!model.value) field('modelStatus').textContent = '原模型当前不可用，请重新选择。';
  updateInputSources();
  refreshInputs().catch(error => { statusLine.textContent = error.message; });
  statusLine.textContent = '已恢复原输入，可替换素材或调整参数后提交新任务。';
});

function clearReview() {
  reviewJob = undefined;
  selectedRequest = undefined;
  field('restoreInput').disabled = true;
  field('review').hidden = true;
  field('calibrationLink').hidden=true;
  for (const video of [field('preview'), field('annotated')]) {
    if (video.getAttribute('src')) URL.revokeObjectURL(video.src);
    video.removeAttribute('src');
    video.load();
  }
}

let viewSequence = 0;
let viewController;
let pollTimer;
let activeJobId;
let mediaSequence = 0;
let mediaController;
function stopMedia() {++mediaSequence;mediaController?.abort();}
function beginView(id) {
  ++viewSequence;clearTimeout(pollTimer);viewController?.abort();stopMedia();
  viewController = new AbortController();activeJobId=id;
  field('refreshCurrent').disabled=!id;
  clearReview();field('result').textContent='';
  return viewSequence;
}
async function loadVideo(element, id, sequence, signal) {
  if (!id) return false;
  const controller=new AbortController();
  const abort=()=>controller.abort();
  signal.addEventListener('abort',abort,{once:true});if(signal.aborted)controller.abort();
  const timer=setTimeout(abort,30000);
  try {
    const response=await fetchWithToken('/v1/media/'+encodeURIComponent(id)+'/download',{signal:controller.signal});
    if(!response.ok)throw Error('视频读取失败：'+response.status);
    const blob=await response.blob();
    if(sequence!==viewSequence || signal.aborted)return false;
    previewBlob(element,blob);return true;
  } finally {clearTimeout(timer);signal.removeEventListener('abort',abort);}
}
async function loadResultVideos(job, sequence) {
  stopMedia();mediaController=new AbortController();const signal=mediaController.signal,mediaVersion=mediaSequence;
  const artifact=job.result?.artifacts?.[0];
  field('retryVideos').hidden=true;field('previewStatus').textContent='正在加载视频，检测报告已可查看…';
  const loaded=await Promise.allSettled([
    loadVideo(field('preview'),job.request?.video_media_id,sequence,signal),
    loadVideo(field('annotated'),artifact?.id,sequence,signal),
  ]);
  if(sequence!==viewSequence || mediaVersion!==mediaSequence || signal.aborted)return;
  const missing=loaded.some((item,index)=>(index===0||artifact)&&(item.status!=='fulfilled'||!item.value));
  field('retryVideos').hidden=!missing;
  field('previewStatus').textContent=missing?'部分视频加载失败或超时。报告不受影响，可点击重试加载视频。':artifact?'点击采样时间可在两段视频中定位同一画面。':'这条历史任务没有标注视频，可用原素材重新检测。';
}
field('retryVideos').addEventListener('click',()=>{if(reviewJob)loadResultVideos(reviewJob,viewSequence);});

const taskLabels = {queued: '排队中', running: '处理中', succeeded: '成功', failed: '失败'};

let historyOffset = 0;
let historySequence = 0;
const historyLimit = 6;
async function loadHistory() {
  const sequence = ++historySequence;
  const status = field('historyStatus');
  try {
    const query = new URLSearchParams({type:'identity_detection', limit:historyLimit, offset:historyOffset});
    if (field('historyFilter').value) query.set('status', field('historyFilter').value);
    const result = await request('/v1/jobs?' + query);
    if (sequence !== historySequence) return;
    field('historyList').replaceChildren(...result.items.map(job => {
      const button = document.createElement('button');
      button.type = 'button';
      const title = document.createElement('strong');
      title.textContent = job.display_title || '人物检测 · ' + job.id.slice(0, 8);
      const info = document.createElement('small');
      info.textContent = new Date(job.created_at).toLocaleString('zh-CN', {hour12:false}) + ' · ' + (taskLabels[job.status] ?? job.status);
      button.append(title, info);
      button.title = '任务编号：' + job.id;
      button.setAttribute('aria-current', String(field('jobId').value === job.id));
      button.addEventListener('click', () => openJob(job.id));
      return button;
    }));
    status.textContent = '第 ' + (historyOffset / historyLimit + 1) + ' 页 · 共 ' + result.total + ' 条';
    field('historyPrev').disabled = historyOffset === 0;
    field('historyNext').disabled = !result.has_more;
  } catch (error) {
    if (sequence === historySequence) status.textContent = '读取任务列表失败：' + error.message;
  }
}
field('historyFilter').addEventListener('change', () => { historyOffset = 0; loadHistory(); });
field('historyPrev').addEventListener('click', () => { historyOffset = Math.max(0, historyOffset - historyLimit); loadHistory(); });
field('historyNext').addEventListener('click', () => { historyOffset += historyLimit; loadHistory(); });

field('refreshHistory').addEventListener('click', loadHistory);
field('token').addEventListener('change', loadHistory);
loadHistory();

function showJob(job, sequence) {
  selectedRequest = job.request;
  field('restoreInput').disabled = pageBusy || !selectedRequest;
  statusLine.textContent = (taskLabels[job.status] ?? job.status) + ' · 任务编号：' + job.id;
  field('result').textContent = JSON.stringify(job.result ?? {error_code: job.error_code}, null, 2);
  if (referenceErrors[job.error_code]) statusLine.textContent += ' · ' + referenceErrors[job.error_code];
  field('calibrationLink').hidden=job.status!=='succeeded';
  field('calibrationLink').href='/tools/identity-calibration?source_detection_job_id='+encodeURIComponent(job.id);
  if (!job.result?.samples) return;

  const {samples, anomaly_intervals: intervals, sample_interval_seconds: cadence} = job.result;
  const noFace = samples.filter(sample => sample.status === 'no_face').length;
  const mismatched = samples.filter(sample => sample.status === 'suspected_mismatch').length;
  const matched = samples.filter(sample => sample.status === 'matched').length;
  const scores = samples.filter(sample => sample.status === 'matched' && Number.isFinite(sample.similarity))
    .map(sample => sample.similarity);
  const range = scores.length ? '。匹配帧相似度 ' + Math.min(...scores).toFixed(3) + '～' + Math.max(...scores).toFixed(3) : '';
  field('summary').textContent = '每 ' + cadence + ' 秒抽样一次。' + samples.length + ' 个采样点，'
    + matched + ' 个匹配，' + mismatched + ' 个疑似错脸，' + noFace + ' 个无脸，' + (samples.length - matched - mismatched - noFace) + ' 个无法评分' + range
    + '。阈值 ' + (job.request?.threshold ?? '未记录') + '。无脸表示该采样点未检测到脸。';

  if (job.result.reference_selection?.detected_faces > 1) {
    field('summary').textContent += ' 参考图检出 ' + job.result.reference_selection.detected_faces + ' 张脸，按中心与面积加权选取一张。';
  }

  field('intervals').replaceChildren(...(intervals.length ? intervals : [null]).map(interval => {
    const item = document.createElement('li');
    if (interval) {
      item.append(jumpButton(interval.start_seconds + '～' + interval.end_seconds + ' 秒', interval.start_seconds));
      item.append(' ' + (labels[interval.status] ?? interval.status));
    } else {
      item.textContent = '本次采样未发现待复核区间。';
    }
    return item;
  }));
  field('samples').replaceChildren(...samples.map(sample => {
    const row = document.createElement('tr');
    row.insertCell().append(jumpButton(sample.timestamp_seconds + ' 秒', sample.timestamp_seconds));
    row.insertCell().textContent = labels[sample.status] ?? sample.status;
    row.insertCell().textContent = Number.isFinite(sample.similarity) ? sample.similarity.toFixed(3) : '—';
    return row;
  }));
  reviewJob = job;
  const artifact = job.result.artifacts?.[0];
  field('rerun').hidden = Boolean(artifact);
  field('review').hidden = false;
  loadResultVideos(job, sequence);
}

let pageBusy = false;
const formDisabledState = new Map();
function setBusy(busy) {
  pageBusy = busy;
  for (const form of [field('detection')]) {
    for (const control of form.elements) {
      if(busy){formDisabledState.set(control,control.disabled);control.disabled=true;}
      else control.disabled=formDisabledState.get(control) ?? false;
    }
  }
  if(!busy)formDisabledState.clear();
  field('restoreInput').disabled=busy||!selectedRequest;
  field('rerun').disabled=busy;
}

field('lookup').addEventListener('submit', event => {
  event.preventDefault();
  openJob(field('jobId').value.trim());
});

async function openJob(id) {
  if (!id) return;
  const sequence=beginView(id);field('jobId').value=id;
  statusLine.textContent='正在读取检测任务…';
  await refreshJob(id,sequence);
}
async function refreshJob(id,sequence) {
  try {
    const job=await request('/v1/jobs/'+encodeURIComponent(id),{signal:viewController.signal});
    if(sequence!==viewSequence)return;
    if(job.type!=='identity_detection')throw Error('请输入人物一致性检测任务 ID。');
    observeJob(job,sequence);
  } catch(error) {
    if(sequence!==viewSequence)return;
    statusLine.textContent='任务状态读取失败：'+error.message+' 可刷新当前任务重试。';
    pollTimer=setTimeout(()=>refreshJob(id,sequence),5000);
  }
}
function observeJob(job,sequence) {
  if(sequence!==viewSequence)return;
  activeJobId=job.id;field('jobId').value=job.id;field('refreshCurrent').disabled=false;
  for(const button of field('historyList').querySelectorAll('button'))button.setAttribute('aria-current',String(button.title==='任务编号：'+job.id));
  showJob(job,sequence);
  if(job.status==='queued'||job.status==='running') {
    statusLine.textContent+=' · 后台执行中，可切换其他任务或离开页面。';
    pollTimer=setTimeout(()=>refreshJob(job.id,sequence),2000);
  } else loadHistory();
}
field('refreshCurrent').addEventListener('click',()=>{if(activeJobId)openJob(activeJobId);});
function acceptedSubmission(job,sequence) {
  field('submissionStatus').textContent='已提交 · 任务编号：'+job.id+'。任务在后台执行，可继续操作。';
  field('viewSubmitted').hidden=false;field('viewSubmitted').onclick=()=>openJob(job.id);
  // A response arriving after a user switched history must never steal the selected view.
  if(sequence===viewSequence)observeJob(job,sequence);
  loadHistory();
}

field('rerun').addEventListener('click', async () => {
  const payload = reviewJob?.request;
  if (!payload || pageBusy) return;
  setBusy(true);
  const sequence=beginView();
  try {
    const job = await request('/v1/videos/identity-detection/jobs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Idempotency-Key': PrismRequests.createRequestId()},
      body: JSON.stringify(payload),
    });
    acceptedSubmission(job,sequence);
  } catch (error) {
    field('submissionStatus').textContent=referenceErrors[error.message] || error.message;
    if(sequence===viewSequence)statusLine.textContent=referenceErrors[error.message] || error.message;
  } finally {
    setBusy(false);
  }
});

field('detection').addEventListener('input', () => { pendingSubmission = undefined; });
field('detection').addEventListener('submit', async event => {
  event.preventDefault();
  if (sourceLoading) { statusLine.textContent = '来源素材正在载入，请稍候再提交。'; return; }
  if (pageBusy || !field('model').value || field('model').disabled) return;
  if ((!videoMediaId && !field('video').files.length) || (!referenceMediaId && !referenceBlob && !field('reference').files.length)) {
    statusLine.textContent = '请选择分镜视频和角色参考图。';
    return;
  }
  setBusy(true);
  const sequence=beginView();
  try {
    if (!pendingSubmission) {
      statusLine.textContent = '上传素材…';
      const videoId = videoMediaId || (await upload('/v1/videos/identity-detection/media', 'video')).id;
      let referenceId = referenceMediaId;
      if (!referenceId) {
        const data = new FormData();
        data.append('file', referenceBlob || field('reference').files[0], 'reference.png');
        referenceId = (await request('/v1/media', {method:'POST', body:data})).id;
      }
      let originalId=originalReferenceMediaId;
      if(!originalId && appliedCrop){
        const data=new FormData();data.append('file',originalReference,'original-reference.png');
        originalId=(await request('/v1/media',{method:'POST',body:data})).id;
        originalReferenceMediaId=originalId;
      }
      if(!originalId)originalId=referenceId;
      const provenance={...(inputSource || {origin:'upload'}),original_reference_media_id:originalId,
        crop_box:appliedCrop || null,character_name:field('characterName').value.trim()};
      pendingSubmission = {
        key: PrismRequests.createRequestId(),
        body: JSON.stringify({
          video_media_id: videoId,
          reference_media_id: referenceId,
          model_config_id: field('model').value.trim(),
          threshold: Number(field('threshold').value),
          source:provenance,
        }),
      };
    }
    const submitted = await request('/v1/videos/identity-detection/jobs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Idempotency-Key': pendingSubmission.key},
      body: pendingSubmission.body,
    });
    acceptedSubmission(submitted,sequence);
    pendingSubmission = undefined;
  } catch (error) {
    field('submissionStatus').textContent=referenceErrors[error.message] || error.message;
    if(sequence===viewSequence)statusLine.textContent=referenceErrors[error.message] || error.message;
  } finally {
    setBusy(false);
  }
});

// Source previews stay independent from result previews. Revoke old URLs on replacement.
function previewBlob(element, blob) {
  if (element.src?.startsWith('blob:')) URL.revokeObjectURL(element.src);
  element.src = URL.createObjectURL(blob);
  element.hidden = false;
}
async function mediaBlob(id) {
  const response = await fetchWithToken('/v1/media/' + encodeURIComponent(id) + '/download');
  if (!response.ok) throw new Error('素材加载失败（' + response.status + '），请检查服务访问设置。');
  return response.blob();
}
let referenceBlob;
let originalReference;
let referenceImage;
let referenceSequence = 0;
let cropBox;
let dragStart;
const canvas = field('cropCanvas');
function drawCrop() {
  if (!referenceImage) return;
  const context = canvas.getContext('2d');
  context.drawImage(referenceImage, 0, 0, canvas.width, canvas.height);
  if (cropBox) { context.strokeStyle = '#83b2ff'; context.lineWidth = 3; context.strokeRect(cropBox.x, cropBox.y, cropBox.w, cropBox.h); }
}
async function editReference(blob) {
  const sequence = ++referenceSequence;
  const image = new Image();
  const url = URL.createObjectURL(blob);
  try { image.src = url; await image.decode(); } finally { URL.revokeObjectURL(url); }
  if (sequence !== referenceSequence) return;
  originalReferenceMediaId=undefined;appliedCrop=undefined;
  originalReference = blob; referenceBlob = blob; referenceImage = image; cropBox = undefined;
  const scale = Math.min(1, 1000 / image.naturalWidth);
  canvas.width = Math.round(image.naturalWidth * scale); canvas.height = Math.round(image.naturalHeight * scale);
  field('cropEditor').hidden = false; field('applyCrop').disabled = true;
  field('cropStatus').textContent = '当前使用整张图片；多人或三栏参考卡请框选目标人脸。';
  previewBlob(field('referencePreview'), blob); drawCrop();
}
function point(event) {
  const rect = canvas.getBoundingClientRect();
  return {x:Math.max(0, Math.min(canvas.width, (event.clientX-rect.left)*canvas.width/rect.width)), y:Math.max(0, Math.min(canvas.height, (event.clientY-rect.top)*canvas.height/rect.height))};
}
canvas.addEventListener('pointerdown', event => { if (pageBusy || !referenceImage) return; dragStart = point(event); canvas.setPointerCapture(event.pointerId); });
canvas.addEventListener('pointermove', event => {
  if (!dragStart) return;
  const p = point(event); cropBox = {x:Math.min(p.x,dragStart.x), y:Math.min(p.y,dragStart.y), w:Math.abs(p.x-dragStart.x), h:Math.abs(p.y-dragStart.y)};
  drawCrop(); field('applyCrop').disabled = cropBox.w < 20 || cropBox.h < 20;
});
for (const name of ['pointerup','pointercancel']) canvas.addEventListener(name, () => { dragStart = undefined; });
field('applyCrop').addEventListener('click', async () => {
  if (!cropBox || pageBusy) return;
  const sequence = referenceSequence;
  const output = document.createElement('canvas');
  const scale = referenceImage.naturalWidth / canvas.width;
  output.width = Math.round(cropBox.w * scale); output.height = Math.round(cropBox.h * scale);
  output.getContext('2d').drawImage(referenceImage, cropBox.x*scale, cropBox.y*scale, cropBox.w*scale, cropBox.h*scale, 0, 0, output.width, output.height);
  const blob = await new Promise(resolve => output.toBlob(resolve, 'image/png'));
  if (!blob || sequence !== referenceSequence) return;
  appliedCrop={x:cropBox.x*scale,y:cropBox.y*scale,width:cropBox.w*scale,height:cropBox.h*scale};
  referenceBlob = blob; referenceMediaId = undefined; pendingSubmission = undefined;
  previewBlob(field('referencePreview'), blob); updateInputSources();
  field('cropStatus').textContent = '已选择参考脸：' + output.width + ' × ' + output.height + '。提交时保存为新素材，保留原图。';
});
field('resetCrop').addEventListener('click', async () => {const id=originalReferenceMediaId; referenceMediaId=undefined;pendingSubmission=undefined;await editReference(originalReference);originalReferenceMediaId=id;updateInputSources();});
async function refreshInputs() {
  if (videoMediaId) previewBlob(field('inputVideo'), await mediaBlob(videoMediaId));
  if (referenceMediaId){
    const finalId=referenceMediaId, provenance=structuredClone(inputSource || {});
    const originalId=provenance.original_reference_media_id || finalId;
    await editReference(await mediaBlob(originalId));originalReferenceMediaId=originalId;
    appliedCrop=provenance.crop_box;
    if(appliedCrop){const scale=canvas.width/referenceImage.naturalWidth;cropBox={x:appliedCrop.x*scale,y:appliedCrop.y*scale,w:appliedCrop.width*scale,h:appliedCrop.height*scale};drawCrop();previewBlob(field('referencePreview'),await mediaBlob(finalId));referenceBlob=await mediaBlob(finalId);field('cropStatus').textContent='已恢复保存的参考脸及原图裁剪位置。';}
  }
}
field('syncPlay').addEventListener('click', async () => {
  const a = field('preview'), b = field('annotated');
  if (!a.src || !b.src) return;
  b.currentTime = a.currentTime;
  if (!a.paused || !b.paused) { a.pause(); b.pause(); }
  else await Promise.allSettled([a.play(), b.play()]);
});
let sourceLoading = false;
let sourceOffset = 0;
let sourceSequence = 0;
let sourceDetailSequence = 0;
const sourceUrls = [];
async function loadSources() {
  const sequence = ++sourceSequence;
  const query = new URLSearchParams({type:'video_generation',video_mode:'ref2va',status:'succeeded',limit:10,offset:sourceOffset});
  if (field('sourceSearch').value.trim()) query.set('name_query',field('sourceSearch').value.trim());
  try {
    const result = await request('/v1/jobs?' + query);
    if (sequence !== sourceSequence) return;
    field('sourceJob').replaceChildren(new Option('请选择成功任务（当前结果）',''), ...result.items.map(j=>new Option(j.display_title || j.id,j.id)));
    field('sourcePrev').disabled = sourceOffset === 0;
    field('sourceNext').disabled = !result.has_more;
    field('sourcePage').textContent = '第 ' + (sourceOffset/10+1) + ' 页';
    field('sourceStatus').textContent = '选择当前成功结果；也支持从 Ref2VA 历史视频跳转载入对应版本。';
  } catch(error) { field('sourceStatus').textContent = error.message; }
}
field('sourceRefresh').addEventListener('click', () => {sourceOffset=0;loadSources();});
field('sourcePrev').addEventListener('click', () => {sourceOffset=Math.max(0,sourceOffset-10);loadSources();});
field('sourceNext').addEventListener('click', () => {sourceOffset+=10;loadSources();});
field('sourcePicker').addEventListener('toggle', () => {if(field('sourcePicker').open)loadSources();});
// Resolve the immutable version and verify media membership before restoring any references.
// This also works when the same stable H3 task ID has since been updated or is running again.
async function loadSource(id, revision, expectedVideoId) {
  const sequence = ++sourceDetailSequence;
  sourceLoading = true;
  field('linkedSource').hidden = false;
  field('linkedSourceStatus').textContent = '正在核对来源任务、结果版本与参考素材…';
  field('sourceReferences').replaceChildren(); sourceUrls.splice(0).forEach(URL.revokeObjectURL);
  inputSource=undefined;originalReferenceMediaId=undefined;appliedCrop=undefined;field('characterName').value='';
  referenceSequence++; referenceMediaId=undefined; referenceBlob=undefined;
  field('reference').value=''; field('cropEditor').hidden=true;
  videoMediaId=undefined; field('video').value=''; pendingSubmission=undefined;
  field('inputVideo').pause(); field('inputVideo').hidden=true;
  updateInputSources();
  try {
    const job = await request('/v1/jobs/' + encodeURIComponent(id));
    if (sequence !== sourceDetailSequence) return;
    if (job.type !== 'video_generation' || job.request?.engine !== 'standalone' || job.request?.mode !== 'ref2va')
      throw Error('来源不是新版 Ref2VA 视频任务，请重新选择来源。');
    const versionNumber = revision ?? (job.input_revision || 1);
    const versions = await request('/v1/videos/h3/ref2va/jobs/' + encodeURIComponent(id) + '/versions');
    if (sequence !== sourceDetailSequence) return;
    const version = versions.items.find(item => item.version === versionNumber);
    if (!version) throw Error('来源输入版本不存在，请回到 Ref2VA 重新打开该版视频。');
    const artifact = expectedVideoId
      ? version.result?.artifacts?.find(item => item.id === expectedVideoId)
      : version.result?.artifacts?.[0];
    if (!artifact) throw Error('该视频与指定任务版本不匹配，或此版本尚无视频；未载入其他版本的素材。');
    const blob = await mediaBlob(artifact.id);
    if (sequence !== sourceDetailSequence) return;
    videoMediaId = artifact.id; previewBlob(field('inputVideo'),blob); updateInputSources();
    inputSource={origin:'h3',h3_job_id:id,input_revision:versionNumber,reference_media_ids:version.request?.reference_media_ids || []};
    const title = version.request?.name || job.display_title || id;
    field('linkedSourceStatus').textContent = title + ' · 输入第 ' + versionNumber + ' 版 · 视频编号：' + artifact.id;
    statusLine.textContent = '视频已载入。请选择本次要检测的人物参考图，必要时框选人脸，再开始检测。';
    // Preserve Picture numbering; scene images are shown but never auto-selected as a person.
    const ids = version.request?.reference_media_ids || [];
    if (!ids.length) field('linkedSourceStatus').textContent += '。此版本没有图片参考，请自行上传清晰人物图。';
    let missing = 0;
    for (const [index,refId] of ids.entries()) {
      try {
        const refBlob = await mediaBlob(refId);
        if (sequence !== sourceDetailSequence) return;
        const button=document.createElement('button'); button.type='button';
        const image=document.createElement('img'); image.src=URL.createObjectURL(refBlob); sourceUrls.push(image.src); image.alt='Picture '+(index+1);
        button.append(image,document.createTextNode('选择 Picture '+(index+1)));
        button.setAttribute('aria-pressed','false');
        button.addEventListener('click', async () => {
          if(pageBusy || sequence !== sourceDetailSequence)return;
          referenceMediaId=undefined; field('reference').value=''; pendingSubmission=undefined;
          try {
            await editReference(refBlob);originalReferenceMediaId=refId;if(inputSource)inputSource.picture_number=index+1;
            if(sequence !== sourceDetailSequence)return;
            for(const other of field('sourceReferences').querySelectorAll('button'))other.setAttribute('aria-pressed',String(other===button));
            field('referenceSource').textContent = '已选择 Picture '+(index+1)+'；请核对目标人物并按需裁脸。';
          } catch(error) {statusLine.textContent='参考图加载失败：'+error.message;}
        });
        field('sourceReferences').append(button);
      } catch(error) {
        if(sequence !== sourceDetailSequence)return;
        missing++;
        const message=document.createElement('p');message.textContent='Picture '+(index+1)+' 加载失败，请刷新来源或自行上传。';field('sourceReferences').append(message);
      }
    }
    if (!missing) deepLinkPending=false;
    if (missing) statusLine.textContent = '视频已载入，但有 '+missing+' 张原参考图加载失败。请检查访问设置，或自行上传人物参考图。';
  } catch(error) {
    if(sequence===sourceDetailSequence){field('linkedSourceStatus').textContent=error.message;statusLine.textContent='来源载入失败：'+error.message;}
  } finally {if(sequence===sourceDetailSequence)sourceLoading=false;}
}
field('sourceJob').addEventListener('change', () => {
  if(pageBusy)return;
  deepLinkPending=false;
  if(field('sourceJob').value)loadSource(field('sourceJob').value);
});
const sourceParameters = new URLSearchParams(location.search);
let deepLinkPending = sourceParameters.has('source_job_id');
async function loadLinkedSource() {
  const id=sourceParameters.get('source_job_id');
  const rawRevision=sourceParameters.get('input_revision');
  const revision=Number(rawRevision);
  const uuid=/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
  if(!uuid.test(id || '') || !/^[1-9][0-9]*$/.test(rawRevision || '') || !Number.isSafeInteger(revision) || !uuid.test(h3VideoId || '')) {
    videoMediaId=undefined; updateInputSources(); statusLine.textContent='来源链接不完整或格式不正确，请从 Ref2VA 重新打开，或自行选择来源任务。';return;
  }
  await loadSource(id, revision, h3VideoId);
}
field('token').addEventListener('change', () => {
  if(deepLinkPending && !pageBusy)loadLinkedSource();
});
field('video').addEventListener('change', () => {deepLinkPending=false;++sourceDetailSequence;sourceLoading=false;field('linkedSource').hidden=true;});
if(deepLinkPending)loadLinkedSource();
else refreshInputs().catch(error => {statusLine.textContent=error.message;});

window.addEventListener('pagehide',()=>{++viewSequence;clearTimeout(pollTimer);viewController?.abort();stopMedia();});
