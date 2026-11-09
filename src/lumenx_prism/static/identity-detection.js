const field = id => document.getElementById(id);
const statusLine = field('status');

async function fetchWithToken(path, options = {}) {
  const headers = new Headers(options.headers);
  const token = field('token').value.trim();
  if (token) headers.set('Authorization', 'Bearer ' + token);
  return fetch(path, {...options, headers, cache: 'no-store'});
}

async function request(path, options = {}) {
  const response = await fetchWithToken(path, options);
  const body = await response.json();
  if (!response.ok) {
    throw new Error(body.detail?.code || JSON.stringify(body.detail) || String(response.status));
  }
  return body;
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

function updateInputSources() {
  field('videoSource').textContent = videoMediaId ? '使用已保存的视频：' + videoMediaId : '';
  field('referenceSource').textContent = referenceMediaId ? '使用已保存的参考图：' + referenceMediaId : '';
}
updateInputSources();

field('video').addEventListener('change', () => { videoMediaId = undefined; updateInputSources(); });
field('reference').addEventListener('change', () => { referenceMediaId = undefined; updateInputSources(); });

field('restoreInput').addEventListener('click', () => {
  if (pageBusy || !selectedRequest) return;
  const input = selectedRequest;
  pendingSubmission = undefined;
  videoMediaId = input.video_media_id;
  referenceMediaId = input.reference_media_id;
  field('video').value = '';
  field('reference').value = '';
  field('threshold').value = input.threshold;
  restoredModelId = input.model_config_id;
  const model = field('model');
  model.value = restoredModelId;
  if (!model.value) field('modelStatus').textContent = '原模型当前不可用，请重新选择。';
  updateInputSources();
  statusLine.textContent = '已恢复原输入，可替换素材或调整参数后提交新任务。';
});

function clearReview() {
  reviewJob = undefined;
  selectedRequest = undefined;
  field('restoreInput').disabled = true;
  field('review').hidden = true;
  for (const video of [field('preview'), field('annotated')]) {
    if (video.getAttribute('src')) URL.revokeObjectURL(video.src);
    video.removeAttribute('src');
    video.load();
  }
}

async function loadVideo(element, id) {
  if (!id) return false;
  const response = await fetchWithToken('/v1/media/' + encodeURIComponent(id) + '/download');
  if (!response.ok) return false;
  element.src = URL.createObjectURL(await response.blob());
  return true;
}

const taskLabels = {queued: '排队中', running: '处理中', succeeded: '成功', failed: '失败'};

async function loadHistory() {
  const status = field('historyStatus');
  try {
    const result = await request('/v1/jobs?type=identity_detection&limit=20');
    field('historyList').replaceChildren(...result.items.map(job => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = new Date(job.created_at).toLocaleString() + ' · ' + (taskLabels[job.status] ?? job.status);
      button.title = job.id;
      button.addEventListener('click', () => openJob(job.id));
      return button;
    }));
    status.textContent = result.items.length ? '最近 ' + result.items.length + ' 条任务' : '暂无任务';
  } catch (error) {
    status.textContent = '读取任务列表失败：' + error.message;
  }
}

field('refreshHistory').addEventListener('click', loadHistory);
field('token').addEventListener('change', loadHistory);
loadHistory();

