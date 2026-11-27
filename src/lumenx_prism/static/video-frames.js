'use strict';
(() => {
    const $ = id => document.getElementById(id), savedKey = 'prism.videoTools.pending';
    let media = null, busy = false, cuts = [], videoURL = null, imageURL = null, contextURLs = [], exportURLs = [], previewURLs = [], previewSeq = 0, previewTimer = null, contextSeq = 0, librarySeq = 0, offset = 0, contextCut = null, pollTimer = null, pending = null, activeJob = null, sourceLabel = '', lastJob = null;
    const labels = { upload: '上传视频／素材', video_generation: '视频生成', video_style_transfer: '视频风格迁移', video_assembly: '合成视频', identity_detection: '检测结果', identity_calibration: '校准候选', video_split: '切分片段' };
    const errors = { video_too_many_cuts: '切点超过100个，请提高阈值或增加最短片段时长', video_tool_limits_exceeded: '视频超过12分钟、20000帧或尺寸限制', video_tool_size_exceeded: '已有视频超过1 GiB', video_timestamps_invalid: '视频时间戳无效，暂不能精确切分', video_cut_out_of_range: '切点超出视频帧范围', video_even_dimensions_required: '当前精确 MP4 导出需要宽高均为偶数', media_file_unavailable: '原媒体文件不可用', media_content_changed: '原视频内容已变化，请重新选择', video_tool_processing_failed: '视频处理失败，请检查服务日志', video_split_frame_count_mismatch: '导出帧数校验未通过，未发布本次结果' };
    try {
        $('token').value = sessionStorage.getItem('prism.images.serviceToken') || '';
        pending = JSON.parse(sessionStorage.getItem(savedKey) || 'null');
        lastJob = JSON.parse(sessionStorage.getItem('prism.videoTools.lastJob') || 'null');
    }
    catch { }
    function el(tag, text, cls) {
        const n = document.createElement(tag);
        if (text !== undefined)
            n.textContent = text;
        if (cls)
            n.className = cls;
        return n;
    }
    function button(text, fn) { const n = el('button', text); n.type = 'button'; n.onclick = fn; return n; }
    function status(text) { $('status').textContent = text; }
    function revoke(urls) {
        for (const u of urls)
            URL.revokeObjectURL(u);
        urls.length = 0;
    }
    function store() {
        try {
            if (pending)
                sessionStorage.setItem(savedKey, JSON.stringify(pending));
            else
                sessionStorage.removeItem(savedKey);
        }
        catch { }
        $('resume').hidden = !pending && !lastJob;
    }
    function lock(value) {
        busy = value;
        for (const id of ['browse', 'upload', 'file', 'detect', 'export', 'addCut', 'extract', 'previous', 'next', 'index', 'timeline', 'threshold', 'minSegment'])
            $(id).disabled = value || (!media?.frame_times && !['browse', 'upload', 'file', 'threshold', 'minSegment'].includes(id));
        for (const n of $('cuts').querySelectorAll('button'))
            n.disabled = value;
        $('replaceCut').disabled = value || !media?.frame_times || !cuts.includes(contextCut);
    }
    async function api(path, options = {}) {
        const headers = { ...(options.headers || {}) }, token = $('token').value.trim();
        if (token)
            headers.Authorization = 'Bearer ' + token;
        if (options.body && !(options.body instanceof FormData))
            headers['Content-Type'] = 'application/json';
        const r = await fetch(path, { ...options, headers, credentials: 'omit', cache: 'no-store' });
        if (!r.ok) {
            let d;
            try {
                d = await r.json();
            }
            catch { }
            const code = d?.detail?.code;
            throw Error(r.status === 401 ? '请填写正确的服务令牌' : errors[code] || code || '请求失败 ' + r.status);
        }
        return r;
    }
    async function json(path, options) { return (await api(path, options)).json(); }
    async function blobURL(path) { return URL.createObjectURL(await (await api(path)).blob()); }
    function frameAt(time) {
        let lo = 0, hi = media.frame_count;
        while (lo < hi) {
            const m = (lo + hi) >> 1;
            if (media.frame_times[m] <= time)
                lo = m + 1;
            else
                hi = m;
        }
        return Math.max(0, lo - 1);
    }
    function select(index, seek = true) {
        if (!media)
            return;
        index = Math.max(0, Math.min(media.frame_count - 1, Math.round(index)));
        $('index').value = index;
        $('timeline').value = index;
        if (seek) {
            $('video').pause();
            $('video').currentTime = media.frame_times[index] + Math.min(.002, (media.frame_times[index + 1] - media.frame_times[index]) / 2);
        }
    }
    function clearExports() { revoke(exportURLs); $('exports').replaceChildren(); $('bundle').replaceChildren(); }
    function reset() {
        contextCut = null;
        contextSeq++;
        previewSeq++;
        clearTimeout(previewTimer);
        revoke(previewURLs);
        if ($('contextDialog').open)
            $('contextDialog').close();
        revoke(contextURLs);
        media = null;
        cuts = [];
        clearExports();
        if (videoURL)
            URL.revokeObjectURL(videoURL);
        if (imageURL)
            URL.revokeObjectURL(imageURL);
        videoURL = imageURL = null;
        $('video').removeAttribute('src');
        $('video').load();
        $('framePreview').hidden = $('download').hidden = true;
        $('frameMeta').textContent = '';
        $('zoomFrame').hidden = $('frameHint').hidden = true;
        $('frameEmpty').hidden = false;
        $('frameResult').classList.add('is-empty');
        $('frameState').textContent = '尚未抽帧';
        updateSelection();
        $('metadata').textContent = '';
        $('cuts').replaceChildren();
        $('segments').replaceChildren();
        $('cutMarkers').replaceChildren();
    }
    async function showVideo(info) {
        const changed = media?.id !== info.id || !videoURL;
        media = info;
        $('index').max = $('timeline').max = media.frame_count - 1;
        $('metadata').textContent = `${sourceLabel || '原视频'} · ${media.width}×${media.height} · ${media.frame_count}帧 · ${media.fps} fps · ${media.duration_seconds.toFixed(3)}秒${media.has_audio ? ' · 含原音轨' : ''}`;
        if (changed) {
            if (videoURL)
                URL.revokeObjectURL(videoURL);
            videoURL = await blobURL(info.download_url);
            $('video').src = videoURL;
            select(0, false);
        }
        render();
    }
    function updateSelection() {
        if (!cuts.includes(contextCut))
            contextCut = null;
        const selected = contextCut !== null;
        $('selectedCut').textContent = selected ? `所选：切点 ${cuts.indexOf(contextCut) + 1} · 第 ${contextCut} 帧` : '未选择切点 · 点击时间轴编号或切点标题进行选择。';
        $('selectedCut').classList.toggle('is-active', selected);
        $('replaceCut').title = selected ? `将第 ${contextCut} 帧处的切点移动到当前帧` : '请先选择要调整的切点';
        for (const card of $('cuts').children)
            card.classList.toggle('is-selected', selected && Number(card.dataset.frame) === contextCut);
        for (const marker of $('cutMarkers').children)
            marker.setAttribute('aria-pressed', String(selected && Number(marker.dataset.frame) === contextCut));
        lock(busy);
    }
    function render() {
        const list = $('cuts'), markers = $('cutMarkers');
        list.replaceChildren();
        markers.replaceChildren();
        cuts.forEach((n, i) => { const card = el('div', undefined, 'cut-card'); card.dataset.frame = n; const title = button(`切点 ${i + 1} · 第 ${n} 帧`, () => { contextCut = n; select(n); updateSelection(); }); title.className = 'cut-title'; card.append(title, el('p', `${media.frame_times[n].toFixed(3)}秒`)); const controls = el('div', undefined, 'controls'); controls.append(button('检查前后帧', () => openContext(n)), button('−1帧', () => moveCut(n, n - 1)), button('+1帧', () => moveCut(n, n + 1)), button('删除', () => { cuts = cuts.filter(x => x !== n); changedCuts(); })); card.append(controls); list.append(card); const marker = button(String(i + 1), () => { select(n); openContext(n); }); marker.dataset.frame = n; marker.style.left = (media.frame_times[n] / media.duration_seconds * 100) + '%'; marker.title = `第${n}帧`; markers.append(marker); });
        if (!cuts.length)
            list.append(el('p', '暂无切点。可自动检测，或在原片定位后手动添加。', 'muted'));
        const bounds = [0, ...cuts, media.frame_count];
        $('segmentSummary').textContent = `${bounds.length - 1}个片段 · 合计${media.frame_count}帧 · ${media.duration_seconds.toFixed(3)}秒；各段首尾连续，不重复、不漏帧。`;
        $('segments').replaceChildren(...bounds.slice(0, -1).map((a, i) => { const b = bounds[i + 1], card = el('article', undefined, 'segment-card'); const preview = el('img'); preview.alt = `片段${i + 1}起始画面`; preview.dataset.frame = a; preview.hidden = true; card.append(preview, el('strong', `片段 ${i + 1}`), el('p', `第 ${a}～${b - 1} 帧 · ${b - a}帧`), el('p', `${media.frame_times[a].toFixed(3)}～${media.frame_times[b].toFixed(3)}秒 · ${(media.frame_times[b] - media.frame_times[a]).toFixed(3)}秒`)); card.append(button('查看片段起始画面', () => { select(a); $('video').scrollIntoView({ behavior: 'smooth', block: 'center' }); })); return card; }));
        clearTimeout(previewTimer);
        const seq = ++previewSeq;
        previewTimer = setTimeout(() => loadPreviews(seq), 250);
        updateSelection();
    }
    async function loadPreviews(seq) {
        if (!media?.frame_times)
            return;
        const id = media.id, indices = [0, ...cuts];
        try {
            const data = await json('/v1/video-tools/previews', { method: 'POST', body: JSON.stringify({ video_media_id: id, frames: indices }) });
            if (seq !== previewSeq)
                return;
            revoke(previewURLs);
            for (const f of data.frames) {
                const url = await blobURL(f.download_url);
                if (seq !== previewSeq) {
                    URL.revokeObjectURL(url);
                    return;
                }
                previewURLs.push(url);
                const img = $('segments').querySelector(`img[data-frame="${f.frame_index}"]`);
                if (img) {
                    img.src = url;
                    img.hidden = false;
                    img.onclick = () => select(f.frame_index);
                }
            }
        }
        catch (e) {
            if (seq === previewSeq)
                status('片段缩略图读取失败：' + e.message);
        }
    }
    function changedCuts() {
        clearExports();
        render();
        try {
            sessionStorage.setItem('prism.videoTools.cuts', JSON.stringify({ id: media.id, sha: media.sha256, cuts }));
        }
        catch { }
    }
    function moveCut(old, n) {
        if (busy || !media)
            return;
        if (!Number.isInteger(n) || n <= 0 || n >= media.frame_count || cuts.includes(n) && n !== old) {
            status('切点不能位于首帧、片尾或与其他切点重合。');
            return false;
        }
        cuts = cuts.map(x => x === old ? n : x).sort((a, b) => a - b);
        if (contextCut === old)
            contextCut = n;
        changedCuts();
        select(n);
        return true;
    }
    $('replaceCut').onclick = () => {
        if (moveCut(contextCut, Number($('index').value)))
            status('已将所选切点更新到当前帧。');
    };
    $('addCut').onclick = () => {
        const n = Number($('index').value);
        if (!Number.isInteger(n) || n <= 0 || n >= media.frame_count || cuts.includes(n)) {
            status('请选择尚未标记的内部帧。');
            return;
        }
        if (cuts.length >= 100) {
            status('最多支持100个切点。');
            return;
        }
        cuts.push(n);
        cuts.sort((a, b) => a - b);
        changedCuts();
    };
    async function poll() {
        clearTimeout(pollTimer);
        if (!pending?.job_id)
            return;
        try {
            const task = await json('/v1/video-tools/jobs/' + pending.job_id);
            if (task.id !== activeJob)
                return;
            if (['queued', 'running'].includes(task.status)) {
                status(task.status === 'queued' ? '任务已排队，等待 CPU worker…' : `后台处理中：${task.phase.startsWith('exporting_') ? '正在导出片段 ' + task.phase.replace('exporting_', '').replace('_of_', ' / ') : ({ inspecting: '解析实际视频帧', detecting_scenes: '检测镜头切换', saving_archive: '保存打包文件' }[task.phase] || task.phase)}`);
                pollTimer = setTimeout(poll, 1500);
                return;
            }
            if (task.status === 'failed') {
                pending = null;
                activeJob = null;
                store();
                lock(false);
                status(errors[task.error_code] || task.error_code || '处理失败');
                return;
            }
            const result = task.result;
            await showVideo(result.video);
            if (task.request.action === 'inspect') {
                try {
                    const saved = JSON.parse(sessionStorage.getItem('prism.videoTools.cuts') || 'null');
                    if (saved?.id === media.id && saved.sha === media.sha256)
                        cuts = saved.cuts.filter(n => Number.isInteger(n) && n > 0 && n < media.frame_count);
                }
                catch { }
                render();
            }
            if (result.cuts) {
                cuts = result.cuts;
                changedCuts();
            }
            if (task.request.action === 'export')
                await showExports(result);
            status(task.request.action === 'detect' ? `检测完成：${cuts.length}个切点、${cuts.length + 1}个片段。请检查切点前后画面。` : task.request.action === 'export' ? '精确切分完成，帧数与解码检查通过。可预览、下载片段或 ZIP。' : '视频已加载，可精确抽帧、检测或手动添加切点。');
            lastJob = { job_id: task.id, sourceLabel };
            try {
                sessionStorage.setItem('prism.videoTools.lastJob', JSON.stringify(lastJob));
            }
            catch { }
            pending = null;
            activeJob = null;
            store();
            lock(false);
        }
        catch (e) {
            status(e.message + '；可点击“恢复上次任务”重新查询。');
            lock(false);
            $('resume').hidden = !pending && !lastJob;
        }
    }
    async function startJob(action, extra = {}) {
        if (busy)
            return;
        const body = { video_media_id: media.id, action, ...extra }, fingerprint = JSON.stringify(body);
        if (pending && pending.fingerprint !== fingerprint) {
            status('请先恢复并完成上次任务，再提交新的处理。');
            return;
        }
        pending = pending || { fingerprint, key: PrismRequests.createRequestId() };
        store();
        lock(true);
        try {
            const task = await json('/v1/video-tools/jobs', { method: 'POST', headers: { 'Idempotency-Key': pending.key }, body: JSON.stringify(body) });
            pending.job_id = task.id;
            pending.sourceLabel = sourceLabel;
            activeJob = task.id;
            store();
            poll();
        }
        catch (e) {
            status(e.message + '；重试相同操作会复用提交标识。');
            lock(false);
        }
    }
    async function choose(id, label) {
        if (busy)
            return;
        if (pending) {
            status('请先恢复上次任务后再切换视频。');
            return;
        }
        reset();
        sourceLabel = label;
        media = { id };
        await startJob('inspect');
    }
    $('upload').onclick = () => $('file').click();
    $('zoomFrame').onclick = () => { if (imageURL) {
        $('largeImage').src = imageURL;
        $('imageDialog').showModal();
    } };
    $('file').onchange = async () => {
        const file = $('file').files[0];
        if (!file || busy)
            return;
        if (pending) {
            status('请先恢复上次任务。');
            return;
        }
        lock(true);
        try {
            if (file.size > 128 * 1024 * 1024)
                throw Error('文件超过128 MiB');
            const body = new FormData();
            body.append('file', file);
            status('正在上传并保存原视频…');
            const uploaded = await json('/v1/video-frames/media', { method: 'POST', body });
            lock(false);
            await choose(uploaded.id, file.name);
        }
        catch (e) {
            status(e.message);
            lock(false);
        }
    };
    $('detect').onclick = () => {
        const threshold = Number($('threshold').value), min = Number($('minSegment').value);
        if (!Number.isFinite(threshold) || threshold <= 0 || threshold > 1 || !Number.isFinite(min) || min < 0 || min > 30) {
            status('阈值应大于0且不超过1，最短片段为0～30秒。');
            return;
        }
        if (cuts.length && !window.confirm('重新检测将替换当前切点，是否继续？'))
            return;
        startJob('detect', { threshold, min_segment_seconds: min });
    };
    $('export').onclick = () => startJob('export', { cuts: [...cuts] });
    $('resume').onclick = () => {
        if (busy)
            return;
        if (!pending && lastJob)
            pending = { ...lastJob };
        if (!pending)
            return;
        if (!pending.job_id) {
            const body = JSON.parse(pending.fingerprint);
            media = { id: body.video_media_id };
            startJob(body.action, body);
            return;
        }
        reset();
        sourceLabel = pending.sourceLabel || '';
        activeJob = pending.job_id;
        lock(true);
        poll();
    };
    $('index').onchange = () => {
        const n = Number($('index').value);
        if (!Number.isInteger(n)) {
            status('请输入整数帧号');
            return;
        }
        select(n);
    };
    $('timeline').oninput = () => select(Number($('timeline').value));
    $('previous').onclick = () => select(Number($('index').value) - 1);
    $('next').onclick = () => select(Number($('index').value) + 1);
    $('video').ontimeupdate = () => {
        if (media?.frame_times)
            select(frameAt($('video').currentTime), false);
    };
    $('extract').onclick = async () => {
        if (!media || busy)
            return;
        const index = Number($('index').value);
        if (!Number.isInteger(index) || index < 0 || index >= media.frame_count) {
            status('帧号超出范围');
            return;
        }
        $('video').pause();
        lock(true);
        try {
            status('正在精确抽帧…');
            const f = await json('/v1/video-frames/extract', { method: 'POST', body: JSON.stringify({ video_media_id: media.id, frame_index: index }) });
            const url = await blobURL(f.download_url);
            if (imageURL)
                URL.revokeObjectURL(imageURL);
            imageURL = url;
            $('framePreview').src = url;
            $('framePreview').hidden = false;
            $('zoomFrame').hidden = $('frameHint').hidden = false;
            $('frameEmpty').hidden = true;
            $('frameResult').classList.remove('is-empty');
            $('frameState').textContent = `第 ${f.frame_index} 帧`;
            $('frameMeta').textContent = `帧 ${f.frame_index} · 精确时间 ${f.timestamp_seconds.toFixed(6)}秒 · ${f.width}×${f.height}`;
            $('download').href = url;
            $('download').download = `frame_${String(index).padStart(6, '0')}.png`;
            $('download').hidden = false;
            status('精确抽帧完成。');
        }
        catch (e) {
            status(e.message);
        }
        finally {
            lock(false);
        }
    };
    async function loadLibrary() {
        const seq = ++librarySeq;
        $('libraryStatus').textContent = '正在查询…';
        try {
            const p = new URLSearchParams({ q: $('search').value.trim(), limit: 20, offset });
            if ($('source').value)
                p.set('source', $('source').value);
            const data = await json('/v1/video-tools/videos?' + p);
            if (seq !== librarySeq)
                return;
            $('libraryRows').replaceChildren(...data.items.map(item => { const row = el('div', undefined, 'library-row'), body = el('div'); body.append(el('strong', item.title), el('small', `${labels[item.source] || item.source} · ${item.width || '?'}×${item.height || '?'} · ${(item.duration_seconds || 0).toFixed(3)}秒`), el('small', `任务：${item.job_id || '无'} · 媒体：${item.id}`)); row.append(body, button('选择', () => { $('library').close(); choose(item.id, item.title); })); return row; }));
            $('libraryStatus').textContent = `共 ${data.total} 个视频`;
            $('libraryPage').textContent = `第 ${Math.floor(offset / 20) + 1} 页`;
            $('libraryPrev').disabled = offset === 0;
            $('libraryNext').disabled = !data.has_more;
        }
        catch (e) {
            if (seq === librarySeq)
                $('libraryStatus').textContent = e.message;
        }
    }
    $('browse').onclick = () => { $('library').showModal(); loadLibrary(); };
    $('closeLibrary').onclick = () => $('library').close();
    $('searchForm').onsubmit = e => { e.preventDefault(); offset = 0; loadLibrary(); };
    $('source').onchange = () => { offset = 0; loadLibrary(); };
    $('libraryPrev').onclick = () => { offset = Math.max(0, offset - 20); loadLibrary(); };
    $('libraryNext').onclick = () => { offset += 20; loadLibrary(); };
    async function openContext(n) {
        if (busy)
            return;
        contextCut = n;
        updateSelection();
        $('radius').value = '3';
        select(n);
        $('contextDialog').showModal();
        await loadContext();
    }
    async function loadContext() {
        const seq = ++contextSeq;
        revoke(contextURLs);
        $('contextFrames').replaceChildren();
        $('contextTitle').textContent = `切点：第 ${contextCut} 帧 · ${media.frame_times[contextCut].toFixed(3)}秒`;
        $('contextStatus').textContent = '正在读取前后帧…';
        try {
            const data = await json('/v1/video-tools/context', { method: 'POST', body: JSON.stringify({ video_media_id: media.id, frame_index: contextCut, radius: Number($('radius').value) }) });
            if (seq !== contextSeq)
                return;
            for (const f of data.frames) {
                const url = await blobURL(f.download_url);
                if (seq !== contextSeq) {
                    URL.revokeObjectURL(url);
                    return;
                }
                contextURLs.push(url);
                const card = el('div', undefined, 'context-frame' + (f.frame_index >= contextCut ? ' after' : '') + (f.frame_index === contextCut ? ' boundary' : '')), img = el('img');
                img.src = url;
                img.alt = `第${f.frame_index}帧`;
                img.onclick = async () => {
                    try {
                        $('largeImage').src = url;
                        $('imageDialog').showModal();
                        const exact = await json('/v1/video-frames/extract', { method: 'POST', body: JSON.stringify({ video_media_id: media.id, frame_index: f.frame_index }) });
                        const full = await blobURL(exact.download_url);
                        if (seq !== contextSeq || !$('imageDialog').open) {
                            URL.revokeObjectURL(full);
                            return;
                        }
                        contextURLs.push(full);
                        $('largeImage').src = full;
                    }
                    catch (e) {
                        $('contextStatus').textContent = e.message;
                    }
                };
                card.append(img, el('p', `第${f.frame_index}帧 · ${f.timestamp_seconds.toFixed(3)}秒${f.frame_index === contextCut ? ' · 下一段首帧' : ''}`), button('设为切点', () => {
                    if (moveCut(contextCut, f.frame_index))
                        loadContext();
                }));
                $('contextFrames').append(card);
            }
            $('contextStatus').textContent = `共 ${data.frames.length} 帧；边界不足时显示实际可用帧。`;
        }
        catch (e) {
            if (seq === contextSeq)
                $('contextStatus').textContent = e.message;
        }
    }
    $('radius').onchange = loadContext;
    $('contextPrevious').onclick = () => {
        if (moveCut(contextCut, contextCut - 1))
            loadContext();
    };
    $('contextNext').onclick = () => {
        if (moveCut(contextCut, contextCut + 1))
            loadContext();
    };
    $('closeContext').onclick = () => $('contextDialog').close();
    $('contextDialog').onclose = () => { contextSeq++; revoke(contextURLs); };
    $('backToVideo').onclick = () => { select(contextCut); $('contextDialog').close(); $('video').scrollIntoView({ behavior: 'smooth', block: 'center' }); status('已定位到切点，可播放原片或逐帧移动；定位后点击“更新所选切点”，或添加新的切点。'); };
    $('closeImage').onclick = () => $('imageDialog').close();
    async function showExports(result) {
        clearExports();
        for (const artifact of result.artifacts) {
            const card = el('article', undefined, 'segment-card'), video = el('video');
            video.controls = true;
            video.preload = 'metadata';
            const url = await blobURL(artifact.download_url);
            exportURLs.push(url);
            video.src = url;
            const link = el('a', '下载 MP4');
            link.href = url;
            link.download = artifact.display_name;
            card.append(el('strong', `片段 ${artifact.clip.index} · ${artifact.frame_count}帧`), video, link);
            $('exports').append(card);
        }
        const a = el('a', '下载全部片段与帧边界清单（ZIP）');
        a.href = '#';
        a.onclick = async (e) => {
            e.preventDefault();
            try {
                status('正在下载打包文件…');
                const url = await blobURL(result.archive.download_url);
                exportURLs.push(url);
                const link = el('a');
                link.href = url;
                link.download = 'clips.zip';
                document.body.append(link);
                link.click();
                link.remove();
                status('打包文件已准备下载。');
            }
            catch (e) {
                status(e.message);
            }
        };
        $('bundle').append(a);
    }
    window.addEventListener('pagehide', () => {
        clearTimeout(pollTimer);
        clearTimeout(previewTimer);
        previewSeq++;
        revoke(previewURLs);
        contextSeq++;
        revoke(contextURLs);
        revoke(exportURLs);
        if (videoURL)
            URL.revokeObjectURL(videoURL);
        if (imageURL)
            URL.revokeObjectURL(imageURL);
    });
    if (getComputedStyle($('token').closest('label')).display === 'none')
        $('accessSettings').hidden = true;
    store();
    lock(false);
})();
