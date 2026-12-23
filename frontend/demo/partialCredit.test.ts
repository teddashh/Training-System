import { test } from 'node:test';
import assert from 'node:assert/strict';
import { questionPoints, scoreAttempt } from './grading.ts';
import { createData } from './data.ts';

test('partial credit uses distinct choices, penalizes distractors and leaves old attempts exact', () => {
  const q = {id:1, description:'Controls',type:'multiple' as const, points:2.5, solution:[0,1,2],
    options:['Notify','Record','Check','Delete'], partial_grading:true};
  assert.equal(questionPoints(q,[0,0]),0.83);
  assert.equal(questionPoints(q,[0,1]),1.67);
  assert.equal(questionPoints(q,[0,1,3]),0.83);
  assert.equal(questionPoints(q,[0,3]),0);
  assert.equal(questionPoints(q,[3]),0);
  assert.equal(questionPoints({...q,partial_grading:false},[0,1]),0);
  const attempt = {...createData(Date.now()).attempts[0], questions:[q], answers:{1:[1,2]}, manual_grades:{}};
  scoreAttempt(attempt);
  assert.equal(attempt.score,66.8);
});
