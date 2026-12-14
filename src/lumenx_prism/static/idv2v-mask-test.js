'use strict';
const el = id => document.getElementById(id);
const media = ['source', 'original', 'candidate'].map(() => document.createElement('video'));
const panels = ['source', 'original', 'candidate'].map(id => el(id).getContext('2d'));
const mask = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
const controls = ['play', 'previous', 'next', 'timeline', 'frame', 'jump'];
let fps, count = 0, frame = 0, drawn = -1, generation = 0;
let timer, rendering = false, playing = false, localUrls = [];
let extracting = false, sampleSource = null, uploadedSource = null, extractionUrls = [];
let pendingSubmission = null, activePreparation = null, watchingPreparation = 0;
let historyOffset = 0, historyRequest = 0, nameEdited = false;
const historyLimit = 6;
const timeFormat = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});
try { el('token').value = sessionStorage.getItem('prism.images.serviceToken') || ''; } catch {}

function resetDefaultName() {
  if (nameEdited) return;
  const prompt = el('extract-prompt').value.trim();
  el('extract-name').value = prompt ? `${prompt} · ${timeFormat.format(new Date()).replaceAll('/', '-')}` : '';
}

el('extract-prompt').addEventListener('input', resetDefaultName);
el('extract-name').addEventListener('input', () => { nameEdited = Boolean(el('extract-name').value.trim()); });
el('extract-name').addEventListener('blur', resetDefaultName);
resetDefaultName();

function waitFor(video, event, start) {
  return new Promise((resolve, reject) => {
    function finish(error) {
      clearTimeout(deadline);
      video.removeEventListener(event, ready);
      video.removeEventListener('error', failed);
      if (error) reject(error); else resolve();
    }
    const ready = () => finish();
    const failed = () => finish(new Error('无法读取视频，请检查地址或编码。'));
    const deadline = setTimeout(failed, 12000);
    video.addEventListener(event, ready, {once: true});
    video.addEventListener('error', failed, {once: true});
    try { start(); } catch (error) { finish(error); }
  });
}

function playState(on) {
  playing = on;
  clearTimeout(timer);
  el('play').textContent = on ? '暂停' : '播放';
  if (on) schedule();
}

function schedule() {
  clearTimeout(timer);
  if (!playing || rendering) return;
  if (frame >= count - 1) { playState(false); return; }
  timer = setTimeout(() => move(frame + 1), 1000 / fps);
}

function move(target) {
  if (!count || !Number.isFinite(target)) return;
  frame = Math.min(count - 1, Math.max(0, Math.round(target)));
  el('frame').value = el('timeline').value = frame;
  el('timing').textContent = `${(frame / fps).toFixed(2)} 秒 · ${count} 帧 · ${fps} fps`;
  void render();
}

function draw() {
  if (drawn < 0) return;
  const {videoWidth: width, videoHeight: height} = media[0];
  const zoom = Number(el('zoom').value);
  const w = Math.round(width / zoom), h = Math.round(height / zoom);
  const x = Math.round((width - w) / 2);
  const y = Math.round((height - h) / 2);
  const region = [x, y, w, h, 0, 0, w, h];
  const mode = el('mode').value;
  const opacity = Number(el('opacity').value) / 100;
  el('opacity-control').hidden = mode !== 'overlay';
  panels.forEach((ctx, index) => {
    ctx.canvas.width = w;
    ctx.canvas.height = h;
    ctx.drawImage(media[mode === 'mask' ? index : 0], ...region);
    if (!index || mode === 'mask') return;
    mask.canvas.width = w;
    mask.canvas.height = h;
    mask.drawImage(media[index], ...region);
    const pixels = mask.getImageData(0, 0, w, h).data;
    const result = ctx.getImageData(0, 0, w, h);
    for (let i = 0; i < pixels.length; i += 4) {
      const inside = pixels[i] >= 128;
      if (mode === 'control' && !inside) {
        result.data[i] = result.data[i + 1] = result.data[i + 2] = 128;
      } else if (mode === 'overlay' && inside) {
        result.data[i] = result.data[i] * (1 - opacity) + 30 * opacity;
        result.data[i + 1] = result.data[i + 1] * (1 - opacity) + 220 * opacity;
        result.data[i + 2] = result.data[i + 2] * (1 - opacity) + 155 * opacity;
      }
    }
    ctx.putImageData(result, 0, 0);
  });
}

