import {test,expect,type Browser,type Page,type Route} from '@playwright/test';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {login,post,startInPlayer,csrfHeaders} from './exam-helpers';
import {materialPdf} from '../demo/materialPdf';
import {moreOptions} from './navigation';
import type {Course,Material,GuestTraining} from '../src/types';
const url=(path:string)=>(process.env.E2E_SUBPATH||'')+path;
const videoPath=fileURLToPath(new URL('./fixtures/synthetic-video.mp4',import.meta.url));
const questions=[{type:'single',description:'Choose the marked route.',options:['Marked walkway','Loading dock'],solution:[0],points:100}];
async function write<T>(page:Page,path:string,data:unknown,method='PATCH'):Promise<T>{
  const response=await page.request.fetch(url('/api/'+path),{method,headers:await csrfHeaders(page),data});
  expect(response.ok(),await response.text()).toBeTruthy();return response.json();
}
async function fixture(page:Page,prefix:string,upload:boolean|'video'=true,selfPaced=false){
  await login(page);
  const stamp=Date.now(),title=`${prefix} workshop ${stamp}`,materialTitle=`Reference ${prefix} guide ${stamp}`;
  const course=await post<Course>(page,'courses/',{title,published:true,delivery_mode:selfPaced?'self_paced':'scheduled',venue:'online',requires_approval:false,blocks:[{type:'text',text:`Lesson evidence ${stamp}`}],content_timing:'always'});
  const session=selfPaced?null:await post<{id:number;revision:number}>(page,`courses/${course.id}/sessions/`,{title:`Workshop ${stamp}`,starts_at:new Date(Date.now()+86400000).toISOString(),ends_at:new Date(Date.now()+90000000).toISOString(),capacity:30});
  const exam=await post<{id:number;title:string}>(page,'exams/',{title:`Checkpoint ${prefix} rules ${stamp}`,published:true,style:'standard',audience:'all',duration_minutes:30,max_attempts:2,retry_interval_minutes:0,shuffle_options:false,courses:[course.id],questions});
  let material:Material|undefined;
  if(upload==='video'){
    const bytes=await readFile(videoPath),headers=await csrfHeaders(page),base=url(`/api/courses/${course.id}/materials/`);
    const started=await page.request.post(base+'uploads/',{headers,data:{filename:'synthetic-video.mp4',size:bytes.length}});
    expect(started.status()).toBe(201);
    const {upload:token,part_size}=await started.json();
    for(let offset=0;offset<bytes.length;offset+=part_size){
      const part=await page.request.post(base+'uploads/part/',{headers,multipart:{upload:token,offset:String(offset),part:{name:'part',mimeType:'application/octet-stream',buffer:bytes.subarray(offset,offset+part_size)}}});
      expect(part.status()).toBe(200);
    }
    const finished=await page.request.post(base,{headers,data:{upload:token,title:materialTitle,access:'view',timing:'outside'}});
    expect(finished.status()).toBe(201);material=await finished.json();
  }else if(upload){
    const response=await page.request.post(url(`/api/courses/${course.id}/materials/`),{headers:await csrfHeaders(page),multipart:{title:materialTitle,file:{name:'reference.pdf',mimeType:'application/pdf',buffer:Buffer.from(materialPdf())},access:'view',timing:'after'}});
    expect(response.status()).toBe(201);material=await response.json();
  }
  return {course,session,exam,material,materialTitle,stamp};
}
async function learnerFor(page:Page,browser:Browser,f:Awaited<ReturnType<typeof fixture>>){
  const username=`mat-${f.stamp}`,password='Material-browser-check-2026!';
  await post(page,'users/',{username,email:`${username}@example.test`,password,role:'learner'});
  const context=await browser.newContext({baseURL:new URL(page.url()).origin}),learner=await context.newPage();
  await login(learner,username,password);
  await post(learner,`courses/${f.course.id}/enroll/`,f.session?{session:f.session.id}:{});
  return {context,learner};
}
async function submit(page:Page){
  await page.getByRole('radio',{name:/Marked walkway$/}).check();
  await expect(page.getByRole('status')).toHaveText('Answers saved automatically');
  await page.getByRole('button',{name:'Finish and submit',exact:true}).click();
  await page.getByRole('dialog',{name:'Confirm submission',exact:true}).getByRole('button',{name:'Confirm submission',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Congratulations, you passed',exact:true})).toBeVisible();
}
async function verify(page:Page,email:string){
  const fs=await import('node:fs/promises'),path=await import('node:path');
  await page.getByRole('textbox',{name:'Email',exact:true}).fill(email);
  await page.getByRole('button',{name:'Send verification code',exact:true}).click();
  await expect(page.getByRole('status')).toHaveText(`A verification code has been sent to ${email}.`);
  let code='';await expect.poll(async()=>{
    for(const file of await fs.readdir(process.env.TEST_EMAIL_DIR!)){
      const message=await fs.readFile(path.join(process.env.TEST_EMAIL_DIR!,file),'utf8');
      if(message.includes('To: '+email))code=message.match(/^Your verification code: (\d{6})\s*$/m)?.[1]||'';
    }return code.length;
  }).toBe(6);
  await page.getByRole('textbox',{name:'Six-digit verification code',exact:true}).fill(code);
  await page.getByRole('button',{name:'Verify and continue',exact:true}).click();
}
async function noOverflow(page:Page){
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  const dialog=page.getByRole('dialog');
  if(await dialog.count())expect(await dialog.last().evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true);
}

async function openViewer(page:Page,f:Awaited<ReturnType<typeof fixture>>,video=false){
  await page.locator('.material-row').filter({hasText:f.materialTitle}).getByRole('button',{name:f.materialTitle,exact:true}).click();
  const viewer=page.getByRole('dialog',{name:f.materialTitle,exact:true});
  if(video){
    await expect(viewer.locator('video')).toBeVisible();
    await expect.poll(()=>viewer.locator('video').evaluate((node:HTMLVideoElement)=>node.videoWidth)).toBeGreaterThan(0);
    return viewer;
  }
  await expect(viewer.locator('canvas').first()).toBeVisible({timeout: 20000});
  await expect.poll(()=>viewer.locator('canvas').first().evaluate((node:HTMLCanvasElement)=>node.width)).toBeGreaterThan(0);
  return viewer;
}

test('an account viewer clears an open PDF on the periodic check when another tab starts the quiz',async({page,browser})=>{
  test.setTimeout(120000);
  const f=await fixture(page,'Maple');
  await write(page,`courses/${f.course.id}/materials/${f.material!.id}/`,{timing:'outside'});
  const {context,learner}=await learnerFor(page,browser,f);
  try{
    await learner.clock.install();
    await learner.goto(url(`/courses?course=${f.course.id}`));
    const viewer=await openViewer(learner,f);
    await learner.clock.pauseAt(await learner.evaluate(()=>Date.now()+1000));
    // Block event-triggered checks so only the interval can remove this viewer.
    await learner.evaluate(()=>{
      for(const name of ['focus','online'])window.addEventListener(name,event=>event.stopImmediatePropagation(),true);
      document.addEventListener('visibilitychange',event=>event.stopImmediatePropagation(),true);
    });
    const sitting=await context.newPage();
    await startInPlayer(sitting,f.exam.id);
    await expect(viewer.locator('canvas')).toHaveCount(1);
    const refused=learner.waitForResponse(r=>r.url().endsWith(`/materials/${f.material!.id}/view-status/`));
    await learner.clock.runFor(15_000);
    expect((await refused).status()).toBe(403);
    await expect(viewer.locator('canvas')).toHaveCount(0);
    await expect(viewer.getByRole('alert')).toHaveText('This material is not available at this time.');
    // Refresh must show the row's lock while retaining the viewer's message.
    const row=learner.locator('.material-row').filter({hasText:f.materialTitle});
    await expect(row.getByText('After the quiz',{exact:true})).toBeVisible();
    await expect(row.getByRole('button',{name:f.materialTitle,exact:true})).toHaveCount(0);
    await learner.clock.resume();
    await submit(sitting);
    await viewer.getByRole('button',{name:'Close',exact:true}).click();
    await learner.reload();
    await openViewer(learner,f);
  }finally{await context.close();}
});

test('a general link viewer clears an open PDF on visibility when its visitor starts the quiz in another tab',async({page,browser})=>{
  test.skip(!process.env.TEST_EMAIL_DIR,'Requires the test-only file email backend.');test.setTimeout(120000);
  const f=await fixture(page,'Willow');
  await write(page,`courses/${f.course.id}/materials/${f.material!.id}/`,{timing:'outside'});
  const link=await post<{url:string}>(page,'general-invitations/',{exam:f.exam.id,materials:'set'});
  const context=await browser.newContext({baseURL:new URL(page.url()).origin}),guest=await context.newPage();
  try{
    await guest.clock.install();
    await guest.goto(link.url);await verify(guest,`willow-${f.stamp}@example.com`);
    const viewer=await openViewer(guest,f);
    await guest.clock.pauseAt(await guest.evaluate(()=>Date.now()+1000));
    const sitting=await context.newPage();
    // Reuse the verified session, without exchanging a second invitation.
    await sitting.goto(url('/invite'));
    await sitting.getByRole('button',{name:'Start exam',exact:true}).click();
    await expect(sitting.getByRole('radio',{name:/Marked walkway$/})).toBeVisible();
    const refused=guest.waitForResponse(r=>r.url().endsWith(`/materials/${f.material!.id}/view-status/`));
    await guest.evaluate(()=>{
      Object.defineProperty(document,'visibilityState',{configurable:true,value:'visible'});
      document.dispatchEvent(new Event('visibilitychange'));
    });
    expect((await refused).status()).toBe(403);
    await expect(viewer.locator('canvas')).toHaveCount(0);
    await expect(viewer.getByRole('alert')).toHaveText('This material is not available at this time.');
    await guest.clock.resume();
    await submit(sitting);
    await viewer.getByRole('button',{name:'Close',exact:true}).click();
    await guest.reload();
    await openViewer(guest,f);
  }finally{await context.close();}
});

test('a viewer tolerates one lost check, resets on confirmation and clears after two consecutive lost checks',async({page,browser})=>{
  const f=await fixture(page,'Aspen');
  await write(page,`courses/${f.course.id}/materials/${f.material!.id}/`,{timing:'outside'});
  const {context,learner}=await learnerFor(page,browser,f);
  let checks=0;
  const pattern=`**/api/courses/${f.course.id}/materials/${f.material!.id}/view-status/`;
  await learner.route(pattern,async route=>{
    checks++;
    if(checks===2)await route.continue();
    else await route.abort('failed');
  });
  try{
    await learner.clock.install();await learner.goto(url(`/courses?course=${f.course.id}`));
    const viewer=await openViewer(learner,f);
    await learner.clock.pauseAt(await learner.evaluate(()=>Date.now()+1000));
    // All checks below are driven by events, with the interval held still.
    const failed=()=>learner.waitForEvent('requestfailed',{predicate:r=>r.url().endsWith('/view-status/')});
    const first=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('focus')));await first;
    await learner.clock.runFor(1);
    await expect(viewer.locator('canvas')).toHaveCount(1);
    const confirmed=learner.waitForResponse(r=>r.url().endsWith('/view-status/'));
    await learner.evaluate(()=>window.dispatchEvent(new Event('online')));
    const confirmation=await confirmed;expect(confirmation.status()).toBe(204);await confirmation.finished();
    await learner.clock.runFor(1);
    await expect(viewer.locator('canvas')).toHaveCount(1);
    const third=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('focus')));await third;
    await learner.clock.runFor(1);
    await expect(viewer.locator('canvas')).toHaveCount(1);
    const fourth=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('online')));await fourth;
    await expect(viewer.locator('canvas')).toHaveCount(0);
    await expect(viewer.getByRole('alert')).toHaveText('The material could not be opened.');
    expect(checks).toBe(4);
    await learner.clock.runFor(30_000);expect(checks).toBe(4);
    await viewer.getByRole('button',{name:'Close',exact:true}).click();
    await learner.clock.resume();await learner.unroute(pattern);
    await openViewer(learner,f);
  }finally{await context.close();}
});

