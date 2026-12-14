'use strict';

(() => {
  const byId = id => document.getElementById(id);
  const opacity = byId('opacity');
  const guides = byId('guides');
  const status = byId('comparisonStatus');
  const tasks = byId('taskSelect');
  const canvases = [byId('sourceCanvas'), byId('referenceCanvas'), byId('overlayCanvas')];
  const images = {};
  const versions = {source: 0, reference: 0};
  let geometry = null;

  function fit(image, width, height) {
    const scale = Math.min(width / image.naturalWidth, height / image.naturalHeight);
    const w = Math.round(image.naturalWidth * scale);
    const h = Math.round(image.naturalHeight * scale);
    return [Math.floor((width - w) / 2), Math.floor((height - h) / 2), w, h];
  }

  function paint() {
    byId('opacityValue').value = opacity.value + '%';
    opacity.disabled = !images.source || !images.reference;
    byId('comparisonImages').hidden = opacity.disabled;
    if (opacity.disabled) return;

    const source = images.source;
    const scale = Math.min(1, 2048 / Math.max(source.naturalWidth, source.naturalHeight));
    const width = Math.max(1, Math.round(source.naturalWidth * scale));
    const height = Math.max(1, Math.round(source.naturalHeight * scale));
    const referenceRect = geometry
      ? [geometry.left, geometry.top, geometry.resized_width, geometry.resized_height]
      : fit(images.reference, width, height);

    const [sourceCanvas, referenceCanvas, overlayCanvas] = canvases;
    for (const canvas of canvases) {
      canvas.width = width;
      canvas.height = height;
    }
    sourceCanvas.getContext('2d').drawImage(source, 0, 0, width, height);
    const referenceContext = referenceCanvas.getContext('2d');
    referenceContext.fillStyle = '#000';
    referenceContext.fillRect(0, 0, width, height);
    referenceContext.drawImage(images.reference, ...referenceRect);
    const overlayContext = overlayCanvas.getContext('2d');
    overlayContext.drawImage(sourceCanvas, 0, 0);
    overlayContext.globalAlpha = Number(opacity.value) / 100;
    overlayContext.drawImage(referenceCanvas, 0, 0);
    overlayContext.globalAlpha = 1;

    canvases.forEach(canvas => {
      const ctx = canvas.getContext('2d');
      if (guides.checked) {
        ctx.strokeStyle = '#ff5067';
        ctx.lineWidth = Math.max(1, width / 832);
        ctx.beginPath();
        for (const fraction of [.125, .25, .5, .75]) {
          ctx.moveTo(0, height * fraction);
          ctx.lineTo(width, height * fraction);
        }
        ctx.stroke();
      }
    });
  }

  async function decodeImage(url) {
    const image = new Image();
    image.src = url;
    await image.decode();
    return image;
  }

  function setPair(source, reference, rect) {
    images.source = source;
    images.reference = reference;
    geometry = rect && rect.width === source.naturalWidth && rect.height === source.naturalHeight &&
      ['left', 'top', 'resized_width', 'resized_height'].every(key => Number.isInteger(rect[key]) && rect[key] >= 0) &&
      rect.resized_width > 0 && rect.resized_height > 0 &&
      rect.left + rect.resized_width <= rect.width && rect.top + rect.resized_height <= rect.height ? rect : null;
    status.textContent = geometry ? '任务对比 · 已按人物控制使用的画幅和补边对齐。' : '任务对比 · 使用输入预览，等比居中叠放。';
    paint();
  }

  async function loadPair(readPair) {
    const sourceVersion = ++versions.source;
    const referenceVersion = ++versions.reference;
    const current = () => versions.source === sourceVersion && versions.reference === referenceVersion;
    status.textContent = '正在载入任务首帧…';
    try {
      const [source, reference, rect] = await readPair();
      if (current()) setPair(source, reference, rect);
    } catch (error) {
      if (current()) {
        tasks.value = '';
        status.textContent = '任务首帧载入失败：' + error.message;
      }
    }
  }

  for (const key of ['source', 'reference']) {
    const input = byId(key + 'File');
    input.addEventListener('change', async () => {
      const file = input.files[0];
      if (!file) return;
      const version = ++versions[key];
      const url = URL.createObjectURL(file);
      try {
        const image = await decodeImage(url);
        if (versions[key] !== version) return;
        images[key] = image;
        geometry = null;
        tasks.value = '';
        status.textContent = '本地对比 · 两张图等比居中叠放。';
        paint();
      } catch {
        if (versions[key] === version) status.textContent = '无法读取所选图片，请选择有效的 PNG、JPEG 或 WebP 文件。';
      } finally {
        URL.revokeObjectURL(url);
        if (versions[key] === version) input.value = '';
      }
    });
  }

  opacity.addEventListener('input', paint);
  guides.addEventListener('change', paint);

  async function readApi(path) {
    let token = '';
    try { token = sessionStorage.getItem('prism.images.serviceToken') || ''; } catch {}
    const headers = token ? {Authorization: 'Bearer ' + token} : {};
    const response = await fetch(path, {headers, cache: 'no-store'});
    if (!response.ok) throw Error('HTTP ' + response.status);
    return response;
  }

  async function readMedia(id) {
    const response = await readApi('/v1/media/' + encodeURIComponent(id) + '/download');
    const url = URL.createObjectURL(await response.blob());
    try {
      return await decodeImage(url);
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  const taskRows = new Map();
  tasks.addEventListener('change', () => {
    if (!tasks.value) return;
    const row = taskRows.get(tasks.value);
    loadPair(async () => {
      if (!row) throw Error('找不到所选任务。');
      const prep = await (await readApi('/v1/idv2v/preparations/' + encodeURIComponent(row.request.preparation_id))).json();
      const frame = prep.result?.artifacts?.find(item => item.role === 'normalized_first_frame');
      if (!frame) throw Error('该任务没有规范化原片首帧。');
      const [source, reference] = await Promise.all([readMedia(frame.id), readMedia(row.request.stylized_first_frame_media_id)]);
      return [source, reference, (prep.source_spec || row.source_spec)?.geometry];
    });
  });

  async function loadTaskList() {
    try {
      const result = await (await readApi('/v1/idv2v/jobs?limit=50')).json();
      for (const row of result.items) {
        if (row.request?.preparation_id && row.request?.stylized_first_frame_media_id) taskRows.set(row.id, row);
      }
      const label = taskRows.size ? '选择最近任务' : '暂时没有可对比的任务';
      tasks.replaceChildren(new Option(label, ''), ...Array.from(taskRows.values(), row => new Option(row.request.name, row.id)));
      tasks.disabled = !taskRows.size;
    } catch {
      tasks.replaceChildren(new Option('无法读取任务，可选择本地图片', ''));
    }
  }

  function loadPreviews() {
    const params = new URLSearchParams(location.hash.slice(1));
    if (!params.size) return;
    history.replaceState(null, '', location.pathname);
    const source = params.get('source');
    const reference = params.get('reference');
    const isLocalBlob = url => url?.startsWith('blob:' + location.origin + '/');
    if (!isLocalBlob(source) || !isLocalBlob(reference)) return;
    loadPair(() => Promise.all([decodeImage(source), decodeImage(reference), JSON.parse(params.get('geometry') || 'null')]));
  }

  loadPreviews();
  loadTaskList();
})();