async function render() {
  if (rendering || !count) return;
  rendering = true;
  const token = generation;
  const target = frame;
  try {
    const time = (target + .25) / fps;
    await Promise.all(media.map(video => Math.abs(video.currentTime - time) < .0001
      ? Promise.resolve() : waitFor(video, 'seeked', () => { video.currentTime = time; })));
    if (token === generation) { drawn = target; draw(); }
  } catch (error) {
    if (token === generation) { el('status').textContent = error.message; playState(false); }
  } finally {
    rendering = false;
    if (count && (token !== generation || frame !== target)) void render();
    else schedule();
  }
}

async function load(urls, frameRate, start, description, downloads = {}) {
  const token = ++generation;
  const hasOriginal = Boolean(urls[1]);
  urls = [urls[0], urls[1] || urls[2], urls[2]];
  for (const [id, label] of Object.entries({
    original: downloads.originalLabel ?? '原蒙版',
    candidate: downloads.candidateLabel ?? '测试蒙版',
  })) {
    el(`${id}-caption`).textContent = label;
    el(id).setAttribute('aria-label', `${label}当前帧`);
  }
  el('original-panel').hidden = !hasOriginal;
  el('original-panel').parentElement.classList.toggle('is-single', !hasOriginal);
  playState(false);
  count = 0;
  drawn = -1;
  controls.forEach(id => { el(id).disabled = true; });
  el('sample').disabled = true;
  el('local-form').querySelector('button').disabled = true;
  el('status').textContent = '正在读取视频…';
  for (const [id, url] of Object.entries({'mask-download': downloads.mask, 'control-download': downloads.control})) {
    el(id).hidden = !url;
    if (url) el(id).href = url;
  }
  try {
    await Promise.all(media.map((video, index) => waitFor(video, 'loadeddata', () => { video.src = urls[index]; })));
    if (token !== generation) return;
    const first = media[0];
    if (!Number.isFinite(frameRate) || frameRate <= 0 ||
        media.some(v => v.videoWidth !== first.videoWidth || v.videoHeight !== first.videoHeight ||
          !Number.isFinite(v.duration) || Math.abs(v.duration - first.duration) >= .5 / frameRate)) {
      throw new Error('三段视频需要同尺寸、同帧率和同帧数。');
    }
    fps = frameRate;
    count = Math.round(first.duration * fps);
    if (!count) throw new Error('视频没有可用帧。');
    document.documentElement.style.setProperty('--frame-aspect', `${first.videoWidth} / ${first.videoHeight}`);
    el('timeline').max = el('frame').max = count - 1;
    controls.forEach(id => { el(id).disabled = false; });
    el('jump').disabled = count <= 108;
    el('status').textContent = description;
    move(start);
    return true;
  } catch (error) {
    if (token === generation) { count = 0; el('status').textContent = error.message; }
  } finally {
    if (token === generation) {
      el('sample').disabled = false;
      el('local-form').querySelector('button').disabled = false;
    }
  }
}

async function loadSample() {
  try {
    const response = await fetch('/static/idv2v-mask-test-sample.json', {cache: 'no-store'});
    if (!response.ok) throw new Error('样例暂不可用，可以载入本地视频。');
    const sample = await response.json();
    el('task').href = `/tools/idv2v-video?job=${encodeURIComponent(sample.job)}`;
    await load([sample.source, sample.original, sample.candidate], sample.fps, 108, sample.description,
      {
        mask: sample.candidate, control: sample.control,
        originalLabel: 'SAM3 原始蒙版', candidateLabel: 'Secret Panda 清理后蒙版',
      });
  } catch (error) { el('status').textContent = error.message; }
}

