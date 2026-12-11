import test from 'node:test';
import assert from 'node:assert/strict';
import {materialRow,organizerSelects,timingOptions,quizLinkOptions,trainingLinkOptions,showTiming,lessonsMessage} from './materialSettings.ts';
import type {Material} from './types.ts';
const base:Material={id:1,title:'PDF',position:0,filename:'guide.pdf',size:1,url:'',download_url:'/download',view_url:'/view'};
test('material rows cover every state, access and kind without exposing locked URLs',()=>{
  for(const state of ['open','later','during','closed'] as const)for(const access of ['download','view'] as const)for(const kind of ['file','link'] as const){
    const result=materialRow({...base,state,access,kind,url:kind==='link'?'/link':''});
    const expected=state==='closed'?'hidden':state!=='open'?'locked':kind==='link'?'link':access==='view'?'view':'link';
    assert.equal(result.action,expected,`${state}/${access}/${kind}`);
    if(state!=='open')assert.equal(result.href,undefined);
    if(state==='later'||state==='during')assert.equal(result.reason,'After the quiz');
  }
  assert.deepEqual(materialRow(base),{action:'link',href:'/download'});
  assert.equal(materialRow({...base,access:'view',view_url:''}).action,'text');
  assert.equal(materialRow({...base,available:false}).action,'locked');
});
test('organizer selects are limited to PDFs and meaningful quiz timing',()=>{
  for(const hasQuiz of [false,true])for(const timing of timingOptions.map(([value])=>value))for(const filename of ['guide.PDF','table.xlsx'])for(const kind of ['file','link'] as const){
    assert.deepEqual(organizerSelects({...base,kind,filename,timing},hasQuiz),{access:kind==='file'&&filename==='guide.PDF',timing:hasQuiz||timing!=='always'});
  }
  assert.equal(showTiming(false),false);assert.equal(showTiming(false,'after'),true);
});
test('settings keep every material title while locked rows have no open or download action',()=>{
  for(const state of ['open','later','during','closed'] as const)for(const access of ['download','view'] as const)for(const kind of ['file','link'] as const){
    const item={...base,state,access,kind,url:kind==='link'?'/link':''};
    const result=materialRow(item,true);
    if(state==='open')assert.deepEqual(result,materialRow(item));
    else{
      assert.deepEqual(result,{action:'locked',reason:state==='closed'?'Before the quiz':'After the quiz'});
      assert.equal(result.href,undefined);
    }
  }
  assert.equal(materialRow({...base,available:false},true).action,'locked');
});
test('link choices have one default and only quiz links allow hiding materials',()=>{
  assert.deepEqual(timingOptions.map(([v])=>v),['always','before','after','outside']);
  assert.deepEqual(trainingLinkOptions.map(([v])=>v),['set','always','before','after','outside']);
  assert.deepEqual(quizLinkOptions.map(([v])=>v),['set','always','before','after','outside','none']);
  assert.equal(lessonsMessage(),'');assert.equal(lessonsMessage('open'),'');
  for(const state of ['later','during','closed'])assert.ok(lessonsMessage(state));
});
test('video rows use field presence for both access values and every reader and editor state',()=>{
  for(const filename of ['synthetic.mp4','opaque-name'])for(const access of ['view','download'] as const){
    for(const state of ['open','later','during','closed'] as const){
      const video={...base,filename,access,state,timing:'outside' as const,stream_url:state==='open'?'/stream':'',download_url:access==='download'?'/download':''};
      assert.deepEqual(organizerSelects(video,false),{access:true,timing:true});
      assert.equal(materialRow(video).action,state==='open'?'view':state==='closed'?'hidden':'locked');
      assert.equal(materialRow(video,true).action,state==='open'?'view':'locked');
      assert.equal(materialRow(video).href,undefined);
    }
  }
  assert.equal(materialRow({...base,filename:'synthetic.mp4',access:'download'}).action,'link');
  assert.equal(materialRow({...base,stream_url:''}).action,'text');
  assert.equal(materialRow({...base,stream_url:'/stream',available:false}).action,'locked');
});