test('organizer saves PDF access and availability immediately across reload',async({page})=>{
  const f=await fixture(page,'Amber',false);
  await page.goto(url(`/authoring/${f.course.id}?settings=1`));
  const section=page.locator('.materials-section');
  await section.getByLabel('Title',{exact:true}).fill(f.materialTitle);
  await section.locator('input[type=file]').setInputFiles({name:'reference.pdf',mimeType:'application/pdf',buffer:Buffer.from(materialPdf())});
  await section.getByRole('button',{name:'Add material',exact:true}).click();
  const row=section.locator('.material-row').filter({hasText:f.materialTitle});
  await row.getByRole('combobox',{name:'Access',exact:true}).selectOption('view');
  await expect(row.getByRole('combobox',{name:'Available',exact:true})).toBeEnabled();
  await row.getByRole('combobox',{name:'Available',exact:true}).selectOption('after');
  await expect(row.getByRole('combobox',{name:'Access',exact:true})).toBeEnabled();
  await page.reload();
  await expect(row.getByRole('combobox',{name:'Access',exact:true})).toHaveValue('view');
  await expect(row.getByRole('combobox',{name:'Available',exact:true})).toHaveValue('after');
});

test('manager reference access returns after finishing an own assessment',async({page,context})=>{
  const f=await fixture(page,'Juniper',false);
  await page.goto(url(`/authoring/${f.course.id}?settings=1`));
  const section=page.locator('.materials-section');
  await section.getByLabel('Title',{exact:true}).fill(f.materialTitle);
  await section.locator('input[type=file]').setInputFiles({name:'reference.pdf',mimeType:'application/pdf',buffer:Buffer.from(materialPdf())});
  await section.getByRole('combobox',{name:'Available',exact:true}).selectOption({label:'Before and after the quiz'});
  await section.getByRole('button',{name:'Add material',exact:true}).click();
  await expect(section.getByRole('link',{name:f.materialTitle,exact:true})).toBeVisible();
  const closedTitle=`Preparation Juniper notes ${f.stamp}`;
  await post(page,`courses/${f.course.id}/materials/`,{title:closedTitle,url:'https://example.test/preparation',timing:'before'});
  await startInPlayer(page,f.exam.id);
  const coursePage=await context.newPage();
  try{
    await coursePage.goto(url(`/courses?course=${f.course.id}`));
    const row=coursePage.locator('.material-row').filter({hasText:f.materialTitle});
    // During and later currently share this state text.
    await expect(row.getByText('After the quiz',{exact:true})).toBeVisible();
    await expect(row.getByRole('link')).toHaveCount(0);
    await expect(row.getByRole('button')).toHaveCount(0);
    await expect(coursePage.getByText(closedTitle,{exact:true})).toHaveCount(0);
    await coursePage.goto(url(`/authoring/${f.course.id}?settings=1`));
    const closed=coursePage.locator('.material-row').filter({hasText:closedTitle});
    await expect(closed.getByText(closedTitle,{exact:true})).toBeVisible();
    await expect(closed.getByRole('combobox',{name:'Available',exact:true})).toHaveValue('before');
    await expect(closed.getByRole('button',{name:'Move material up',exact:true})).toBeEnabled();
    await expect(closed.getByRole('link')).toHaveCount(0);
    await expect(coursePage.getByRole('link',{name:f.materialTitle,exact:true})).toHaveCount(0);
    await submit(page);
    await coursePage.goto(url(`/courses?course=${f.course.id}`));
    await expect(row.getByRole('link',{name:f.materialTitle,exact:true})).toBeVisible();
    await expect(row.getByText('After the quiz',{exact:true})).toHaveCount(0);
  }finally{await coursePage.close();}
});

