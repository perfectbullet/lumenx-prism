// Optional browser regression: set PRISM_PLAYWRIGHT_MODULE when Playwright is installed elsewhere.
const {chromium} = await import(process.env.PRISM_PLAYWRIGHT_MODULE || 'playwright');
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import assert from 'node:assert/strict';
const root=fileURLToPath(new URL('../src/lumenx_prism/static/', import.meta.url));
const fixture=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAlgAAAGQCAIAAAD9V4nPAAAF/ElEQVR4nO3VQQEAEADAQPSvIYIIeonhsbsE+23ucwcAVK3fAQDwkxECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQ9NscFP5ueTyUAAAAASUVORK5CYII=','base64');
const browser=await chromium.launch({headless:true,...(process.env.PRISM_CHROMIUM_PATH ? {executablePath:process.env.PRISM_CHROMIUM_PATH} : {}),args:['--no-sandbox']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});
const errors=[]; page.on('pageerror',e=>errors.push(e.message));
const sourceId='22222222-2222-4222-8222-222222222222';
const id='c80c1746-e24f-5c65-88e3-3713b9f85890'; const ref='11111111-1111-4111-8111-111111111111';
let submitQueued=true;let blockPoll=false;let pollStarted;let pollRelease;let videoFailure=false;let stallMedia=false;let mediaStarted;let releaseMedia;
let manualUploads=0;let submitted;let submissions=0;let uploads=0;let queries=[];let downloads=[];let currentRevision=1;
const job=(i)=>({id:'job-'+i,type:'identity_detection',status:'succeeded',created_at:'2026-11-11T01:00:00Z',request:{video_media_id:id,reference_media_id:ref,model_config_id:'model',threshold:.4},result:{samples:[{timestamp_seconds:0,status:'matched',similarity:.9},{timestamp_seconds:1,status:'no_face'}],anomaly_intervals:[{start_seconds:1,end_seconds:2,status:'no_face'}],sample_interval_seconds:1,artifacts:[]}});
await page.route('http://test/**',async route=>{
 const u=new URL(route.request().url());
 const json=body=>route.fulfill({json:body});
 if(u.pathname.startsWith('/static/')){try{return route.fulfill({body:await readFile(root+u.pathname.slice(8)),contentType:u.pathname.endsWith('.js')?'text/javascript':'text/css'});}catch{return route.fulfill({status:404,body:''});}}
 if(u.pathname==='/tools/h3-ref2va')return route.fulfill({body:await readFile(root+'h3-standalone.html'),contentType:'text/html'});
 // Keep this suite on the legacy single-role workflow; the multi-role suite tests the new default.
 if(u.pathname==='/tools/identity-detection')return route.fulfill({body:(await readFile(root+'identity-detection.html','utf8')).replace('id="multiMode" type="checkbox" checked','id="multiMode" type="checkbox"'),contentType:'text/html'});
 if(u.pathname==='/v1/model-configs')return json({items:[{id:'model',enabled:true,kind:'video',provider:'insightface',protocol:'custom_http',base_url:'http://model',name:'检测服务',model:'buffalo_l'}],has_more:false});
 if(u.pathname==='/v1/jobs'){queries.push(u.search);if(u.searchParams.get('type')==='video_generation')return json({items:[{id:sourceId,display_title:'EP02 S11',status:'succeeded',created_at:'2026-11-11T01:00:00Z'}],has_more:false,total:1});return json({items:Array.from({length:u.searchParams.get('offset')==='6'?1:6},(_,i)=>job(i+Number(u.searchParams.get('offset')))),has_more:u.searchParams.get('offset')!=='6',total:7});}
 if(u.pathname==='/v1/jobs/'+sourceId)return json({id:sourceId,type:'video_generation',status:'succeeded',input_revision:currentRevision,request:{engine:'standalone',mode:'ref2va',name:'EP02 S11',reference_media_ids:currentRevision===1?[ref]:['latest-ref']},result:{artifacts:[{id:currentRevision===1?id:'latest-video'}]}});
 if(u.pathname==='/v1/videos/h3/ref2va/jobs/'+sourceId+'/versions')return json({items:[{version:1,request:{name:'EP02 S11 旧版',reference_media_ids:[ref]},result:{artifacts:[{id}]}},{version:2,request:{name:'新版',reference_media_ids:['latest-ref']},result:{artifacts:[{id:'latest-video'}]}}]});
 if(u.pathname.startsWith('/v1/jobs/')){
   if(u.pathname.endsWith('/job-0')&&blockPoll){pollStarted?.();await new Promise(resolve=>{pollRelease=resolve;});}
   return json(job(Number(u.pathname.split('-').pop())||0));
 }

 if(u.pathname.endsWith('/download')){downloads.push(u.pathname);if(stallMedia){mediaStarted?.();await new Promise(resolve=>{releaseMedia=resolve;});}if(videoFailure)return route.fulfill({status:503,body:'unavailable'});return route.fulfill({body:fixture,contentType:'image/png'});}
 if(u.pathname==='/v1/videos/identity-detection/media'){manualUploads++;return json({id});}
 if(u.pathname==='/v1/media'){uploads++;return json({id:ref});}
 if(u.pathname==='/v1/videos/identity-detection/jobs'){submissions++;submitted=route.request().postDataJSON();return json(submitQueued?{...job(0),status:'queued',result:null}:job(0));}
 return route.fulfill({status:404,body:''});
});
try{
 await page.goto('http://test/tools/identity-detection?video_media_id='+id);
 await page.locator('#historyList button').first().waitFor();
 await page.locator('#inputVideo:not([hidden])').waitFor();
 assert.equal(await page.locator('#historyList button').count(),6);
 await page.locator('#historyNext').click();await page.waitForFunction(()=>document.getElementById('historyList').children.length===1);
 assert(queries.some(q=>q.includes('offset=6')));
 await page.locator('#historyFilter').selectOption('failed');await page.waitForTimeout(50);assert(queries.some(q=>q.includes('status=failed')&&q.includes('offset=0')));
 await page.locator('#sourcePicker summary').click();await page.locator('#sourceJob').selectOption(sourceId);await page.locator('#sourceReferences button').waitFor();await page.locator('#sourceReferences button').click();await page.locator('#cropCanvas').waitFor();
 await page.locator('#cropCanvas').scrollIntoViewIfNeeded();
 const box=await page.locator('#cropCanvas').boundingBox();await page.mouse.move(box.x+20,box.y+20);await page.mouse.down();await page.mouse.move(box.x+150,box.y+150);await page.mouse.up();await page.locator('#applyCrop').click();await page.waitForFunction(()=>document.getElementById('cropStatus').textContent.includes('已选择参考脸'));
 // The API accepts a queued job: unlock immediately, even while a poll request is pending.
 blockPoll=true;
 const waitingForPoll=new Promise(resolve=>{pollStarted=resolve;});
 await page.locator('#submit').click();
 await page.waitForFunction(()=>!document.getElementById('submit').disabled && document.getElementById('status').textContent.includes('后台执行中'));
 assert.equal(await page.locator('#threshold').isEnabled(),true);
 assert.equal(uploads,1);assert.equal(submitted.reference_media_id,ref);assert.equal(submitted.video_media_id,id);
 await waitingForPoll;
 await page.locator('#historyList button').nth(1).click();
 await page.waitForFunction(()=>document.getElementById('status').textContent.includes('job-1'));
 pollRelease();blockPoll=false;await page.waitForTimeout(100);
 assert((await page.locator('#status').textContent()).includes('job-1'),'old poll must not overwrite selected history');
 await page.locator('#review:not([hidden])').waitFor();
 // A media failure leaves both the report and navigation available; retry only downloads media.
 videoFailure=true;
 await page.locator('#refreshCurrent').click();await page.locator('#retryVideos:not([hidden])').waitFor();
 assert.equal(await page.locator('#submit').isEnabled(),true);
 assert((await page.locator('#summary').textContent()).includes('采样点'));
 videoFailure=false;await page.locator('#retryVideos').click();
 await page.waitForFunction(()=>document.getElementById('retryVideos').hidden);
 assert.equal(submissions,1,'media retry must not submit another detection');
 // Virtual time proves a stalled download times out without a 30-second real wait.
 await page.clock.install();stallMedia=true;
 const mediaPending=new Promise(resolve=>{mediaStarted=resolve;});
 await page.locator('#refreshCurrent').click();await mediaPending;
 await page.clock.runFor(30001);
 await page.locator('#retryVideos:not([hidden])').waitFor();
 assert.equal(await page.locator('#submit').isEnabled(),true);
 stallMedia=false;releaseMedia();await page.clock.resume();
 await page.locator('#retryVideos').click();await page.waitForFunction(()=>document.getElementById('retryVideos').hidden);
 await page.screenshot({path:tmpdir()+'/prism-identity-desktop.png',fullPage:true});
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:tmpdir()+'/prism-identity-mobile.png',fullPage:true});
 assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 // Opening the H3 page must produce a version-bound link, including historical outputs.
 await page.addInitScript(sourceId=>sessionStorage.setItem('prism.h3-standalone.ref2va.job',sourceId),sourceId);
 await page.goto('http://test/tools/h3-ref2va');
 const link=page.locator('#results a').filter({hasText:'去做人物一致性检测'});await link.waitFor();
 const href=await link.getAttribute('href');const params=new URL(href,'http://test').searchParams;
 assert.equal(params.get('source_job_id'),sourceId);assert.equal(params.get('input_revision'),'1');assert.equal(params.get('video_media_id'),id);
 await page.locator('#inputVersions summary').click();await page.getByRole('button',{name:'查看本版视频'}).first().click();
 const historical=page.locator('#versionOutput a').filter({hasText:'去做人物一致性检测'});await historical.waitFor();assert.equal(new URL(await historical.getAttribute('href'),'http://test').searchParams.get('input_revision'),'1');
 // Updating the original task must not silently replace the linked video's old reference images.
 currentRevision=2;downloads=[];
 await page.goto('http://test'+href);await page.locator('#sourceReferences button').waitFor();
 assert((await page.locator('#linkedSourceStatus').textContent()).includes('第 1 版'));
 assert(downloads.includes('/v1/media/'+ref+'/download'));assert(!downloads.some(p=>p.includes('latest-ref')||p.includes('latest-video')));
 assert.equal(await page.locator('#cropEditor').isVisible(),false);
 assert.equal(uploads,1);assert.equal(submissions,1); // Navigation never submits a detection or uploads reference media.
 await page.goto('http://test'+href.replace('input_revision=1','input_revision=2'));
 await page.waitForFunction(()=>document.getElementById('status').textContent.includes('不匹配'));
 assert.equal(await page.locator('#inputVideo').isVisible(),false);assert.equal(await page.locator('#sourceReferences button').count(),0);
 // Manual video uploads use the detection-specific 150-second endpoint, not H3 references.
 await page.locator('#video').setInputFiles({name:'60-second-video.mp4',mimeType:'video/mp4',buffer:fixture});
 await page.locator('#reference').setInputFiles({name:'person.png',mimeType:'image/png',buffer:fixture});
 await page.locator('#cropEditor').waitFor();await page.locator('#submit').click();
 await page.waitForFunction(()=>document.getElementById('submissionStatus').textContent.includes('已提交')&&!document.getElementById('submit').disabled);
 assert.equal(manualUploads,1);assert.equal(submissions,2);
 assert.deepEqual(errors,[]);console.log('PASS: source preview, pagination/filter, crop/submit, mobile layout, current/historical H3 links, immutable old references, mismatched result rejection, queued submission unlock, history switching during in-flight poll, media failure/retry; no JS errors.');
}finally{await browser.close();}