async function loadNavigation() {
  if (document.querySelector('[data-prism-navigation]')) return;
  try {
    const response = await fetch('/tools/idv2v-mask-test');
    if (!response.ok) return;
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const nav = page.querySelector('[data-prism-navigation]');
    if (nav) {
      nav.querySelector('a[href="/tools/idv2v-mask-test"]')?.setAttribute('aria-current', 'page');
      document.querySelector('.mask-lab header nav').replaceWith(nav);
      const stylesheet = page.querySelector('link[href^="/static/tool-navigation.css"]');
      if (stylesheet) document.head.append(stylesheet);
      if (page.querySelector('style')?.textContent.includes('label:has(#token)')) el('token').closest('label').hidden = true;
    }
  } catch { /* Keep the direct ID-V2V link when navigation is unavailable. */ }
}

el('local-form').addEventListener('submit', event => {
  event.preventDefault();
  const previousUrls = localUrls;
  localUrls = ['source', 'original', 'candidate'].map(id => URL.createObjectURL(el(`${id}-file`).files[0]));
  void load(localUrls, Number(el('fps').value), 0, '本地对比').finally(() => previousUrls.forEach(URL.revokeObjectURL));
});
el('sample').onclick = loadSample;
el('timeline').oninput = () => { playState(false); move(Number(el('timeline').value)); };
el('frame').onchange = () => { playState(false); move(Number(el('frame').value)); };
el('previous').onclick = () => { playState(false); move(frame - 1); };
el('next').onclick = () => { playState(false); move(frame + 1); };
el('jump').onclick = () => { playState(false); move(108); };
el('play').onclick = () => {
  if (!playing && frame === count - 1) move(0);
  playState(!playing);
};
['mode', 'opacity', 'zoom'].forEach(id => { el(id).oninput = draw; });


async function api(path, options = {}) {
  const headers = {...options.headers};
  const token = el('token').value.trim();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(path, {...options, headers, cache: 'no-store'});
  if (response.ok) return response;
  let detail;
  try { detail = (await response.json()).detail; } catch {}
  throw new Error(detail?.code || detail?.[0]?.msg || `请求失败（HTTP ${response.status}）`);
}
const jsonApi = async (path, options) => (await api(path, options)).json();
const extractStatus = text => { el('extract-status').textContent = text; };

async function getSampleSource() {
  const response = await fetch('/static/idv2v-mask-test-sample.json', {cache: 'no-store'});
  if (!response.ok) throw new Error('样例暂不可用。');
  const sample = await response.json();
  const row = await jsonApi(`/v1/idv2v/jobs/${encodeURIComponent(sample.job)}`);
  const source = row.reference_snapshot.find(item => item.id === row.request.source_video_media_id);
  if (!source) throw new Error('找不到样例原片。');
  return {...source, model_config_id: row.request.model_config_id};
}

el('use-sample-source').onclick = async () => {
  if (extracting) return;
  try {
    sampleSource = await getSampleSource();
    el('extract-video').value = '';
    extractStatus('已选择双人坐姿样例。');
  } catch (error) { extractStatus(error.message); }
};
el('extract-video').onchange = () => {
  sampleSource = null;
  uploadedSource = null;
  extractStatus(el('extract-video').files[0]?.name || '请选择源视频。');
};

async function videoUrl(artifact, urls) {
  const path = `/v1/media/${encodeURIComponent(artifact.id)}/download`;
  if (!el('token').value.trim()) return path;
  const url = URL.createObjectURL(await (await api(path)).blob());
  urls.push(url);
  return url;
}