test('long PDF releases distant canvases and redraws them without changing scroll height',async({page})=>{
  const f=await fixture(page,'Granite',false);
  await page.setViewportSize({width:390,height:844});
  const uploaded=await page.request.post(url(`/api/courses/${f.course.id}/materials/`),{
    headers:await csrfHeaders(page),multipart:{title:f.materialTitle,access:'view',timing:'always',file:{name:'long.pdf',mimeType:'application/pdf',buffer:Buffer.from(materialPdf(12))}},
  });
  expect(uploaded.status()).toBe(201);
  await page.goto(url(`/authoring/${f.course.id}?settings=1`));
  const saves:string[]=[];
  page.on('request',request=>{if(request.method()==='PATCH')saves.push(new URL(request.url()).pathname);});
  await page.getByRole('button',{name:f.materialTitle,exact:true}).click();
  const viewer=page.getByRole('dialog',{name:f.materialTitle,exact:true});
  await expect(viewer.locator('.material-page-sized')).toHaveCount(12);
  const first=viewer.getByRole('img',{name:'Page 1',exact:true}),last=viewer.getByRole('img',{name:'Page 12',exact:true});
  const drawn=async(canvas:typeof first)=>expect.poll(()=>canvas.evaluate((node:HTMLCanvasElement)=>{
    if(!node.width||!node.height)return false;
    const pixels=node.getContext('2d')!.getImageData(0,0,node.width,Math.ceil(node.height/4)).data;
    for(let i=0;i<pixels.length;i+=4)if(pixels[i+3]===255&&Math.min(pixels[i],pixels[i+1],pixels[i+2])<250)return true;
    return false;
  })).toBe(true);
  await drawn(first);
  const height=await viewer.evaluate(node=>node.scrollHeight);
  await viewer.evaluate(node=>{node.scrollTop=node.scrollHeight;});
  await drawn(last);
  await expect.poll(()=>first.evaluate((node:HTMLCanvasElement)=>node.width)).toBe(0);
  expect(await viewer.evaluate(node=>node.scrollHeight)).toBe(height);
  await viewer.evaluate(node=>{node.scrollTop=0;});
  await drawn(first);
  await expect.poll(()=>last.evaluate((node:HTMLCanvasElement)=>node.width)).toBe(0);
  expect(await viewer.evaluate(node=>node.scrollHeight)).toBe(height);
  expect(saves,'Opening a material must not submit the settings form').toEqual([]);
});

