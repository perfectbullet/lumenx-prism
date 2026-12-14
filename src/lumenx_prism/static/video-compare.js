'use strict';

const form = document.getElementById('compareForm');
const token = document.getElementById('token');
const status = document.getElementById('status');
const result = document.getElementById('result');
const preview = document.getElementById('preview');
const download = document.getElementById('download');
const submit = form.querySelector('button');
const frameToggle = document.getElementById('frameToggle');
const frameStepper = document.getElementById('frameStepper');
const frameIndex = document.getElementById('frameIndex');
const framePrevious = document.getElementById('framePrevious');
const frameNext = document.getElementById('frameNext');
const frameRange = document.getElementById('frameRange');
const comparisonFps = 24;
const tokenKey = 'prism.images.serviceToken';
const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;
const messages = {
  unauthorized: '服务令牌无效，请检查后重试。',
  idv2v_job_not_found: '找不到该 ID-V2V 生成任务，请检查任务 ID。',
  remake_job_not_found: '找不到该 Remake 生成任务，请检查任务 ID。',
  idv2v_comparison_job_incomplete: 'ID-V2V 任务尚未成功完成。',
  remake_comparison_job_incomplete: 'Remake 任务尚未成功完成。',
  idv2v_comparison_output_missing: 'ID-V2V 任务缺少生成视频。',
  remake_comparison_output_missing: 'Remake 任务缺少生成视频。',
  video_comparison_source_mismatch: '这两个任务的原片不同，请选择使用同一原片的任务。',
  media_not_found: '任务关联的视频素材已不存在。',
  media_file_unavailable: '任务关联的视频文件不可用。',
  video_file_invalid: '原片无法读取。',
  video_comparison_encode_failed: '对比视频合成失败，请重试。',
  video_comparison_not_found: '找不到这条对比记录。',
  video_comparison_file_unavailable: '成片文件不可用，可用原任务 ID 重新合成。',
};
let url;
let frameCount = 0;
let selectedFrame = 0;

function setFrameMode(enabled) {
  frameStepper.hidden = !enabled;
  frameToggle.setAttribute('aria-expanded', String(enabled));
  frameToggle.textContent = enabled ? '退出逐帧' : '逐帧观看';
}

function showFrame(index) {
  selectedFrame = Math.max(0, Math.min(frameCount - 1, index));
  frameIndex.value = selectedFrame;
  framePrevious.disabled = selectedFrame === 0;
  frameNext.disabled = selectedFrame === frameCount - 1;
}

function seekFrame(index) {
  showFrame(index);
  preview.pause();
  // Seek inside the frame to avoid rounding onto the previous frame boundary.
  preview.currentTime = (selectedFrame + 0.5) / comparisonFps;
}

frameToggle.addEventListener('click', () => {
  const enabled = frameStepper.hidden;
  setFrameMode(enabled);
  if (enabled) seekFrame(Math.floor(preview.currentTime * comparisonFps));
});
framePrevious.addEventListener('click', () => seekFrame(selectedFrame - 1));
frameNext.addEventListener('click', () => seekFrame(selectedFrame + 1));

frameIndex.addEventListener('change', () => {
  seekFrame(frameIndex.value === '' ? selectedFrame : Math.trunc(frameIndex.valueAsNumber));
});
frameIndex.addEventListener('keydown', event => {
  if (event.key === 'Enter') {
    event.preventDefault();
    frameIndex.blur();
  }
});
preview.addEventListener('loadedmetadata', () => {
  frameToggle.disabled = frameCount < 1;
});
preview.addEventListener('seeked', () => {
  if (!frameStepper.hidden) showFrame(Math.floor(preview.currentTime * comparisonFps));
});
preview.addEventListener('play', () => setFrameMode(false));

try { token.value = sessionStorage.getItem(tokenKey) || ''; } catch {}

const historyForm = document.getElementById('historyForm');
const historySearch = document.getElementById('historySearch');
const historyStatus = document.getElementById('historyStatus');
const historyList = document.getElementById('historyList');
const historyPager = document.getElementById('historyPager');
const historyPrevious = document.getElementById('historyPrevious');
const historyNext = document.getElementById('historyNext');
const historyPage = document.getElementById('historyPage');
const pageSize = 10;
let historyOffset = 0;
let historyQuery = '';
let historyRequest = 0;
let videoBusy = false;

