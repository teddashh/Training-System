import assert from 'node:assert/strict';
import test from 'node:test';
import us from '../../shared/curriculum/US.json' with {type:'json'};
import tw from '../../shared/curriculum/TW.json' with {type:'json'};
import finals from './showcase/finals.json' with {type:'json'};
import messages from './messages.json' with {type:'json'};
import { allLocales } from '../src/localeResolution.ts';

type Item = {choices:string[];answer:number};

// An 80% pass must require reading. Count ties as a win only if the rule
// actually selects a single option. Shuffle is no defense against length cues.
function audit(items: Item[], translate = (text:string) => text) {
  const counts = new Map<string, number>();
  for (const {answer,choices} of items) {
    const options = choices.map(translate);
    assert.ok(options.every(option => option?.trim()));
    assert.equal(new Set(options).size, options.length);
    const lengths = options.map(option => Array.from(option.trim()).length);
    const add = (cue:string) => counts.set(cue, (counts.get(cue) ?? 0) + 1);
    add('position ' + answer);
    const correct = lengths[answer];
    if (lengths.filter(len => len === correct).length === 1) {
      add('length rank ' + lengths.filter(len => len < correct).length);
    }
  }
  return Object.fromEntries([...counts].filter(([, hits]) => hits >= 4));
}

for (const course of [...us,...tw]) {
  test('no passing answer cue in ' + course.id, () => assert.deepEqual(audit(course.questions), {}));
}
for (const paper of Object.values(finals)) for (const lang of allLocales) {
  test('no passing answer cue in ' + paper.title + ' ' + lang, () => {
    assert.deepEqual(audit(paper.questions, text => messages[text as keyof typeof messages][lang]), {});
  });
}