test('enrolled reader unlocks an internal viewer after submitting a linked assessment',async({page,browser})=>{
  const f=await fixture(page,'Birch'),{context,learner}=await learnerFor(page,browser,f);
  try{
    await learner.goto(url(`/courses?course=${f.course.id}`));
    const row=learner.locator('.material-row').filter({hasText:f.materialTitle});
    await expect(row.getByText('After the quiz',{exact:true})).toBeVisible();
    await expect(row.getByRole('link')).toHaveCount(0);await expect(row.getByRole('button')).toHaveCount(0);
    await startInPlayer(learner,f.exam.id);await submit(learner);
    await learner.goto(url(`/courses?course=${f.course.id}`));
    await expect(row.getByRole('link')).toHaveCount(0);
    const opener=row.getByRole('button',{name:f.materialTitle,exact:true});await opener.click();
    const viewer=learner.getByRole('dialog',{name:f.materialTitle,exact:true});
    await expect(viewer.locator('canvas').first()).toBeVisible({timeout: 20000});await expect(viewer.getByRole('link')).toHaveCount(0);
    await learner.keyboard.press('Escape');await expect(opener).toBeFocused();
    const response=await learner.request.get(url(`/api/courses/${f.course.id}/materials/`));
    const material=(await response.json() as Material[]).find(m=>m.id===f.material!.id)!;
    const direct=await context.newPage();const refused=await direct.goto(material.view_url!);expect(refused?.status()).toBe(403);
  }finally{await context.close();}
});

test('text lesson gating changes from its reason to content after a submission',async({page,browser})=>{
  const f=await fixture(page,'Cedar',false,true);
  await page.goto(url(`/authoring?course=${f.course.id}&action=edit`));
  await page.getByRole('combobox',{name:'Lessons available',exact:true}).selectOption('after');
  await page.getByRole('button',{name:'Save course',exact:true}).click();
  const {context,learner}=await learnerFor(page,browser,f);
  try{
    await learner.goto(url(`/courses?course=${f.course.id}&action=learn`));
    await expect(learner.getByText('Lessons open after the quiz.',{exact:true})).toBeVisible();
    await expect(learner.getByText(`Lesson evidence ${f.stamp}`,{exact:true})).toHaveCount(0);
    await startInPlayer(learner,f.exam.id);await submit(learner);
    await learner.goto(url(`/courses?course=${f.course.id}&action=learn`));
    await expect(learner.getByText(`Lesson evidence ${f.stamp}`,{exact:true})).toBeVisible();
  }finally{await context.close();}
});

test('general invitation override releases guest material following completion',async({page,browser})=>{
  test.skip(!process.env.TEST_EMAIL_DIR,'Requires the test-only file email backend.');test.setTimeout(120000);
  const f=await fixture(page,'Dune');
  // Material itself is always open; the general link is the setting that closes it.
  await write(page,`courses/${f.course.id}/materials/${f.material!.id}/`,{timing:'always'});
  const link=await post<{url:string}>(page,'general-invitations/',{exam:f.exam.id,materials:'after'});
  const context=await browser.newContext({baseURL:new URL(page.url()).origin}),guest=await context.newPage();
  try{
    await guest.goto(link.url);await verify(guest,`dune-${f.stamp}@example.com`);
    const row=guest.locator('.material-row').filter({hasText:f.materialTitle});
    await expect(row.getByText('After the quiz',{exact:true})).toBeVisible();await expect(row.getByRole('button')).toHaveCount(0);await expect(row.getByRole('link')).toHaveCount(0);
    await guest.getByRole('button',{name:'Start exam',exact:true}).click();await submit(guest);
    await guest.getByRole('button',{name:'Back to invitation',exact:true}).click();
    await expect(row.getByRole('button',{name:f.materialTitle,exact:true})).toBeVisible();
  }finally{await context.close();}
});