async function showJob(job) {
  selectedRequest = job.request;
  field('restoreInput').disabled = !selectedRequest;
  statusLine.textContent = job.id + ' · ' + job.status;
  field('result').textContent = JSON.stringify(job.result ?? {error_code: job.error_code}, null, 2);
  if (referenceErrors[job.error_code]) statusLine.textContent += ' · ' + referenceErrors[job.error_code];
  if (!job.result?.samples) return;

  const {samples, anomaly_intervals: intervals, sample_interval_seconds: cadence} = job.result;
  const matched = samples.filter(sample => sample.status === 'matched').length;
  const scores = samples.filter(sample => sample.status === 'matched' && Number.isFinite(sample.similarity))
    .map(sample => sample.similarity);
  const range = scores.length ? '。匹配帧相似度 ' + Math.min(...scores).toFixed(3) + '～' + Math.max(...scores).toFixed(3) : '';
  field('summary').textContent = '每 ' + cadence + ' 秒抽样一次。' + samples.length + ' 个采样点，'
    + matched + ' 个匹配，' + (samples.length - matched) + ' 个待复核' + range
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
  field('previewStatus').textContent = '加载视频…';
  const loaded = await Promise.allSettled([
    loadVideo(field('preview'), job.request?.video_media_id),
    loadVideo(field('annotated'), artifact?.id),
  ]);
  const missing = loaded.some((item, index) => (index === 0 || artifact) && (item.status !== 'fulfilled' || !item.value));
  field('previewStatus').textContent = missing ? '部分视频加载失败。'
    : artifact ? '点击采样时间可在两段视频中定位同一画面。'
      : '这条历史任务没有标注视频，可用原素材重新检测。';
}

let pageBusy = false;
function setBusy(busy) {
  pageBusy = busy;
  for (const form of [field('detection'), field('lookup')]) {
    for (const control of form.elements) control.disabled = busy;
  }
}

field('lookup').addEventListener('submit', event => {
  event.preventDefault();
  openJob(field('jobId').value.trim());
});

async function openJob(id) {
  if (!id || pageBusy) return;
  field('jobId').value = id;
  setBusy(true);
  clearReview();
  field('result').textContent = '';
  try {
    const job = await request('/v1/jobs/' + encodeURIComponent(id));
    if (job.type !== 'identity_detection') throw new Error('请输入人物一致性检测任务 ID。');
    await showJob(job);
  } catch (error) {
    statusLine.textContent = error.message;
  } finally {
    setBusy(false);
  }
}

async function waitForJob(job) {
  while (job.status === 'queued' || job.status === 'running') {
    statusLine.textContent = job.id + ' · ' + job.status;
    await new Promise(resolve => setTimeout(resolve, 2000));
    job = await request('/v1/jobs/' + encodeURIComponent(job.id));
  }
  field('jobId').value = job.id;
  await showJob(job);
  await loadHistory();
}

field('rerun').addEventListener('click', async () => {
  const payload = reviewJob?.request;
  if (!payload || pageBusy) return;
  setBusy(true);
  clearReview();
  try {
    const job = await request('/v1/videos/identity-detection/jobs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Idempotency-Key': PrismRequests.createRequestId()},
      body: JSON.stringify(payload),
    });
    await waitForJob(job);
  } catch (error) {
    statusLine.textContent = error.message;
  } finally {
    setBusy(false);
  }
});

field('detection').addEventListener('input', () => { pendingSubmission = undefined; });
field('detection').addEventListener('submit', async event => {
  event.preventDefault();
  if (pageBusy || !field('model').value || field('model').disabled) return;
  if ((!videoMediaId && !field('video').files.length) || (!referenceMediaId && !field('reference').files.length)) {
    statusLine.textContent = '请选择分镜视频和角色参考图。';
    return;
  }
  setBusy(true);
  clearReview();
  field('result').textContent = '';
  try {
    if (!pendingSubmission) {
      statusLine.textContent = '上传素材…';
      const videoId = videoMediaId || (await upload('/v1/media/references/video', 'video')).id;
      const referenceId = referenceMediaId || (await upload('/v1/media', 'reference')).id;
      pendingSubmission = {
        key: PrismRequests.createRequestId(),
        body: JSON.stringify({
          video_media_id: videoId,
          reference_media_id: referenceId,
          model_config_id: field('model').value.trim(),
          threshold: Number(field('threshold').value),
        }),
      };
    }
    const submitted = await request('/v1/videos/identity-detection/jobs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'Idempotency-Key': pendingSubmission.key},
      body: pendingSubmission.body,
    });
    await waitForJob(submitted);
    pendingSubmission = undefined;
  } catch (error) {
    statusLine.textContent = error.message;
  } finally {
    setBusy(false);
  }
});