async function api(path, options = {}) {
  const headers = {...options.headers};
  const secret = token.value.trim();
  if (secret) headers.Authorization = 'Bearer ' + secret;
  try { sessionStorage.setItem(tokenKey, secret); } catch {}
  const response = await fetch(path, {...options, headers});
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(messages[error?.detail?.code] || '请求失败（HTTP ' + response.status + '）。');
  }
  return response;
}

async function showVideo(path, progress, options) {
  if (videoBusy) return false;
  videoBusy = submit.disabled = true;
  status.textContent = progress;
  try {
    const response = await api(path, options);
    const nextUrl = URL.createObjectURL(await response.blob());
    preview.pause();
    setFrameMode(false);
    frameToggle.disabled = true;
    const count = Number(response.headers.get('X-Prism-Video-Frames'));
    frameCount = Number.isSafeInteger(count) && count > 0 ? count : 0;
    frameIndex.max = frameCount - 1;
    frameRange.textContent = frameCount ? `0–${frameCount - 1} · ${comparisonFps} fps` : '';
    if (url) URL.revokeObjectURL(url);
    url = nextUrl;
    preview.src = download.href = url;
    result.hidden = false;
    status.textContent = '';
    return true;
  } catch (error) {
    status.textContent = error instanceof TypeError ? '连接失败，请检查网络后重试。' : error.message;
    return false;
  } finally {
    videoBusy = submit.disabled = false;
  }
}

function makeHistoryRow(row) {
  const item = document.createElement('li');
  const details = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = row.name;
  const tasks = document.createElement('small');
  tasks.className = 'hint';
  tasks.textContent = `ID-V2V · ${row.idv2v_job_name} / Remake · ${row.remake_job_name}`;
  tasks.title = `ID-V2V · ${row.idv2v_job_id} / Remake · ${row.remake_job_id}`;
  details.append(title, tasks);
  const open = document.createElement('button');
  open.type = 'button';
  open.textContent = '查看';
  open.addEventListener('click', async () => {
    if (videoBusy) return;
    open.disabled = true;
    const loaded = await showVideo(
      '/v1/video-compare/history/' + encodeURIComponent(row.id) + '/video',
      '正在读取历史成片…',
    );
    if (loaded) result.scrollIntoView({block: 'nearest'});
    else historyStatus.textContent = status.textContent;
    open.disabled = false;
  });
  item.append(details, open);
  return item;
}

async function loadHistory(offset = 0) {
  const request = ++historyRequest;
  historyStatus.textContent = '正在读取历史记录…';
  historyPrevious.disabled = historyNext.disabled = true;
  try {
    const params = new URLSearchParams({search: historyQuery, limit: pageSize, offset});
    const response = await api('/v1/video-compare/history?' + params);
    const data = await response.json();
    if (request !== historyRequest) return;
    historyOffset = offset;
    historyList.replaceChildren(...data.items.map(makeHistoryRow));
    historyStatus.textContent = data.items.length ? '' : (historyQuery ? '未找到匹配记录。' : '暂无历史记录。');
    historyPrevious.disabled = offset === 0;
    historyNext.disabled = !data.has_more;
    historyPager.hidden = !offset && !data.has_more;
    historyPage.textContent = `第 ${offset / pageSize + 1} 页`;
  } catch (error) {
    if (request !== historyRequest) return;
    historyStatus.textContent = error instanceof TypeError ? '历史记录连接失败。' : error.message;
  }
}

historyForm.addEventListener('submit', event => {
  event.preventDefault();
  const query = historySearch.value.trim();
  if (!/^[a-f\d-]*$/i.test(query)) {
    historyStatus.textContent = '请输入任务 ID 的全部或部分字符。';
    return;
  }
  historyQuery = query;
  loadHistory();
});
document.getElementById('historyRefresh').addEventListener('click', () => loadHistory());
historyPrevious.addEventListener('click', () => loadHistory(historyOffset - pageSize));
historyNext.addEventListener('click', () => loadHistory(historyOffset + pageSize));

form.addEventListener('submit', async event => {
  event.preventDefault();
  if (videoBusy) return;
  const data = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  if (!Object.values(data).every(value => uuid.test(value))) {
    status.textContent = '请输入两个完整的任务 ID。';
    return;
  }
  if (await showVideo('/v1/video-compare', '正在准备三栏对比视频…', {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
  })) {
    historyQuery = historySearch.value = '';
    loadHistory();
  }
});

loadHistory();