test('training visitor verifies starts returns to results and loses a disabled link',async({page,browser})=>{
  test.skip(!process.env.TEST_EMAIL_DIR,'Requires the test-only file email backend.');test.setTimeout(120000);
  const f=await fixture(page,'Elm');
  await page.context().grantPermissions(['clipboard-read','clipboard-write']);
  await page.goto(url(`/authoring/${f.course.id}`));
  await page.getByRole('button',{name:'Link without registration',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Link without registration',exact:true});
  await dialog.getByRole('combobox',{name:'Materials and lessons',exact:true}).selectOption('always');
  await expect(dialog.getByLabel('Valid for (days)',{exact:true})).toHaveValue('90');
  await dialog.getByRole('button',{name:'Create link',exact:true}).click();
  await dialog.getByRole('button',{name:'Copy link',exact:true}).click();
  const link=await page.evaluate(()=>navigator.clipboard.readText());
  const context=await browser.newContext({baseURL:new URL(page.url()).origin}),guest=await context.newPage();
  try{
    await guest.goto(link);await expect.poll(()=>new URL(guest.url()).hash).toBe('');await verify(guest,`elm-${f.stamp}@example.com`);
    await expect(guest.getByRole('heading',{name:f.course.title,exact:true})).toBeVisible();
    await expect(guest.getByRole('button',{name:f.materialTitle,exact:true})).toBeVisible();
    await guest.reload();await expect(guest.getByRole('heading',{name:f.course.title,exact:true})).toBeVisible();
    await guest.getByRole('button',{name:'Start quiz',exact:true}).click();
    await guest.getByRole('button',{name:'Start exam',exact:true}).click();await submit(guest);
    await guest.getByRole('button',{name:'Back to training',exact:true}).click();
    const card=guest.locator('section').filter({has:guest.getByRole('heading',{name:f.exam.title,exact:true})});
    await expect(card.getByText(/Last result: Passed/)).toBeVisible();
    await dialog.getByRole('button',{name:'Disable',exact:true}).click();
    const confirmation=page.getByRole('dialog',{name:'Disable link?',exact:true});
    await expect(confirmation).toContainText('Disabling this link revokes access immediately, including exams in progress. Existing records are retained.');
    await confirmation.getByRole('button',{name:'Cancel',exact:true}).click();
    await guest.reload();await expect(guest.getByRole('heading',{name:f.course.title,exact:true})).toBeVisible();
    await dialog.getByRole('button',{name:'Disable',exact:true}).click();
    await confirmation.getByRole('button',{name:'Disable',exact:true}).click();
    await expect(confirmation).toHaveCount(0);
    await expect(dialog.getByText('Disabled',{exact:true})).toBeVisible();
    await guest.reload();await expect(guest.getByRole('alert')).toBeVisible();
    await expect(guest.getByRole('heading',{name:f.course.title,exact:true})).toHaveCount(0);
  }finally{await context.close();}
});

test('narrow layouts contain material controls guest content and canvas pages',async({page,browser})=>{
  const f=await fixture(page,'Flint');await page.setViewportSize({width:390,height:844});
  await page.goto(url(`/authoring/${f.course.id}?settings=1`));
  await expect(page.getByRole('combobox',{name:'Access',exact:true})).toBeVisible();await noOverflow(page);
  const context=await browser.newContext({baseURL:new URL(page.url()).origin,viewport:{width:390,height:844}}),guest=await context.newPage();
  const material={...f.material!,available:true,state:'open',access:'view',view_url:url('/api/guest/materials/777/view/'),training:f.course.title} as Material;
  const payload:GuestTraining={kind:'training',title:f.course.title,description:'A readable introduction on a phone.',recipient:'phone@example.test',expires_at:new Date(Date.now()+86400000).toISOString(),server_time:new Date().toISOString(),lessons:{state:'open',blocks:f.course.blocks,interactive:false},materials:[material],quizzes:[]};
  async function trainingResponse(route:Route){await route.fulfill({json:payload});}
  async function viewerResponse(route:Route){expect(route.request().headers()['x-material-viewer']).toBe('1');await route.fulfill({contentType:'application/pdf',body:materialPdf()});}
  await guest.route('**/api/guest/training/',trainingResponse);await guest.route('**/api/guest/materials/777/view/',viewerResponse);
  try{
    await guest.goto(url('/join'));await expect(guest.getByRole('heading',{name:f.course.title,exact:true})).toBeVisible();await noOverflow(guest);
    await guest.getByRole('button',{name:f.materialTitle,exact:true}).click();
    const viewer=guest.getByRole('dialog',{name:f.materialTitle,exact:true});
    await expect(viewer.locator('canvas').first()).toBeVisible({timeout: 20000});await noOverflow(guest);
    await viewer.getByRole('button',{name:'Close',exact:true}).click();
    await expect(guest.getByRole('button',{name:f.materialTitle,exact:true})).toBeFocused();
  }finally{
    await guest.unroute('**/api/guest/training/',trainingResponse);await guest.unroute('**/api/guest/materials/777/view/',viewerResponse);await context.close();
  }
});

test('manager duplicates a course with a file and quiz, then edits the copied quiz dates',async({page})=>{
  const f=await fixture(page,'Copy workshop');
  await page.setViewportSize({width:1440,height:900});
  await page.goto(url(`/authoring/${f.course.id}`));
  await page.locator('.training-heading').getByText('More',{exact:true}).click();
  await page.getByRole('button',{name:'Duplicate',exact:true}).click();
  const confirmation=page.getByRole('dialog',{name:'Duplicate',exact:true});
  await expect(confirmation).toContainText('A draft copy will be created with the same content, materials and exams. Sessions, registrations and results are not copied.');
  await noOverflow(page);
  const copying=page.waitForResponse(r=>r.url().endsWith(`/api/courses/${f.course.id}/duplicate/`)&&r.request().method()==='POST');
  await confirmation.getByRole('button',{name:'Duplicate',exact:true}).click();
  const response=await copying;expect(response.status()).toBe(201);
  const copy=await response.json() as Course&{copied_exams:{id:number;title:string}[]};
  expect(copy.id).not.toBe(f.course.id);expect(copy.published).toBe(false);expect(copy.sessions).toEqual([]);
  await expect(page).toHaveURL(new RegExp(`/authoring/${copy.id}\\?settings=1$`));
  const editor=page.getByRole('dialog',{name:'Course settings',exact:true});
  await expect(editor.getByLabel('Course title',{exact:true})).toHaveValue('Copy of '+f.course.title);
  await expect(editor.locator('.material-row').filter({hasText:f.materialTitle})).toBeVisible();
  const quiz=editor.locator('.assessment-link').filter({hasText:'Copy of '+f.exam.title});
  await expect(quiz.getByText('Draft',{exact:true})).toBeVisible();
  await quiz.locator('summary').click();
  await quiz.getByRole('button',{name:'Edit quiz',exact:true}).click();
  const examEditor=page.getByRole('dialog',{name:'Edit exam',exact:true});
  await moreOptions(page);
  await examEditor.getByLabel('Opens at',{exact:true}).fill('2032-06-01T09:00');
  await examEditor.getByLabel('Closes at',{exact:true}).fill('2032-06-30T17:00');
  await examEditor.getByRole('button',{name:'Save exam',exact:true}).click();
  await expect(examEditor).toHaveCount(0);
  const saved=await (await page.request.get(url(`/api/exams/${copy.copied_exams[0].id}/`))).json();
  const expected=await page.evaluate(()=>['2032-06-01T09:00','2032-06-30T17:00'].map(value=>new Date(value).toISOString()));
  expect(new Date(saved.starts_at).toISOString()).toBe(expected[0]);expect(new Date(saved.ends_at).toISOString()).toBe(expected[1]);
  expect(saved.published).toBe(false);expect(saved.courses).toEqual([copy.id]);
  const original=await (await page.request.get(url(`/api/exams/${f.exam.id}/`))).json();
  expect(original.starts_at).toBeNull();expect(original.ends_at).toBeNull();expect(original.courses).toEqual([f.course.id]);
  await editor.getByRole('button',{name:'Close',exact:true}).click();
  await page.goto(url('/authoring'));
  const row=page.locator('.training-row').filter({has:page.getByRole('heading',{name:copy.title,exact:true})});
  await expect(row.getByText('Draft',{exact:true})).toBeVisible();
  await page.setViewportSize({width:390,height:844});
  await row.locator('summary').click();
  const menu=await row.locator('.course-more-panel').boundingBox();
  expect(menu).not.toBeNull();expect(menu!.x).toBeGreaterThanOrEqual(0);
  expect(menu!.x+menu!.width).toBeLessThanOrEqual(390);
  await noOverflow(page);
  await row.getByRole('button',{name:'Duplicate',exact:true}).click();
  await expect(confirmation).toBeVisible();await noOverflow(page);
  await confirmation.getByRole('button',{name:'Cancel',exact:true}).click();
  await expect(confirmation).toHaveCount(0);
});

async function chooseVideo(page:Page,f:Awaited<ReturnType<typeof fixture>>){
  await page.goto(url(`/authoring/${f.course.id}?settings=1`));
  const section=page.locator('.materials-section');
  await section.getByLabel('Title',{exact:true}).fill(f.materialTitle);
  await section.locator('input[type=file]').setInputFiles(videoPath);
  return section;
}

test('manager uploads an MP4 in parts with progress and saves both material settings across reload',async({page})=>{
  const f=await fixture(page,'Video Copper',false),section=await chooseVideo(page,f);
  await expect(section.getByRole('combobox',{name:'Access',exact:true})).toHaveValue('download');
  const pattern=`**/api/courses/${f.course.id}/materials/uploads/part/`;
  let parts=0,release!:()=>void,entered!:()=>void;
  const blocked=new Promise<void>(resolve=>{release=resolve;}),first=new Promise<void>(resolve=>{entered=resolve;});
  await page.route(pattern,async route=>{parts++;if(parts===1){entered();await blocked;}await route.continue();});
  try{
    await section.getByRole('button',{name:'Add material',exact:true}).click();await first;
    await expect(section.getByRole('status')).toHaveText(/^Uploading… \d+%$/);
    await expect(section.getByLabel('Title',{exact:true})).toBeDisabled();
    await expect(section.getByRole('button',{name:'Cancel',exact:true})).toBeEnabled();
  }finally{release();}
  const row=section.locator('.material-row').filter({hasText:f.materialTitle});
  await expect(row.getByRole('button',{name:f.materialTitle,exact:true})).toBeVisible();
  expect(parts).toBeGreaterThanOrEqual(3);
  await row.getByRole('combobox',{name:'Access',exact:true}).selectOption('view');
  await expect(row.getByRole('combobox',{name:'Available',exact:true})).toBeEnabled();
  await row.getByRole('combobox',{name:'Available',exact:true}).selectOption('outside');
  await expect(row.getByRole('combobox',{name:'Access',exact:true})).toBeEnabled();
  await page.reload();
  await expect(row.getByRole('combobox',{name:'Access',exact:true})).toHaveValue('view');
  await expect(row.getByRole('combobox',{name:'Available',exact:true})).toHaveValue('outside');
});

test('an approved learner plays and seeks a view-only MP4; direct navigation is refused and PDF code is not loaded',async({page,browser})=>{
  const f=await fixture(page,'Video Silver','video'),{context,learner}=await learnerFor(page,browser,f),requests:string[]=[];
  learner.on('request',request=>requests.push(request.url()));
  try{
    await learner.goto(url(`/courses?course=${f.course.id}`));
    const viewer=await openViewer(learner,f,true),video=viewer.locator('video');
    await expect(viewer.getByRole('link',{name:'Download',exact:true})).toHaveCount(0);
    await expect(video).toHaveAttribute('controlslist',/nodownload/);
    expect(await video.evaluate((node:HTMLVideoElement)=>node.disablePictureInPicture&&node.disableRemotePlayback)).toBe(true);
    await video.evaluate((node:HTMLVideoElement)=>node.play());
    await expect.poll(()=>video.evaluate((node:HTMLVideoElement)=>node.currentTime)).toBeGreaterThan(0.1);
    await video.evaluate((node:HTMLVideoElement)=>{node.pause();node.currentTime=4;});
    await expect.poll(()=>video.evaluate((node:HTMLVideoElement)=>!node.seeking&&node.currentTime>=3.9&&node.currentTime<=4.1)).toBe(true);
    const direct=await context.newPage();
    try{const response=await direct.goto(f.material!.stream_url!);expect(response?.status()).toBe(403);}finally{await direct.close();}
    expect(requests.filter(path=>/pdfjs|pdf\.worker|\/MaterialViewer\.tsx/.test(path))).toEqual([]);
  }finally{await context.close();}
});

for(const trigger of ['periodic','visibility'] as const){
  test(`an account video viewer releases the stream on ${trigger} check when a second tab starts the quiz, and reopens after the result`,async({page,browser})=>{
    const f=await fixture(page,`Video Birch ${trigger}`,'video'),{context,learner}=await learnerFor(page,browser,f);
    try{
      await learner.clock.install();await learner.goto(url(`/courses?course=${f.course.id}`));
      const viewer=await openViewer(learner,f,true),video=await viewer.locator('video').elementHandle();
      await learner.clock.pauseAt(await learner.evaluate(()=>Date.now()+1000));
      if(trigger==='periodic')await learner.evaluate(()=>{
        for(const name of ['focus','online'])window.addEventListener(name,event=>event.stopImmediatePropagation(),true);
        document.addEventListener('visibilitychange',event=>event.stopImmediatePropagation(),true);
      });
      const sitting=await context.newPage();await startInPlayer(sitting,f.exam.id);
      const refused=learner.waitForResponse(r=>r.url().endsWith(`/materials/${f.material!.id}/view-status/`));
      if(trigger==='periodic')await learner.clock.runFor(15_000);
      else await learner.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,value:'visible'});document.dispatchEvent(new Event('visibilitychange'));});
      expect((await refused).status()).toBe(403);
      await expect(viewer.locator('video')).toHaveCount(0);
      await expect(viewer.getByRole('alert')).toHaveText('This material is not available at this time.');
      expect(await video!.evaluate((node:HTMLVideoElement)=>node.paused&&!node.getAttribute('src')&&node.readyState===0)).toBe(true);
      await expect(learner.locator('.material-row').filter({hasText:f.materialTitle}).getByText('After the quiz',{exact:true})).toBeVisible();
      await learner.clock.resume();await submit(sitting);
      await viewer.getByRole('button',{name:'Close',exact:true}).click();await learner.reload();await openViewer(learner,f,true);
    }finally{await context.close();}
  });

  test(`a general link video viewer releases the stream on ${trigger} check when a second tab starts the quiz, and reopens after the result`,async({page,browser})=>{
    test.skip(!process.env.TEST_EMAIL_DIR,'Requires the test-only file email backend.');test.setTimeout(120000);
    const f=await fixture(page,`Video Willow ${trigger}`,'video');
    const link=await post<{url:string}>(page,'general-invitations/',{exam:f.exam.id,materials:'set'});
    const context=await browser.newContext({baseURL:new URL(page.url()).origin}),guest=await context.newPage();
    try{
      await guest.clock.install();await guest.goto(link.url);await verify(guest,`video-${trigger}-${f.stamp}@example.com`);
      const viewer=await openViewer(guest,f,true),video=await viewer.locator('video').elementHandle();
      await expect(viewer.getByRole('link',{name:'Download',exact:true})).toHaveCount(0);
      await guest.clock.pauseAt(await guest.evaluate(()=>Date.now()+1000));
      if(trigger==='periodic')await guest.evaluate(()=>{
        for(const name of ['focus','online'])window.addEventListener(name,event=>event.stopImmediatePropagation(),true);
        document.addEventListener('visibilitychange',event=>event.stopImmediatePropagation(),true);
      });
      const sitting=await context.newPage();await sitting.goto(url('/invite'));
      await sitting.getByRole('button',{name:'Start exam',exact:true}).click();
      await expect(sitting.getByRole('radio',{name:/Marked walkway$/})).toBeVisible();
      const refused=guest.waitForResponse(r=>r.url().endsWith(`/materials/${f.material!.id}/view-status/`));
      if(trigger==='periodic')await guest.clock.runFor(15_000);
      else await guest.evaluate(()=>{Object.defineProperty(document,'visibilityState',{configurable:true,value:'visible'});document.dispatchEvent(new Event('visibilitychange'));});
      expect((await refused).status()).toBe(403);
      await expect(viewer.locator('video')).toHaveCount(0);
      await expect(viewer.getByRole('alert')).toHaveText('This material is not available at this time.');
      expect(await video!.evaluate((node:HTMLVideoElement)=>node.paused&&!node.getAttribute('src')&&node.readyState===0)).toBe(true);
      await guest.clock.resume();await submit(sitting);
      await viewer.getByRole('button',{name:'Close',exact:true}).click();await guest.reload();await openViewer(guest,f,true);
    }finally{await context.close();}
  });
}

