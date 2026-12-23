import type { Locale } from '../../src/localeResolution.ts';
import type { Case, Step } from './cases.ts';

export type Scorm = {
  Initialize(value: string): string;
  GetValue(key: string): string;
  SetValue(key: string, value: string): string;
  Commit(value: string): string;
  Terminate(value: string): string;
};
type Answer = { picks: number[]; seconds: number };
type Bookmark = { slug: string; answers: Answer[]; review: boolean; draft?: number[] };

export function correct(step: Step, picks: number[]) {
  return step.key.length === picks.length && step.key.every((n, i) =>
    step.mode === 'inspect' ? picks.includes(n) : picks[i] === n);
}

export function itinerary(course: Case, answers: Answer[]) {
  const steps = course.steps;
  if (!answers[1] || correct(steps[1], answers[1].picks)) return steps;
  return [...steps.slice(0, 2), course.recovery, ...steps.slice(2)];
}

function score(course: Case, steps: Step[], answers: Answer[]) {
  return answers.filter((a, i) => steps[i].mode !== 'recover' && correct(steps[i], a.picks)).length / course.steps.length;
}

function validPicks(step: Step, picks: number[]) {
  return Array.isArray(picks) && picks.length <= step.key.length && new Set(picks).size === picks.length &&
    picks.every(n => Number.isInteger(n) && n >= 0 && n < step.options.length);
}

export function resume(course: Case, raw: string): Bookmark {
  const fresh = {slug: course.slug, answers: [], review: false};
  if (!raw) return fresh;
  try {
    const saved: Bookmark = JSON.parse(raw);
    if (saved.slug !== course.slug || !Array.isArray(saved.answers) || saved.answers.length > course.steps.length + 1 ||
        typeof saved.review !== 'boolean' || (saved.review && !saved.answers.length)) return fresh;
    const steps = itinerary(course, saved.answers);
    if (saved.answers.length > steps.length) return fresh;
    for (const [i, answer] of saved.answers.entries()) {
      const step = steps[i];
      if (!validPicks(step, answer.picks) || answer.picks.length !== step.key.length ||
          !Number.isFinite(answer.seconds) || answer.seconds < 0 || answer.seconds > 86400) return fresh;
    }
    const next = steps[saved.answers.length];
    if (saved.review || !next || !saved.draft || !validPicks(next, saved.draft)) delete saved.draft;
    return saved;
  } catch { return fresh; }
}

const letter = (i: number) => String.fromCharCode(65 + i);
const response = (picks: number[]) => picks.map(letter).join('[,]');

export function save(api: Scorm, course: Case, lang: Locale, state: Bookmark, elapsed: number) {
  const write = (name: string, value: string | number) => {
    if (api.SetValue('cmi.' + name, String(value)) !== 'true') throw new Error(name);
  };
  const steps = itinerary(course, state.answers);
  state.answers.forEach(({picks, seconds}, i) => {
    const step = steps[i];
    const matched = correct(step, picks);
    const path = 'interactions.' + i + '.';
    write(path + 'id', course.slug + '-' + step.mode);
    write(path + 'type', step.mode === 'order' ? 'sequencing' : 'choice');
    const labels = step.options.map((o, n) => letter(n) + ' · ' + o[lang]);
    write(path + 'weighting', step.mode === 'recover' ? 0 : 1);
    write(path + 'description', [step.prompt[lang], ...labels].join('  /  '));
    write(path + 'correct_responses.0.pattern', response(step.key));
    write(path + 'learner_response', response(picks));
    write(path + 'result', matched ? 'correct' : 'incorrect');
    write(path + 'latency', 'PT' + seconds.toFixed(2) + 'S');
  });
  const count = state.answers.length;
  const done = count === steps.length;
  const result = score(course, steps, state.answers);
  write('location', steps[count - Number(state.review)]?.mode || 'summary');
  write('suspend_data', done ? '' : JSON.stringify(state));
  write('progress_measure', count / steps.length);
  write('completion_status', done ? 'completed' : 'incomplete');
  write('exit', done ? 'normal' : 'suspend');
  write('session_time', 'PT' + elapsed.toFixed(2) + 'S');
  if (done) {
    write('score.min', 0);
    write('score.max', 100);
    write('score.raw', Math.round(result * 100));
    write('score.scaled', result);
    write('success_status', result >= 0.75 ? 'passed' : 'failed');
  }
  if (api.Commit('') !== 'true') throw new Error('Commit');
}

