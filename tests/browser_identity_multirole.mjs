// Mocked HTTP only: checks multi-selection, automatic crops, names, restore and failed cards.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const {chromium}=await import(process.env.PRISM_PLAYWRIGHT_MODULE||'playwright');
const root=fileURLToPath(new URL('../src/lumenx_prism/static/',import.meta.url));
const legacy=await readFile(new URL('./browser_identity_detection.mjs',import.meta.url),'utf8');
const image=Buffer.from(legacy.match(/const fixture=Buffer.from\('([^']+)'/)[1],'base64');
const browser=await chromium.launch({headless:true,args:['--no-sandbox'],...(process.env.PRISM_CHROMIUM_PATH?{executablePath:process.env.PRISM_CHROMIUM_PATH}:{})});
const page=await browser.newPage({viewport:{width:1500,height:1000}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
const source='22222222-2222-4222-8222-222222222222',video='c80c1746-e24f-5c65-88e3-3713b9f85890';
const refs=['11111111-1111-4111-8111-111111111111','33333333-3333-4333-8333-333333333333','44444444-4444-4444-8444-444444444444'];
let submitted,job,previews=0;
await page.route('http://test/**',async route=>{
 const url=new URL(route.request().url()),p=url.pathname;
 const json=(body,status=200)=>route.fulfill({json:body,status});
 if(p.startsWith('/static/'))return route.fulfill({body:await readFile(root+p.slice(8)),contentType:p.endsWith('.js')?'text/javascript':'text/css'});
 if(p==='/tools/identity-detection')return route.fulfill({body:await readFile(root+'identity-detection.html'),contentType:'text/html'});
 if(p==='/v1/model-configs')return json({items:[{id:'model',enabled:true,kind:'video',provider:'insightface',protocol:'custom_http',base_url:'http://identity',name:'身份检测',model:'buffalo_l'}],has_more:false});
 if(p==='/v1/jobs')return json({items:[],has_more:false,total:0});
 if(p==='/v1/jobs/'+source)return json({id:source,type:'video_generation',request:{engine:'standalone',mode:'ref2va'},input_revision:1});
 if(p===`/v1/videos/h3/ref2va/jobs/${source}/versions`)return json({items:[{version:1,request:{name:'双角色',reference_media_ids:refs},result:{artifacts:[{id:video}]}}]});
 if(p.startsWith('/v1/media/')&&p.endsWith('/download'))return route.fulfill({body:image,contentType:'image/png'});
 if(p==='/v1/videos/identity-detection/reference-face'){
  const body=route.request().postDataJSON();previews++;
  if(body.reference_media_id===refs[2])return json({detail:{code:'identity_reference_no_face'}},422);
  return json({name:body.reference_media_id===refs[0]?'林月':'',reference:{id:'crop-'+body.reference_media_id},selection:{detected_faces:2,strategy:'largest_face'}});
 }
 if(p==='/v2/videos/identity-detection/jobs'){
  submitted=route.request().postDataJSON();
  job={id:'multi-job',type:'identity_detection',status:'succeeded',request:submitted,result:{schema_version:2,sample_interval_seconds:1,
   samples:[{timestamp_seconds:0,status:'matched',characters:submitted.characters.map((c,i)=>({character_id:c.character_id,display_name:c.name||String.fromCharCode(65+i),status:'matched',similarity:.9})),face_boxes:[]}],
   characters:submitted.characters.map((c,i)=>({character_id:c.character_id,display_name:c.name||String.fromCharCode(65+i),matched_samples:1,total_samples:1,selection:{detected_faces:2},reference:{id:'crop-'+c.reference_media_id},anomaly_intervals:[]})),artifacts:[]}};
  return json(job,202);
 }
 if(p==='/v1/jobs/multi-job')return json(job);
 return route.fulfill({status:404,body:p});
});
try{
 await page.goto(`http://test/tools/identity-detection?source_job_id=${source}&input_revision=1&video_media_id=${video}`);
 await page.waitForFunction(()=>document.querySelectorAll('#sourceReferences button').length===3);
 assert.equal(await page.locator('#multiMode').isChecked(),true);
 await page.locator('#sourceReferences button').nth(0).click();
 await page.waitForFunction(()=>document.querySelector('#multiRoles').textContent.includes('已自动裁脸'));
 await page.locator('#sourceReferences button').nth(1).click();
 await page.waitForFunction(()=>document.querySelectorAll('#multiRoles .identity-role').length===2&&!document.querySelector('#multiRoles').textContent.includes('正在自动'));
 assert.equal(await page.locator('#sourceReferences button[aria-pressed=true]').count(),2);
 assert.equal(await page.locator('#multiRoles input').nth(0).inputValue(),'林月');
 assert.match(await page.locator('#multiRoles').innerText(),/角色 B/);
 await page.locator('#sourceReferences button').nth(2).click();
 await page.waitForFunction(()=>document.querySelector('#multiRoles').textContent.includes('未检测到人脸'));
 await page.locator('#submit').click();
 assert.match(await page.locator('#status').innerText(),/失败角色手动调整/);
 await page.locator('#multiRoles .identity-role').nth(2).getByRole('button',{name:'移除此角色'}).click();
 await page.locator('#submit').click();
 await page.waitForFunction(()=>document.querySelector('#summary').textContent.includes('2 个角色'));
 assert.equal(submitted.characters.length,2);
 assert.deepEqual(submitted.characters.map(c=>c.reference_media_id),refs.slice(0,2));
 assert.deepEqual(submitted.characters.map(c=>c.reference_mode),['auto','auto']);
 assert.equal(submitted.characters[0].name,'林月');
 assert.equal(await page.locator('#calibrationLink').isVisible(),false);
 await page.locator('#restoreInput').click();
 await page.waitForFunction(()=>document.querySelector('#status').textContent.includes('已恢复全部角色'));
 assert.equal(await page.locator('#multiRoles .identity-role').count(),2);
 assert.equal(await page.locator('#multiRoles [data-role-original]').count(),2,'restore must show both original character cards');
 assert.equal(await page.locator('#multiRoles [data-role-crop]').count(),2,'restore must retain the actual cropped faces');
 await page.waitForFunction(()=>[...document.querySelectorAll('#multiRoles [data-role-original],#multiRoles [data-role-crop]')].every(image=>image.complete&&image.naturalWidth>0));
 assert.equal(previews,3,'restore should read saved reference crops, not rerun inference');
 assert.equal(errors.length,0,errors.join('\n'));
 console.log('PASS multi-role selection, auto crops, names, result, restore and no-face gate');
}finally{await browser.close();}