test('view and download MP4 opens in the player and its Download link delivers the file',async({page,browser})=>{
  const f=await fixture(page,'Video Gold','video');
  await write(page,`courses/${f.course.id}/materials/${f.material!.id}/`,{access:'download'});
  const {context,learner}=await learnerFor(page,browser,f);
  try{
    await learner.goto(url(`/courses?course=${f.course.id}`));const viewer=await openViewer(learner,f,true);
    const downloaded=learner.waitForEvent('download');await viewer.getByRole('link',{name:'Download',exact:true}).click();
    const file=await downloaded;expect(file.suggestedFilename()).toBe('synthetic-video.mp4');expect(await file.failure()).toBeNull();
    expect(await readFile((await file.path())!)).toEqual(await readFile(videoPath));
  }finally{await context.close();}
});

test('one interrupted video part is retried and the material is added',async({page})=>{
  const f=await fixture(page,'Video Retry',false),section=await chooseVideo(page,f);
  let parts=0;
  await page.route(`**/api/courses/${f.course.id}/materials/uploads/part/`,async route=>{if(++parts===1)await route.abort('failed');else await route.continue();});
  await section.getByRole('button',{name:'Add material',exact:true}).click();
  await expect(section.locator('.material-row').filter({hasText:f.materialTitle}).getByRole('button',{name:f.materialTitle,exact:true})).toBeVisible();
  expect(parts).toBeGreaterThanOrEqual(4);
  await expect(section.getByRole('alert')).toHaveCount(0);
});

