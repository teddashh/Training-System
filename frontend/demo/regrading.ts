import type { Question } from '../src/types.ts';
import type { RegradeRule } from '../src/RegradeForm.tsx';
import type { DemoAttempt } from './data.ts';
import { questionPoints, scoreAttempt } from './grading.ts';

type Entry = {id:string; expected:string; grades:DemoAttempt['manual_grades']};
type Frozen = Question & {variant:string; count:number};
type Input = Record<string,unknown>;
const invalid = 'Choose one frozen question and a valid correction.';
const outcome = (a:DemoAttempt) => ({status:a.status, passed:a.passed, score:a.status === 'graded' ? a.score : null});
const evidence = (a:DemoAttempt) => JSON.stringify([a.user_id,a.status,a.answer_revision,a.grading_revision,
  a.questions,a.answers,a.manual_grades,a.score,a.passed,a.pass_score,a.submitted_at]);

function canonical(q:Question) {
  const options = [...q.options].sort();
  const solution = options.length ? q.solution?.map(i => options.indexOf(q.options[Number(i)])) : q.solution;
  if (q.type === 'multiple') solution?.sort();
  return {...q,options,solution};
}

export function selectPapers(submitted:DemoAttempt[], values:Input) {
  const {scope,attempt_id} = values;
  const target = submitted.find(a => a.id === attempt_id);
  if (scope === 'exam' && attempt_id === undefined) return submitted;
  if (target && scope === 'attempt') return [target];
  if (target && scope === 'learner') return submitted.filter(a => a.user_id === target.user_id);
  return null;
}

export function variants(rows:DemoAttempt[]) {
  const byQuestion = new Map<Question,Frozen>();
  const versions = new Map<string,Frozen>();
  for (const row of rows) for (const q of row.questions) {
    if (q.type === 'essay') continue;
    const sorted = canonical(q);
    const signature = JSON.stringify(sorted);
    let version = versions.get(signature);
    if (!version) {
      version = {...sorted, variant:String(q.id) + '-' + row.id, count:0};
      versions.set(signature,version);
    }
    version.count++;
    byQuestion.set(q,version);
  }
  return {questions:[...versions.values()],byQuestion};
}

function corrected(q:Question, change:RegradeRule['correction']): Question | undefined {
  const answers = change?.solution;
  if (!Array.isArray(answers) || !answers.length || answers.length > 20) return;
  const options = [...q.options].sort();
  const allowed = ['solution'];
  if (q.type === 'numeric') allowed.push('answer_tolerances');
  if (q.type === 'short') allowed.push('answer_matching');
  if (!change || Object.keys(change).some(k => !allowed.includes(k))) return;
  if (options.length) {
    if (new Set(options).size !== options.length || new Set(answers).size !== answers.length ||
      (q.type === 'single' && answers.length !== 1) || (q.type === 'ordering' && answers.length !== options.length) ||
      !answers.every(i => typeof i === 'number' && Number.isInteger(i) && i >= 0 && i < options.length)) return;
    return {...q,solution:answers.map(i => q.options.indexOf(options[Number(i)]))};
  }
  if (q.type === 'short') {
    const modes = change.answer_matching ?? answers.map(()=>'normalized' as const);
    if (!Array.isArray(modes) || modes.length !== answers.length || modes.some(m => !['normalized','lower','exact'].includes(m)) ||
      answers.some(a => typeof a !== 'string' || !a.trim() || a.length > 20000)) return;
    return {...q,solution:answers,answer_matching:modes};
  }
  const numeric = (v:unknown) => (typeof v === 'number' || typeof v === 'string') && Number.isFinite(Number(v))
    && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(String(v).trim());
  if (!answers.every(numeric) || (q.type === 'integer' && !answers.every(a => /^[+-]?\d+$/.test(String(a).trim())))) return;
  const margins = change.answer_tolerances;
  if (q.type === 'numeric' && (!Array.isArray(margins) || margins.length !== answers.length ||
    !margins.every(m => numeric(m) && Number(m) >= 0))) return;
  return {...q,solution:answers,answer_tolerances:margins};
}

export function prepareRegrade(rows:DemoAttempt[], body:Input) {
  const {scope,attempt_id,variant,action,correction,reason} = body as RegradeRule & {reason:string};
  if (typeof reason !== 'string' || !reason.trim() || reason.trim().length > 500 ||
      !['rescore','full_credit','replace'].includes(action) || action !== 'rescore' && !variant ||
      (action === 'replace') !== (correction !== undefined)) return invalid;
  const {byQuestion,questions} = variants(rows);
  const question = questions.find(q => q.variant === variant);
  const plan:Entry[] = [], changes = [], outcomes = [];
  let skipped = 0;
  for (const row of rows) {
    const next = structuredClone(row);
    const info = {attempt_id:row.id,person:row.person,number:row.number};
    let eligible = !variant;
    for (const q of row.questions) {
      if (q.type === 'essay' || (variant && byQuestion.get(q)?.variant !== variant)) continue;
      const id = String(q.id), previous = row.manual_grades[id];
      if (previous?.points != null && previous.source !== 'regrade') {skipped++;continue;}
      eligible = true;
      if (action === 'rescore' && previous?.source !== 'regrade') continue;
      const updated = action === 'replace' ? corrected(q,correction) : q;
      if (!updated) return invalid;
      const answer = row.answers[id];
      const points = action === 'full_credit' ? q.points : action === 'rescore' ? null : questionPoints(updated,answer);
      const feedback = previous?.feedback || '';
      next.manual_grades[id] = {source:'regrade',points,feedback};
      changes.push({...info, question_id:q.id,question:q.description,maximum_points:q.points,
        before_points:previous?.points ?? questionPoints(q,answer),after_points:points ?? questionPoints(q,answer),
        before_feedback:feedback,after_feedback:feedback});
    }
    if (!eligible) continue;
    scoreAttempt(next);
    plan.push({id:row.id,expected:evidence(row),grades:next.manual_grades});
    outcomes.push({...info,before:outcome(row),after:outcome(next)});
  }
  if (!plan.length) return 'No eligible submitted papers match this selection.';
  return {plan,reason:reason.trim(),regrade:{scope,attempt_id,variant,action,correction,question},changes,
    outcomes,attempt_count:plan.length,row_count:changes.length,skipped};
}

export type DemoRegrade = Exclude<ReturnType<typeof prepareRegrade>,string> & {
  id:string;exam:number;actor:string;actor_id:number;status:'preview'|'stale'|'applied';
  created_at:string;expires_at:string;applied_at:string | null;
};

export function applyRegrade(record:DemoRegrade, rows:DemoAttempt[], time:string) {
  const papers = new Map(rows.map(a => [a.id,a]));
  if (record.plan.some(item => !papers.has(item.id) || evidence(papers.get(item.id)!) !== item.expected)) {
    record.status = 'stale';
    return;
  }
  for (const item of record.plan) {
    const row = papers.get(item.id)!;
    row.manual_grades = structuredClone(item.grades);
    row.grading_revision++;
    scoreAttempt(row);
  }
  record.status = 'applied';
  record.applied_at = time;
}
