// Mocked browser regression; no provider or GPU calls.
const {chromium}=await import(process.env.PRISM_PLAYWRIGHT_MODULE || 'playwright');
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
import assert from 'node:assert/strict';
const root=fileURLToPath(new URL('../src/lumenx_prism/static/',import.meta.url));
const fixture=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAlgAAAGQCAIAAAD9V4nPAAAF/ElEQVR4nO3VQQEAEADAQPSvIYIIeonhsbsE+23ucwcAVK3fAQDwkxECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQZIQBpRghAmhECkGaEAKQ9NscFP5ueTyUAAAAASUVORK5CYII=','base64');

const browser=await chromium.launch({headless:true,...(process.env.PRISM_CHROMIUM_PATH?{executablePath:process.env.PRISM_CHROMIUM_PATH}:{}),args:['--no-sandbox']});
const page=await browser.newPage({viewport:{width:1600,height:1000}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
const sourceId='11111111-1111-4111-8111-111111111111',parentId='22222222-2222-4222-8222-222222222222',videoId='33333333-3333-4333-8333-333333333333',faceId='44444444-4444-4444-8444-444444444444',candidateId='55555555-5555-4555-8555-555555555555';
let submissions=0,uploads=0,status='queued',choice,lastPayload;const requests=[],uploaded=new Map();
const report=score=>({sample_interval_seconds:1,reference_selection:{detected_faces:1},anomaly_intervals:[],samples:[{timestamp_seconds:0,status:score>=.4?'matched':'suspected_mismatch',similarity:score,face_boxes:[{}]}]});
const source={id:sourceId,type:'identity_detection',status:'succeeded',request:{video_media_id:videoId,reference_media_id:faceId,threshold:.4,source:{character_name:'人物 A',input_revision:1}},reference_snapshot:[{id:videoId,duration_seconds:15}],result:report(.2)};
const parent=()=>({id:parentId,type:'identity_calibration',status,error_code:status==='failed'?'facefusion_execution_failed':null,request:{source_detection_job_id:sourceId,model_config_id:'fusion',name:'测试校准',pixel_boost:'512x512',enhance_face:false,reference_frame_number:0,reference_face_distance:.3,...(lastPayload?.reference_frame_mode?{reference_frame_mode:lastPayload.reference_frame_mode}:{}),...(lastPayload?.clip?{clip:lastPayload.clip}:{}),...(lastPayload?.reference_media_id?{reference_media_id:lastPayload.reference_media_id}:{}),...(lastPayload?.reference_crop?{reference_crop:lastPayload.reference_crop}:{})},calibration_state:{stage:status==='queued'?'facefusion':'completed',source_range:lastPayload?.clip},calibration_choice:choice,result:status==='succeeded'?{original_video_media_id:videoId,reference_media_id:faceId,artifacts:[{id:candidateId}],before:report(.2),after:report(.8),...(lastPayload?.clip?{source_range:lastPayload.clip,source_video_media_id:videoId}:{})}:null});
await page.route('http://test/**',async route=>{const u=new URL(route.request().url());requests.push(u.pathname);const json=body=>route.fulfill({json:body});
 if(u.pathname==='/tools/identity-calibration')return route.fulfill({body:await readFile(root+'identity-calibration.html'),contentType:'text/html'});
 if(u.pathname.startsWith('/static/'))return route.fulfill({body:await readFile(root+u.pathname.slice(8)),contentType:u.pathname.endsWith('.js')?'text/javascript':'text/css'});
 if(u.pathname==='/v1/model-configs')return json({items:[{id:'fusion',name:'FaceFusion',model:'hyperswap_1a_256',provider:'facefusion',protocol:'custom_http',kind:'video',enabled:true}],has_more:false});
 if(u.pathname==='/v1/jobs')return json({items:u.searchParams.get('type')==='identity_detection'?[{id:sourceId,created_at:'2026-11-11T01:00:00Z'}]:submissions?[{...parent(),request:undefined,created_at:'2026-11-11T01:00:00Z',display_title:'测试校准'}]:[],has_more:false,total:submissions?1:0});
 if(u.pathname==='/v1/jobs/'+sourceId)return json(source);
 if(u.pathname==='/v1/jobs/'+parentId)return json(parent());
 if(u.pathname==='/v1/media'){uploads++;const id=uploads===1?'66666666-6666-4666-8666-666666666666':'66666666-6666-4666-8666-'+String(uploads).padStart(12,'0');const body=route.request().postDataBuffer(),boundary=route.request().headers()['content-type'].split('boundary=')[1];uploaded.set(id,body.subarray(body.indexOf('\r\n\r\n')+4,body.lastIndexOf('\r\n--'+boundary)));return json({id});}
 if(u.pathname.startsWith('/v1/media/'))return route.fulfill({body:uploaded.get(u.pathname.split('/')[3])||fixture,contentType:'image/png'});
 if(u.pathname==='/v1/videos/identity-calibration/jobs'){submissions++;const payload=route.request().postDataJSON();lastPayload=payload;assert.equal(payload.source_detection_job_id,sourceId);assert.equal(payload.single_subject_confirmed,true);return json(parent());}
 if(u.pathname.endsWith('/failure'))return json({job_id:parentId,code:'facefusion_insufficient_vram'});
 if(u.pathname.endsWith('/choice')){const input=route.request().postDataJSON();choice={choice:input.choice,media_id:input.choice==='original'?videoId:candidateId};return json(parent());}
 return route.fulfill({status:404,body:''});
});
try{
 await page.goto('http://test/tools/identity-calibration?source_detection_job_id='+sourceId);
 await page.waitForFunction(()=>document.getElementById('sourceStatus').textContent.includes('已恢复'));
 assert((await page.locator('#sourceInfo').textContent()).includes('人物 A'));
 assert.equal(submissions,0);assert.equal(await page.locator('#autoFrame').isChecked(),true);assert.equal(await page.locator('#frame').isDisabled(),true);
 await page.locator('#submit').click();assert.equal(submissions,0,'explicit confirmation is required');
 await page.locator('#single').check();await page.locator('#submit').click();
 await page.waitForFunction(()=>document.getElementById('receipt').textContent.includes('已保存')&&!document.getElementById('submit').disabled);
 assert.equal(submissions,1);assert.equal(await page.locator('#refresh').isEnabled(),true);
 status='succeeded';await page.locator('#refresh').click();await page.locator('#review:not([hidden])').waitFor();
 await page.waitForFunction(()=>document.getElementById('videoStatus').textContent.includes('逐段对比'));
 assert((await page.locator('#summary').textContent()).includes('原片'));
 assert.equal(await page.locator('#samples tr').count(),1);
 await page.locator('#choose').click();await page.waitForFunction(()=>document.getElementById('choice').textContent.includes('已选用'));
 assert.equal(choice.media_id,candidateId);
 await page.locator('#keep').click();await page.waitForFunction(()=>document.getElementById('choice').textContent.includes('已保留'));
 assert.equal(choice.media_id,videoId);assert.equal(source.result.samples[0].similarity,.2);
 await page.screenshot({path:tmpdir()+'/prism-calibration-desktop.png',fullPage:true});
 await page.locator('#restore').click();await page.waitForFunction(()=>document.getElementById('sourceStatus').textContent.includes('已恢复'));
 assert.equal(await page.locator('#single').isChecked(),false,'restoration never silently confirms a new run');
 assert.equal(submissions,1);
 // Range changes reset explicit confirmation and target frame; invalid bounds never submit.
 await page.locator('#clipMode').selectOption('clip');
 await page.locator('#clipStart').fill('9');await page.locator('#clipEnd').fill('13');
 assert((await page.locator('#clipSummary').textContent()).includes('节选 4 秒'));
 await page.locator('#single').check();await page.locator('#clipEnd').fill('14');
 assert.equal(await page.locator('#single').isChecked(),false);
 await page.locator('#clipEnd').fill('13');await page.locator('#single').check();
 await page.locator('#submit').click();await page.waitForFunction(()=>document.getElementById('receipt').textContent.includes('已保存')&&!document.getElementById('submit').disabled);
 assert.equal(submissions,2);assert.deepEqual(lastPayload.clip,{start_seconds:9,end_seconds:13});
 await page.locator('#refresh').click();await page.locator('#review:not([hidden])').waitFor();
 assert((await page.locator('#originalCaption').textContent()).includes('9～13'));
 await page.waitForFunction(()=>document.getElementById('history').textContent.includes('9～13 秒'));
 assert((await page.locator('#samples tr').first().textContent()).includes('原片 9 秒'));
 await page.locator('#restore').click();await page.waitForFunction(()=>document.getElementById('sourceStatus').textContent.includes('已恢复'));
 assert.equal(await page.locator('#clipMode').inputValue(),'clip');assert.equal(await page.locator('#clipStart').inputValue(),'9');assert.equal(await page.locator('#clipEnd').inputValue(),'13');
 assert.equal(await page.locator('#single').isChecked(),false);assert.equal(submissions,2);
 await page.locator('#clipEnd').fill('16');await page.locator('#single').check();await page.locator('#submit').click();
 assert.equal(submissions,2);assert((await page.locator('#receipt').textContent()).includes('超出'));
 // A new face is previewed, saved once on submit, restored from its saved ID.
 await page.locator('#clipEnd').fill('13');const originalImage=await page.locator('#referenceFace').getAttribute('src');
 await page.locator('#replacementFace').setInputFiles({name:'new-face.png',mimeType:'image/png',buffer:fixture});
 await page.waitForFunction(()=>document.getElementById('referenceStatus').textContent.includes('已选择新参考脸'));
 assert.equal(await page.locator('#single').isChecked(),false);assert.notEqual(await page.locator('#referenceFace').getAttribute('src'),originalImage);
 await page.locator('#resetFace').click();await page.waitForFunction(()=>document.getElementById('referenceStatus').textContent.includes('已恢复原检测参考脸'));assert.equal(await page.locator('#referenceFace').getAttribute('src'),originalImage);
 await page.locator('#replacementFace').setInputFiles({name:'new-face.png',mimeType:'image/png',buffer:fixture});await page.waitForFunction(()=>document.getElementById('referenceStatus').textContent.includes('已选择新参考脸'));await page.locator('#single').check();
 await page.locator('#submit').click();await page.waitForFunction(()=>document.getElementById('receipt').textContent.includes('已保存')&&!document.getElementById('submit').disabled);
 assert.equal(submissions,3);assert.equal(uploads,1);assert.equal(lastPayload.reference_media_id,'66666666-6666-4666-8666-666666666666');
 await page.locator('#refresh').click();await page.locator('#review:not([hidden])').waitFor();
 await page.locator('#restore').click();await page.waitForFunction(()=>document.getElementById('referenceStatus').textContent.includes('已恢复本任务保存的新参考脸')&&document.getElementById('sourceStatus').textContent.includes('已恢复'));
 assert.equal(await page.locator('#single').isChecked(),false);assert.equal(await page.locator('#resetFace').isEnabled(),true);
 assert.equal(submissions,3);assert.equal(uploads,1);
 // Crop an uploaded group/card, save original + crop, restore original rectangle and exact face.
 await page.locator('#replacementFace').setInputFiles({name:'group-card.png',mimeType:'image/png',buffer:fixture});
 await page.waitForFunction(()=>document.getElementById('referenceStatus').textContent.includes('已选择新参考脸'));
 async function dragCrop(){await page.locator('#faceCropCanvas').scrollIntoViewIfNeeded();const r=await page.locator('#faceCropCanvas').boundingBox();await page.mouse.move(r.x+r.width*.5,r.y+r.height*.7);await page.mouse.down();await page.mouse.move(r.x+r.width*.1,r.y+r.height*.1,{steps:8});await page.mouse.up();}
 await dragCrop();assert.equal(await page.locator('#applyFaceCrop').isEnabled(),true);
 await page.locator('#applyFaceCrop').click();await page.waitForFunction(()=>document.getElementById('faceCropStatus').textContent.includes('已使用框选人脸'));
 await page.waitForFunction(()=>document.getElementById('referenceFace').naturalWidth>0&&document.getElementById('referenceFace').naturalWidth<600);
 assert.equal(await page.locator('#single').isChecked(),false);
 await page.locator('#resetFaceCrop').click();await page.waitForFunction(()=>document.getElementById('referenceFace').naturalWidth===600);
 await dragCrop();await page.locator('#applyFaceCrop').click();await page.waitForFunction(()=>document.getElementById('referenceFace').naturalWidth>0&&document.getElementById('referenceFace').naturalWidth<600);
 const cropSize=await page.locator('#referenceFace').evaluate(e=>[e.naturalWidth,e.naturalHeight]);
 await page.locator('#single').check();await page.locator('#submit').click();await page.waitForFunction(()=>document.getElementById('receipt').textContent.includes('已保存')&&!document.getElementById('submit').disabled);
 assert.equal(submissions,4);assert.equal(uploads,3);assert.notEqual(lastPayload.reference_crop.original_media_id,lastPayload.reference_media_id);
 assert.equal(lastPayload.reference_crop.box.width,cropSize[0]);assert.equal(lastPayload.reference_crop.box.height,cropSize[1]);
 await page.locator('#refresh').click();await page.locator('#review:not([hidden])').waitFor();
 await page.locator('#restore').click();await page.waitForFunction(()=>document.getElementById('sourceStatus').textContent.includes('已恢复')&&document.getElementById('faceCropStatus').textContent.includes('已恢复原图裁剪范围'));
 await page.waitForFunction(w=>document.getElementById('referenceFace').naturalWidth===w,cropSize[0]);
 assert.equal(await page.locator('#faceCropCanvas').evaluate(e=>e.width),600);assert.equal(await page.locator('#single').isChecked(),false);
 assert.equal(submissions,4);assert.equal(uploads,3);
 await page.screenshot({path:tmpdir()+'/prism-calibration-crop.png',fullPage:true});
 await page.locator('#resetFaceCrop').click();await page.waitForFunction(()=>document.getElementById('referenceFace').naturalWidth===600);
 status='failed';await page.locator('#refresh').click();await page.waitForFunction(()=>document.getElementById('status').textContent.includes('显存不足'));
 assert((await page.locator('#status').textContent()).includes('等待 GPU 资源空闲'));assert.equal(submissions,4);
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:tmpdir()+'/prism-calibration-mobile.png',fullPage:true});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 assert.deepEqual(errors,[]);console.log('PASS: saved detection inputs, explicit target confirmation, asynchronous submission, before/after comparison, candidate/original choices, restore without auto-submit, clip bounds and time mapping, face crop/reset/provenance/restore, mobile layout.');
}finally{await browser.close();}