test('a refused video start shows the server array message and restores the form without sending a part',async({page})=>{
  const f=await fixture(page,'Video Storage',false),section=await chooseVideo(page,f);
  let parts=0;
  page.on('request',request=>{if(request.url().endsWith(`/courses/${f.course.id}/materials/uploads/part/`))parts++;});
  await page.route(`**/api/courses/${f.course.id}/materials/uploads/`,route=>route.fulfill({status:400,contentType:'application/json',body:JSON.stringify(['There is not enough storage for this file.'])}));
  await section.getByRole('button',{name:'Add material',exact:true}).click();
  await expect(section.getByRole('alert')).toHaveText('There is not enough storage for this file.');
  await expect(section.getByRole('button',{name:'Add material',exact:true})).toBeEnabled();
  expect(parts).toBe(0);
});

test('cancel aborts a video part, cancels the upload, adds no row and restores the form',async({page})=>{
  const f=await fixture(page,'Video Cancel',false),section=await chooseVideo(page,f);
  let entered!:()=>void,release!:()=>void;
  const first=new Promise<void>(resolve=>{entered=resolve;}),blocked=new Promise<void>(resolve=>{release=resolve;});
  await page.route(`**/api/courses/${f.course.id}/materials/uploads/part/`,async route=>{entered();await blocked;await route.abort('failed').catch(()=>{});});
  try{
    await section.getByRole('button',{name:'Add material',exact:true}).click();await first;
    const cancelled=page.waitForResponse(r=>r.request().method()==='DELETE'&&r.url().endsWith(`/courses/${f.course.id}/materials/uploads/`));
    await section.getByRole('button',{name:'Cancel',exact:true}).click();expect((await cancelled).status()).toBe(204);
    await expect(section.getByRole('button',{name:'Add material',exact:true})).toBeEnabled();
    await expect(section.getByLabel('Title',{exact:true})).toHaveValue(f.materialTitle);
    expect(await section.locator('input[type=file]').evaluate((node:HTMLInputElement)=>node.files?.[0]?.name)).toBe('synthetic-video.mp4');
    await expect(section.locator('.material-row')).toHaveCount(0);
    const listed=await page.request.get(url(`/api/courses/${f.course.id}/materials/`));expect(await listed.json()).toEqual([]);
  }finally{release();}
});

test('the MP4 player has no horizontal overflow at 390 px',async({page,browser})=>{
  const f=await fixture(page,'Video Phone','video'),{context,learner}=await learnerFor(page,browser,f);
  try{
    await learner.setViewportSize({width:390,height:844});await learner.goto(url(`/courses?course=${f.course.id}`));
    const viewer=await openViewer(learner,f,true);await noOverflow(learner);
    const bounds=await viewer.locator('video').boundingBox();expect(bounds!.width).toBeLessThanOrEqual(390);expect(bounds!.height).toBeLessThanOrEqual(844);
  }finally{await context.close();}
});