async function showPreparation(id, watch) {
  let previousState;
  while (watch === watchingPreparation) {
    const row = await jsonApi(`/v1/idv2v/preparations/${encodeURIComponent(id)}`);
    if (watch !== watchingPreparation) return;
    if (!previousState && row.request.sam3_prompt) {
      el('extract-prompt').value = row.request.sam3_prompt;
      resetDefaultName();
    }
    const state = preparationStatus(row);
    if (previousState !== state) void loadHistory();
    previousState = state;
    if (row.status === 'succeeded') {
      const byRole = Object.fromEntries(row.result.artifacts.map(artifact => [artifact.role, artifact]));
      if (!byRole.normalized_source || !byRole.sam3_mask || !byRole.control_preview) {
        throw new Error('这条记录缺少可预览的 SAM3 黑白蒙版。');
      }
      const urls = [];
      const previousUrls = extractionUrls;
      try {
        const [source, candidate, control] = await Promise.all(
          [byRole.normalized_source, byRole.sam3_mask, byRole.control_preview].map(artifact => videoUrl(artifact, urls)));
        if (watch !== watchingPreparation) { urls.forEach(URL.revokeObjectURL); return; }
        const [num, den] = row.source_spec.fps.split('/').map(Number);
        const loaded = await load([source, null, candidate], num / den, 0, `SAM3 · ${row.request.sam3_prompt} · ${row.source_spec.frame_count} 帧`,
          {mask: candidate, control});
        if (watch !== watchingPreparation) { urls.forEach(URL.revokeObjectURL); return; }
        if (!loaded) throw new Error(el('status').textContent);
        extractionUrls = urls;
        previousUrls.forEach(URL.revokeObjectURL);
      } catch (error) {
        urls.forEach(URL.revokeObjectURL);
        throw error;
      }
      extractStatus(`已提取 ${row.source_spec.frame_count} 帧。`);
      return;
    }
    if (['failed', 'cancelled'].includes(row.status)) throw new Error(`提取失败（${row.error_code || row.status}）。`);
    extractStatus(row.phase === 'control_preparation' ? 'SAM3 正在提取蒙版…' :
      row.waiting_reason === 'insufficient_vram' ? '等待 GPU 显存…' : '已提交，正在等待执行…');
    await new Promise(resolve => setTimeout(resolve, 2500));
  }
}

async function extractionAction(run) {
  if (extracting) return;
  extracting = true;
  const fields = el('extract-form').querySelectorAll('button, input, select');
  fields.forEach(field => { if (field.id !== 'token') field.disabled = true; });
  try { await run(); }
  catch (error) { extractStatus(error.message); }
  finally { extracting = false; fields.forEach(field => { field.disabled = false; }); }
}

el('extract-form').onsubmit = event => {
  event.preventDefault();
  void extractionAction(async () => {
    const file = el('extract-video').files[0];
    if (!file && !sampleSource) throw new Error('请上传源视频或选择双人坐姿样例。');
    const prompt = el('extract-prompt').value.trim();
    if (!prompt) throw new Error('请输入 SAM3 分割提示词。');
    const profiles = (await jsonApi('/v1/idv2v/profiles')).items;
    const profile = profiles.find(item => item.id === sampleSource?.model_config_id && item.control_modes.includes('sam3_person'))
      || profiles.find(item => item.control_modes.includes('sam3_person'));
    if (!profile) throw new Error('当前没有可运行 SAM3 的配置。');
    if (file && uploadedSource?.file !== file) {
      extractStatus('正在上传并检查源视频…');
      const body = new FormData();
      body.append('file', file);
      uploadedSource = {file, media: await jsonApi('/v1/video-frames/media', {method: 'POST', body})};
    }
    const source = file ? uploadedSource.media : sampleSource;
    const rawFps = (source.fps || '').split('/').map(Number);
    const autoFps = rawFps[0] / rawFps[1] < 24.5 ? 24 : 25;
    const payload = {
      model_config_id: profile.id, source_video_media_id: source.id, control_mode: 'sam3_person',
      sam3_prompt: prompt,
      ...(nameEdited && el('extract-name').value.trim() ? {name: el('extract-name').value.trim()} : {}),
      preset: el('extract-preset').value === 'auto' ? (source.width >= source.height ? 'landscape' : 'portrait') : el('extract-preset').value,
      target_fps: el('extract-fps').value === 'auto' ? autoFps : Number(el('extract-fps').value),
    };
    const maxSeconds = profile.sam3_mask_test_max_seconds;
    if (source.duration_seconds > maxSeconds) {
      throw new Error(`原片长度不能超过 ${maxSeconds} 秒。`);
    }
    if (Math.round(source.duration_seconds * payload.target_fps) < profile.min_frames) {
      throw new Error(`所选帧率下至少需要 ${profile.min_frames} 帧。`);
    }
    const signature = JSON.stringify(payload);
    if (pendingSubmission?.signature !== signature) pendingSubmission = {
      signature, key: 'sam3-mask-test-' + Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-'),
    };
    const job = await jsonApi('/v1/idv2v/preparations', {
      method: 'POST', headers: {'Content-Type': 'application/json', 'Idempotency-Key': pendingSubmission.key},
      body: signature,
    });
    pendingSubmission = null;
    nameEdited = false;
    resetDefaultName();
    const url = new URL(location.href);
    url.searchParams.set('preparation', job.id);
    history.replaceState(null, '', url);
    historyOffset = 0;
    watchPreparation(job.id);
  });
};

