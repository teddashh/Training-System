import assert from 'node:assert/strict';
import test from 'node:test';
import {readExamBundle} from './examBundle.ts';

const exam={title:'Supplier review',description:'Read carefully.',style:'standard',audience:'course',
  duration_minutes:10,max_attempts:2,pass_score:80,allow_skip:true,allow_response_review:true,
  shuffle_questions:true,shuffle_options:true};
const question={type:'single',position:0,description:'Select one',options:['A','B'],solution:[1],points:20,explanation:'Feedback'};
const source={format:'exam-bundle/1',exam,questions:[question]};
const input=(data:unknown)=>new Blob([JSON.stringify(data)]);

test('the import preview accepts a portable single-choice paper and preserves its review rules',async()=>{
  assert.deepEqual(await readExamBundle(input(source)),{...exam,questions:[question]});
});

test('tampered policy, invalid marking keys and unsupported bundle content never become an exam',async()=>{
  const bad=[
    null,{}, {...source,format:'other'},{...source,figures:{image:{}}},{...source,questions:[]},
    {...source,questions:Array(201).fill(question)},
    ...[{title:' '},{published:true},{courses:[4]},{audience:'all'},{duration_minutes:-4},{pass_score:101},
      {max_attempts:0},{shuffle_questions:'yes'}].map(fields=>({...source,exam:{...exam,...fields}})),
    ...[{id:3},{type:'code'},{options:['X','X']},{options:['A',null]},{description:''},{points:-1},
      {solution:[]},{solution:[2]},{solution:[-1]},{solution:[true]},{solution:[0,1]},{figure:'x'}]
      .map(fields=>({...source,questions:[{...question,...fields}]})),
  ];
  for(const data of bad) await assert.rejects(readExamBundle(input(data)));
  await assert.rejects(readExamBundle(new Blob(['{'])));
  await assert.rejects(readExamBundle(new Blob([new Uint8Array(1024*1024+1)])));
});
