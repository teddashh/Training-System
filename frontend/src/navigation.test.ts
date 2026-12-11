import {test} from 'node:test';
import assert from 'node:assert/strict';
import {navigationAreas, activeArea, canOpenRoute} from './navigation.ts';
import type {Access} from './types';
const learner: Access = {courses:'none',exams:'none',results:'none',assign:false,invitations:false,system_admin:false,people:false,scorm_upload:false,scorm_source:false};
const scheduler: Access = {...learner,courses:'own',exams:'own'};
const admin: Access = {...learner,courses:'all',exams:'all',results:'all',assign:true,invitations:true,system_admin:true,people:true};
test('learner, scheduler and administrator area contracts',()=>{
 assert.deepEqual(navigationAreas(learner).map(a=>a.label),['My Training']);
 assert.deepEqual(navigationAreas(scheduler).map(a=>a.label),['My Training','Training','Exams','Reports']);
 assert.equal(navigationAreas(admin).length,6);
 assert.deepEqual(navigationAreas(learner)[0].tabs.map(t=>t.label),['Training','Exams','Results']);
 assert.deepEqual(navigationAreas(learner)[0].tabs.map(t=>t.path),['/my-training','/my-exams','/results']);
 assert.deepEqual(navigationAreas(admin)[0].tabs.map(t=>t.path),['/my-training','/my-exams']);
 assert.deepEqual(navigationAreas({...learner,results:'own'})[0].tabs.map(t=>t.label),['Training','Exams']);
 assert.equal(navigationAreas(scheduler)[1].tabs.length,1);
 assert.deepEqual(navigationAreas({...learner,courses:'own',assign:true}).map(a=>a.id),['learning','training','reports']);
 assert.deepEqual(navigationAreas({...learner,exams:'all',results:'all',assign:true,invitations:true}).find(a=>a.id==='training')?.tabs.map(t=>t.path),['/assignments']);
 assert.equal(navigationAreas({...admin,system_admin:false}).length,4);
});
test('course routes remain open and highlight Training for every role',()=>{
 for(const access of [learner,scheduler,admin]){
  for(const search of ['', '?course=1&action=learn', '?course=1&action=register', '?course=1&action=preview']){
   const url = '/courses' + search;
   assert.equal(canOpenRoute(access,url),true);
   for(const current of [activeArea(access,'/courses',search),activeArea(access,url)]){
    assert.equal(current?.id,'learning');
    assert.equal(current?.label,'My Training');
    assert.equal(current?.activePath,'/my-training');
   }
  }
 }
});
test('areas choose the first permitted tab, including assignment-only access',()=>{
 const areas=navigationAreas({...learner,assign:true,invitations:true});
 assert.equal(areas.find(a=>a.id==='training')?.tabs[0].path,'/assignments');
 assert.equal(areas.find(a=>a.id==='exams')?.tabs[0].path,'/invitations');
});
test('deep links preserve access and identify their area',()=>{
 assert.equal(activeArea(learner,'/exams','?exam=1&action=start')?.id,'learning');
 assert.equal(activeArea(admin,'/exams','?exam=1&action=start')?.id,'learning');
 assert.equal(activeArea(admin,'/exams','?exam=1&action=edit')?.id,'exams');
 assert.equal(activeArea(learner,'/attempt/synthetic')?.id,'learning');
 assert.equal(activeArea(admin,'/preview/synthetic')?.id,'exams');
 assert.equal(activeArea(learner,'/assignments')?.id,'learning');
 assert.equal(activeArea(admin,'/assignments')?.id,'training');
 assert.equal(activeArea(learner,'/results')?.id,'learning');
 assert.equal(activeArea(admin,'/results')?.id,'reports');
 for(const path of ['/assignments','/results','/exams'])assert.equal(canOpenRoute(learner,path),true);
 assert.equal(canOpenRoute(scheduler,'/reports'),true);
 assert.equal(activeArea(scheduler,'/reports')?.id,'reports');
 assert.equal(activeArea(scheduler,'/results','?from=reports')?.id,'reports');
 assert.equal(activeArea(admin,'/results','?from=reports')?.id,'reports');
 assert.deepEqual(navigationAreas(scheduler).find(a=>a.id==='reports')?.tabs.map(t=>t.path),['/reports']);
 assert.equal(activeArea(scheduler,'/results','?from=reports')?.activePath,'/reports');
 assert.ok(navigationAreas(admin).every(a=>String(a.id)!=='home'));
 for (const access of [{...learner,assign:true}, {...learner,people:true}, {...learner,invitations:true}]) assert.equal(navigationAreas(access).find(a=>a.id==='reports')?.tabs[0].path,'/reports');
 assert.equal(navigationAreas(admin).find(a=>a.id==='reports')?.tabs[0].path,'/reports');
 for(const path of ['/reports','/authoring','/insights','/question-bank','/manage','/people','/settings','/email'])assert.equal(canOpenRoute(learner,path),false);
});