function preparationStatus(row) {
  if (row.waiting_reason === 'insufficient_vram' || row.phase === 'waiting_for_memory') return '等待显存';
  return {queued: '排队中', running: '提取中', succeeded: '已完成', failed: '失败', cancelled: '已取消'}[row.status] || row.status;
}

async function loadHistory() {
  const serial = ++historyRequest;
  const offset = historyOffset;
  const refresh = el('history-refresh');
  refresh.disabled = true;
  try {
    const page = await jsonApi(`/v1/idv2v/preparations?mask_tests_only=true&limit=${historyLimit}&offset=${offset}`);
    if (serial !== historyRequest) return;
    const items = page.items.map(row => {
      const item = document.createElement('li');
      const link = document.createElement('a');
      const url = new URL('/tools/idv2v-mask-test', location.origin);
      url.searchParams.set('preparation', row.id);
      link.href = url.href;
      if (row.id === activePreparation) link.setAttribute('aria-current', 'true');
      const name = document.createElement('span');
      name.textContent = row.display_title || row.request.name || row.request.sam3_prompt;
      name.title = name.textContent;
      const time = document.createElement('time');
      time.dateTime = row.created_at;
      time.textContent = timeFormat.format(new Date(row.created_at));
      const status = document.createElement('span');
      status.textContent = preparationStatus(row);
      const id = document.createElement('code');
      id.textContent = row.id;
      link.append(name, time, id, status);
      item.append(link);
      return item;
    });
    el('history-list').replaceChildren(...items);
    el('history-status').textContent = page.total ? `${page.total} 条 · 最新在前` : '暂无提取任务';
    el('history-pages').hidden = page.total <= historyLimit;
    el('history-page').textContent = `${Math.floor(offset / historyLimit) + 1} / ${Math.ceil(page.total / historyLimit)}`;
    el('history-prev').disabled = offset === 0;
    el('history-next').disabled = offset + historyLimit >= page.total;
  } catch (error) {
    if (serial === historyRequest) el('history-status').textContent = `读取失败 · ${error.message}`;
  } finally {
    if (serial === historyRequest) refresh.disabled = false;
  }
}

function watchPreparation(id) {
  activePreparation = id;
  const watch = ++watchingPreparation;
  void loadHistory();
  showPreparation(id, watch).catch(error => {
    if (watch === watchingPreparation) extractStatus(error.message);
  });
}

el('history-refresh').onclick = loadHistory;
el('history-prev').onclick = () => { historyOffset -= historyLimit; void loadHistory(); };
el('history-next').onclick = () => { historyOffset += historyLimit; void loadHistory(); };

void loadNavigation();
const preparation = new URLSearchParams(location.search).get('preparation');
if (preparation) watchPreparation(preparation);
else { void loadHistory(); void loadSample(); }
