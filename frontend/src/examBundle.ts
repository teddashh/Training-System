// The course editor accepts the single-choice profile of exam-bundle/1.
// Reject richer papers intact so no media, question types or grading rules disappear.
function requireValid(ok: unknown): asserts ok {
  if (!ok) throw new Error('Invalid exam bundle');
}

function record(value: unknown, keys: string[]): asserts value is Record<string, unknown> {
  requireValid(value && typeof value === 'object' && !Array.isArray(value));
  requireValid(Object.keys(value).every(key => keys.includes(key)));
}

function text(value: unknown): value is string {
  return typeof value === 'string' && !!value.trim() && !value.includes('\0');
}

function integer(value: unknown, min: number, max = 2147483647): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max;
}

export async function readExamBundle(file: Blob) {
  requireValid(file.size <= 1024 * 1024);
  const data: unknown = JSON.parse(await file.text());
  record(data, ['format','exam','questions']);
  const {format,exam,questions} = data;
  requireValid(format === 'exam-bundle/1' && Array.isArray(questions) && questions.length >= 1 && questions.length <= 200);
  const flags = ['allow_skip','allow_response_review','shuffle_options','shuffle_questions'];
  record(exam, ['title','description','style','audience','duration_minutes','max_attempts','pass_score',...flags]);
  requireValid(text(exam.title) && exam.title.length <= 200 && typeof exam.description === 'string');
  requireValid(exam.style === 'standard' && exam.audience === 'course' && flags.every(k => typeof exam[k] === 'boolean'));
  requireValid(integer(exam.duration_minutes,0) && integer(exam.max_attempts,1) && integer(exam.pass_score,0,100));
  const items = questions.map((q: unknown, position) => {
    record(q, ['position','type','description','options','solution','points','explanation']);
    const {type,description,options,solution,points,explanation} = q;
    requireValid(type === 'single' && text(description) && typeof explanation === 'string');
    requireValid(Array.isArray(options) && options.length >= 2 && options.length <= 20 && options.every(text));
    requireValid(new Set(options.map(o => o.trim())).size === options.length);
    requireValid(Array.isArray(solution) && solution.length === 1 && integer(solution[0],0,options.length-1));
    requireValid(typeof points === 'number' && points > 0 && points <= 2147483647 && Number(points.toFixed(2)) === points);
    return {type,position,description,options,solution,points,explanation};
  });
  return {...exam,title:exam.title,questions:items};
}