export function play(api: Scorm, course: Case, lang: Locale, image: string) {
  const label = (en: string, zh: string, es: string) => lang === 'zh-TW' ? zh : lang === 'es' ? es : en;
  const root = document.getElementById('lesson')!;
  document.documentElement.lang = lang;
  document.title = course.title[lang];
  const started = performance.now();
  let reading = started;
  const el = <T extends keyof HTMLElementTagNameMap>(tag: T, cls = '', text = '') => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  const button = (text: string, run: () => void, style = '') => {
    const node = el('button', style, text);
    node.onclick = run;
    return node;
  };
  const fail = () => {
    const warning = el('p', 'warning', label('Could not save. Reopen this lesson in the LMS.', '進度無法儲存，請從學習平台重新開啟課程。', 'No se pudo guardar. Vuelve a abrir la lección desde la plataforma.'));
    warning.role = 'alert';
    root.replaceChildren(warning);
  };
  if (!api || api.Initialize('') !== 'true') return fail();
  const state = resume(course, api.GetValue('cmi.suspend_data'));
  const feedback = Number(api.GetValue('cmi.comments_from_lms._count')) > 0 ?
    api.GetValue('cmi.comments_from_lms.0.comment') : '';
  const {answers} = state;
  const time = (since: number) => Math.min(86400, (performance.now() - since) / 1000);
  const persist = () => save(api, course, lang, state, time(started));
  const outcome = (ok: boolean) => ok ? label('Correct', '答對了', 'Correcto') : label('Review this decision', '重新檢視這個決定', 'Revisa esta decisión');
  const explain = (step: Step, picks: number[]) => {
    const ok = correct(step, picks);
    const note = el('section', ok ? 'right' : 'wrong');
    note.append(el('strong', '', outcome(ok)));
    if (!ok) note.append(el('p', '', step.coach[lang]));
    if (ok) note.append(el('p', '', step.effect[lang]));
    if (!ok) note.append(el('p', 'solution', label('Best response', '建議做法', 'Mejor respuesta') + ' · ' +
      step.key.map(n => step.options[n][lang]).join(step.mode === 'order' ? ' → ' : ' + ')));
    return note;
  };
  function workbench(step: Step) {
    const lab = course.lab;
    const panel = el('section', 'workbench');
    if (lab.kind === 'lot') {
      const release = step.mode === 'apply';
      if (!release && step.mode !== 'inspect') return panel;
      const title = el('label', '', release ? label('Try a partial release', '試算部分放行', 'Simula una autorización parcial') :
        label('Count the accepted units', '試算已驗收數量', 'Cuenta las piezas aceptadas'));
      const slider = el('input');
      slider.type = 'range';
      slider.min = '0';
      slider.max = release ? '12' : '120';
      slider.value = release ? '0' : '120';
      const tally = el('output');
      const bar = el('div', 'lot-bar');
      const cleared = el('div');
      bar.append(cleared);
      const result = el('div', 'lot-totals');
      result.setAttribute('aria-live','polite');
      const updateLot = () => {
        const accepted = (release ? 108 : 0) + Number(slider.value);
        tally.value = slider.value;
        cleared.style.width = (accepted / 120 * 100) + '%';
        result.replaceChildren(el('span', '', label('Cleared', '合格', 'Aptas') + ' · ' + accepted),
          el('span', '', label('On hold', '待判', 'Retenidas') + ' · ' + (120 - accepted)));
      };
      slider.oninput = updateLot;
      title.append(tally,slider);
      panel.append(title,bar,result,el('p','',release ?
        label('Move only the units covered by the new release.', '只移動這次取得放行的件數。', 'Mueve solo las piezas recién autorizadas.') :
        label('Try the cart count. How many pieces still need a location?', '拉到推車上的件數，還有幾件要找？', 'Prueba con el total del carro. ¿Cuántas quedan por localizar?')));
      updateLot();
    } else if (step.mode === 'inspect' || step.mode === 'decide') {
      const tools = el('div','sources');
      tools.role = 'group';
      tools.setAttribute('aria-label', lab.title[lang]);
      const fields = el('dl');
      fields.setAttribute('aria-live','polite');
      const controls = lab.records.map((row,index) => button(row.label[lang], () => select(index)));
      const select = (index: number) => {
        controls.forEach((control,i) => control.setAttribute('aria-pressed', String(i === index)));
        const values = lab.records[index].values;
        fields.replaceChildren(...lab.fields.flatMap((field,i) => [
          el('dt','',field[lang]), el('dd','',values[i][lang]),
        ]));
      }
      tools.append(...controls);
      panel.append(el('strong','',lab.title[lang]),tools,fields,el('p','',lab.tip[lang]));
      select(0);
    }
    return panel;
  }
  function draw() {
    const steps = itinerary(course, answers);
    const i = answers.length - Number(state.review);
    const step = steps[i];
    const track = el('div', 'track');
    steps.forEach((s, n) => track.append(el('span', answers[n] ? correct(s, answers[n].picks) ? 'good' : 'miss' : n === i ? 'now' : '')));
    const header = el('header');
    header.append(el('strong', '', course.title[lang]), track, el('span', '', label('Pass', '及格', 'Mínimo') + ' 75%'));
    root.replaceChildren(header);
    if (feedback) {
      const guidance = el('details', 'guidance');
      guidance.open = !answers.length;
      guidance.append(el('summary', '', label('Instructor feedback', '講師回饋', 'Comentarios del instructor')), el('p','',feedback));
      root.append(guidance);
    }
    if (!step) {
      const percent = Math.round(score(course, steps, answers) * 100);
      const report = el('section', 'summary');
      const heading = el('h1', '', percent + '% · ' + (percent >= 75 ? label('Passed', '通過', 'Aprobado') : label('Try again', '未通過，請再試一次', 'Vuelve a intentarlo')));
      report.append(heading, el('p', '', label('Review each decision below. Close the lesson for your activity report or open it again for a new attempt.',
        '下方可回顧每個決定。關閉課程後可查看作答紀錄，重新開課即可再挑戰。',
        'Revisa tus decisiones. Cierra la lección para consultar el informe o ábrela de nuevo para repetir.')));
      answers.forEach(({picks}, n) => {
        const item = steps[n];
        const row = el('details');
        row.open = !correct(item, picks);
        row.append(el('summary', '', (n + 1) + ' · ' + item.prompt[lang]), el('p', '', label('You chose', '你的選擇', 'Tu respuesta') + ' · ' +
          picks.map(k => item.options[k][lang]).join(item.mode === 'order' ? ' → ' : ' + ')), explain(item, picks));
        report.append(row);
      });
      root.append(report);
      heading.tabIndex = -1;
      heading.focus();
      return;
    }
    const scene = el('section', 'scene ' + course.slug);
    const dossier = el('aside');
    const art = el('img');
    art.src = image;
    art.alt = '';
    const evidence = el('div', 'record');
    const [ref, ...lines] = step.record[lang].split('\n');
    evidence.append(el('strong', '', ref), ...lines.map(line => el('p', '', line)));
    dossier.append(art, evidence, workbench(step));
    const board = el('section', 'board');
    const mode = {
      inspect: label('Find two clues', '找出兩項線索', 'Busca dos pistas'),
      recover: label('Recovery · ungraded', '補救演練・不計分', 'Recuperación · sin nota'),
      decide: label('Make the call', '做出決定', 'Toma una decisión'),
      order: label('Select in order', '依順序點選', 'Elige en orden'),
      apply: label('New information', '新情況', 'Datos nuevos'),
    }[step.mode];
    const heading = el('h1', '', step.prompt[lang]);
    board.append(el('small', '', (i + 1) + ' / ' + steps.length + '   ·   ' + mode), heading);
    scene.append(dossier, board);
    root.append(scene);
    const picks = answers[i]?.picks.slice() || state.draft?.slice() || [];
    const submit = button(label('Check decision', '確認作答', 'Comprobar'), () => {
      if (picks.length !== step.key.length || state.review) return;
      delete state.draft;
      answers.push({picks, seconds: time(reading)});
      state.review = true;
      update();
    }, 'primary');
    const options = step.options.map((opt, n) => {
      const choice = button('', () => {
        if (state.review) return;
        if (picks.includes(n)) picks.splice(picks.indexOf(n), 1);
        else if (step.key.length === 1) picks.splice(0, 1, n);
        else if (picks.length < step.key.length) picks.push(n);
        else return;
        state.draft = picks;
        // Keep selections resumable without publishing a response until the learner submits.
        if (api.SetValue('cmi.suspend_data', JSON.stringify(state)) !== 'true' || api.Commit('') !== 'true') return fail();
        refresh();
      }, 'choice');
      choice.append(el('b'), el('span', '', opt[lang]));
      return choice;
    });
    function refresh() {
      options.forEach((choice, n) => {
        const selected = picks.includes(n);
        choice.setAttribute('aria-pressed', String(selected));
        choice.disabled = state.review || (!selected && picks.length === step.key.length && step.key.length > 1);
        choice.firstElementChild!.textContent = selected && step.mode === 'order' ? String(picks.indexOf(n) + 1) :
          selected ? '✓' : letter(n);
        if (state.review) {
          const right = step.mode === 'order' ? step.key[picks.indexOf(n)] === n : step.key.includes(n);
          if (right) choice.classList.add('answer');
          if (selected) choice.firstElementChild!.textContent =
            (step.mode === 'order' ? String(picks.indexOf(n) + 1) : letter(n)) + (right ? '✓' : '×');
        }
      });
      submit.disabled = picks.length !== step.key.length;
    }
    refresh();
    board.append(...options);
    if (state.review) {
      const feedback = explain(step, picks);
      const next = button(step.mode === 'decide' && !correct(step, picks) ?
        label('Handle the fallout', '處理後續狀況', 'Resolver el incidente') : i + 1 === steps.length ? label('See results', '查看成績', 'Ver resultado') :
        label('Continue', '繼續', 'Continuar'), () => {
        state.review = false;
        reading = performance.now();
        update();
      }, 'primary');
      board.append(feedback, next);
      feedback.tabIndex = -1;
      feedback.focus();
      feedback.scrollIntoView({block:'nearest'});
    } else {
      board.append(submit);
      window.scrollTo(0, 0);
      heading.tabIndex = -1;
      heading.focus({preventScroll: true});
    }
  }
  function update() {
    try { persist(); } catch { fail(); return; }
    draw();
  }
  addEventListener('pagehide', () => { api.Terminate(''); }, {once:true});
  update();
}