for(const answer of ['refused','unanswered'] as const){
  test(`the initial video availability check is required: ${answer} never mounts a player`,async({page,browser})=>{
    const f=await fixture(page,`Video Check ${answer}`,'video'),{context,learner}=await learnerFor(page,browser,f);
    let checks=0,streams=0;
    learner.on('request',request=>{if(request.url().endsWith(`/materials/${f.material!.id}/stream/`))streams++;});
    await learner.route(`**/api/courses/${f.course.id}/materials/${f.material!.id}/view-status/`,async route=>{
      checks++;
      if(answer==='refused')await route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({detail:'This material is not available at this time.'})});
      else await route.abort('failed');
    });
    try{
      await learner.goto(url(`/courses?course=${f.course.id}`));
      await learner.locator('.material-row').filter({hasText:f.materialTitle}).getByRole('button',{name:f.materialTitle,exact:true}).click();
      const viewer=learner.getByRole('dialog',{name:f.materialTitle,exact:true});
      await expect(viewer.getByRole('alert')).toHaveText(answer==='refused'?'This material is not available at this time.':'The material could not be opened.');
      await expect(viewer.locator('video')).toHaveCount(0);expect(checks).toBeGreaterThanOrEqual(1);expect(streams).toBe(0);
    }finally{await context.close();}
  });
}

test('an undecodable video shows a readable error in the dialog',async({page,browser})=>{
  const f=await fixture(page,'Video Decode','video'),{context,learner}=await learnerFor(page,browser,f);
  await learner.route(`**/api/courses/${f.course.id}/materials/${f.material!.id}/stream/`,route=>route.fulfill({status:200,contentType:'video/mp4',body:'Synthetic invalid video'}));
  try{
    await learner.goto(url(`/courses?course=${f.course.id}`));
    await learner.locator('.material-row').filter({hasText:f.materialTitle}).getByRole('button',{name:f.materialTitle,exact:true}).click();
    await expect(learner.getByRole('dialog',{name:f.materialTitle,exact:true}).getByRole('alert')).toHaveText('The video could not be played.');
  }finally{await context.close();}
});

test('a video tolerates one lost recheck, resets on confirmation, and releases after two consecutive lost rechecks',async({page,browser})=>{
  const f=await fixture(page,'Video Aspen','video'),{context,learner}=await learnerFor(page,browser,f);
  // The development server mounts the player twice, so the opening may send more than one check: count from the open player.
  let checks=0,lose=false;
  await learner.route(`**/api/courses/${f.course.id}/materials/${f.material!.id}/view-status/`,async route=>{
    checks++;if(lose)await route.abort('failed');else await route.continue();
  });
  try{
    await learner.clock.install();await learner.goto(url(`/courses?course=${f.course.id}`));const viewer=await openViewer(learner,f,true);
    await learner.clock.pauseAt(await learner.evaluate(()=>Date.now()+1000));const opened=checks;
    const failed=()=>learner.waitForEvent('requestfailed',{predicate:r=>r.url().endsWith('/view-status/')});
    lose=true;const first=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('focus')));await first;await learner.clock.runFor(1);
    await expect(viewer.locator('video')).toHaveCount(1);
    lose=false;const confirmed=learner.waitForResponse(r=>r.url().endsWith('/view-status/'));
    await learner.evaluate(()=>window.dispatchEvent(new Event('online')));const response=await confirmed;expect(response.status()).toBe(204);await response.finished();await learner.clock.runFor(1);
    lose=true;const third=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('focus')));await third;await learner.clock.runFor(1);
    await expect(viewer.locator('video')).toHaveCount(1);
    const fourth=failed();await learner.evaluate(()=>window.dispatchEvent(new Event('online')));await fourth;
    await expect(viewer.locator('video')).toHaveCount(0);await expect(viewer.getByRole('alert')).toHaveText('The material could not be opened.');
    expect(checks-opened).toBe(4);await learner.clock.runFor(30_000);expect(checks-opened).toBe(4);await learner.clock.resume();
  }finally{await context.close();}
});
test('every material title that opens something reads as a link and a long title stays beside its icon',async({page})=>{
  const f=await fixture(page,'Quartz',false),base=url(`/api/courses/${f.course.id}/materials/`),headers=await csrfHeaders(page);
  const pdf=(title:string,access:string)=>page.request.post(base,{headers,multipart:{title,file:{name:'reference.pdf',mimeType:'application/pdf',buffer:Buffer.from(materialPdf())},access,timing:'always'}});
  expect((await pdf(`View-only reference ${f.stamp} with a long title that wraps beside its icon instead of running out of the row on any screen`,'view')).status()).toBe(201);
  expect((await pdf(`Downloadable reference ${f.stamp} with a long title that wraps beside its icon instead of dropping below it on a wide screen`,'download')).status()).toBe(201);
  expect((await page.request.post(base,{headers,multipart:{title:`Forms page ${f.stamp}`,url:'https://example.test/forms',timing:'always'}})).status()).toBe(201);
  for(const width of [1440,390]){
    await page.setViewportSize({width,height:900});
    await page.goto(url(`/courses?course=${f.course.id}`));
    const rows=page.locator('.material-row');
    await expect(rows).toHaveCount(3);
    const looks=await rows.evaluateAll(nodes=>nodes.map(node=>{
      const icon=node.querySelector('.material-title > svg')!.getBoundingClientRect(),title=node.querySelector('.material-title > svg + *') as HTMLElement;
      const style=getComputedStyle(title),box=title.getBoundingClientRect(),row=node.getBoundingClientRect();
      return {tag:title.tagName,look:`${style.color} ${style.fontWeight}`,beside:box.top<icon.bottom&&box.left>=icon.right,inside:box.right<=row.right+1};
    }));
    // The viewer opens from a button, a file or a page from a link: all three must look the same.
    expect(looks.map(look=>look.tag)).toEqual(['BUTTON','A','A']);
    expect(new Set(looks.map(look=>look.look)).size).toBe(1);
    expect(looks.every(look=>look.beside&&look.inside),JSON.stringify(looks)).toBe(true);
    await noOverflow(page);
  }
});
