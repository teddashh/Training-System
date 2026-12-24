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
type Bookmark = {
  slug: string; page: number; practicing?: boolean; answers: Answer[]; review: boolean; draft?: number[];
  count?: number; release?: number; source?: number; worksheet?: (number | null)[];
  revisit?: number; furthest?: number;
};

export function correct(step: Step, picks: number[]) {
  return step.key.length === picks.length && step.key.every((n, i) =>
    step.mode === 'inspect' ? picks.includes(n) : picks[i] === n);
}

export function itinerary(course: Case, answers: Answer[]) {
  const steps = course.steps;
  if (!answers[1] || correct(steps[1], answers[1].picks)) return steps;
  return [...steps.slice(0, 2), course.recovery, ...steps.slice(2)];
}

function validPicks(step: Step, picks: number[]) {
  return Array.isArray(picks) && picks.length <= step.key.length && new Set(picks).size === picks.length &&
    picks.every(n => Number.isInteger(n) && n >= 0 && n < step.options.length);
}

export function resume(course: Case, raw: string): Bookmark {
  const fresh = {slug: course.slug, page: 0, answers: [], review: false};
  if (!raw) return fresh;
  try {
    const saved: Bookmark = JSON.parse(raw);
    if (saved.slug !== course.slug || !Array.isArray(saved.answers) || saved.answers.length > course.steps.length + 1 ||
        typeof saved.review !== 'boolean' || (saved.review && !saved.answers.length)) return fresh;
    // Older case-only bookmarks retain practice answers but must start with instruction.
    saved.page ??= 0;
    if (!Number.isInteger(saved.page) || saved.page < 0 || saved.page > 3) return fresh;
    if (saved.practicing !== true) delete saved.practicing;
    const steps = itinerary(course, saved.answers);
    if (saved.answers.length > steps.length) return fresh;
    for (const [i, answer] of saved.answers.entries()) {
      const step = steps[i];
      if (!validPicks(step, answer.picks) || answer.picks.length !== step.key.length ||
          !Number.isFinite(answer.seconds) || answer.seconds < 0 || answer.seconds > 86400) return fresh;
    }
    const next = steps[saved.answers.length];
    if (saved.review || !next || !saved.draft || !validPicks(next, saved.draft)) delete saved.draft;
    const inRange = (n: unknown, max: number) => typeof n === 'number' && Number.isInteger(n) && n >= 0 && n <= max;
    if (saved.page !== 3 || !inRange(saved.revisit, course.lessons.length - 1)) delete saved.revisit;
    if (!inRange(saved.furthest, 3)) delete saved.furthest;
    const lab = course.lab;
    if (lab.kind !== 'lot' || !inRange(saved.count, 120)) delete saved.count;
    if (lab.kind !== 'lot' || !inRange(saved.release, 12)) delete saved.release;
    if (lab.kind !== 'compare' || !inRange(saved.source, lab.records.length - 1)) delete saved.source;
    if (lab.kind !== 'compare' || !Array.isArray(saved.worksheet) || saved.worksheet.length !== lab.entries.length ||
        saved.worksheet.some(n => n !== null && !inRange(n, lab.records.length - 1))) delete saved.worksheet;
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
    write(path + 'weighting', 0);
    write(path + 'description', [step.prompt[lang], ...labels].join('  /  '));
    write(path + 'correct_responses.0.pattern', response(step.key));
    write(path + 'learner_response', response(picks));
    write(path + 'result', matched ? 'correct' : 'incorrect');
    write(path + 'latency', 'PT' + seconds.toFixed(2) + 'S');
  });
  const done = state.page === 4;
  const current = state.revisit ?? state.page;
  const location = current < 3 ? 'lesson-' + (current + 1) :
    done ? 'completed' : state.practicing ? 'practice' : 'checklist';
  write('location', location);
  write('suspend_data', done ? '' : JSON.stringify(state));
  write('progress_measure', Math.max(state.page, state.furthest ?? 0) / 4);
  write('completion_status', done ? 'completed' : 'incomplete');
  write('exit', done ? 'normal' : 'suspend');
  write('session_time', 'PT' + elapsed.toFixed(2) + 'S');
  if (api.Commit('') !== 'true') throw new Error('Commit');
}

export function play(api: Scorm, course: Case, lang: Locale, image: string, reviewLesson?: number) {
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
  if (reviewLesson && Number.isInteger(reviewLesson) && reviewLesson >= 1 && reviewLesson <= course.lessons.length) {
    state.furthest = Math.max(state.furthest ?? 0, state.page);
    state.page = reviewLesson - 1;
    delete state.revisit;
    delete state.practicing;
  }
  const feedback = Number(api.GetValue('cmi.comments_from_lms._count')) > 0 ?
    api.GetValue('cmi.comments_from_lms.0.comment') : '';
  const {answers} = state;
  const time = (since: number) => Math.min(86400, (performance.now() - since) / 1000);
  const persist = () => save(api, course, lang, state, time(started));
  // A working copy is resumable, but never sent as a scored interaction.
  const keepDraft = () => {
    if (api.SetValue('cmi.suspend_data', JSON.stringify(state)) !== 'true' || api.Commit('') !== 'true') fail();
  };
  const outcome = (ok: boolean) => ok ? label('Correct', '答對了', 'Correcto') : label('Review this decision', '重新檢視這個決定', 'Revisa esta decisión');
  const explain = (step: Step, picks: number[]) => {
    const ok = correct(step, picks);
    const note = el('section', ok ? 'right' : 'wrong');
    note.append(el('strong', '', outcome(ok)));
    if (!ok) note.append(el('p', '', step.coach[lang]));
    if (ok) note.append(el('p', '', step.effect[lang]));
    if (!ok) note.append(el('p', 'solution', label('Best response', '建議做法', 'Mejor respuesta') + ' · ' +
      step.key.map(n => step.options[n][lang]).join(step.mode === 'order' ? ' → ' : ' + ')));
    if (!ok) {
      const chapter = {inspect:0, decide:1, recover:1, order:course.slug === 'payments' ? 2 : 1, apply:2}[step.mode];
      note.append(button(label('Revisit','回看教材','Repasar') + ' · ' + course.lessons[chapter].heading[lang], () => {
        state.revisit = chapter;
        update();
      },'review-lesson'));
    }
    return note;
  };
  function checkedRecord() {
    const lab = course.lab;
    if (lab.kind === 'compare') return lab.entries.every((entry,i) => state.worksheet?.[i] === entry.source)
      ? lab.result[lang] : '';
    if (state.count !== 108) return '';
    return state.release === 8 ? label(
      'A17 · 16:00 · 108 + 8 = 116 cleared. Keep 4 on shelf 2 for the 17:00 retest.',
      'A17 · 16:00 · 108 + 8 = 116 件合格。第 2 層保留 4 件，17:00 複驗。',
      'A17 · 16:00 · 108 + 8 = 116 autorizadas. Quedan 4 en la balda 2 para la revisión de las 17:00.') :
      label('A17 · 15:00 · 108 cleared on cart 3. Hold 12 on shelf 2.', 'A17 · 15:00 · 3 號推車 108 件合格，第 2 層 12 件待判。',
        'A17 · 15:00 · 108 autorizadas en el carro 3 y 12 retenidas en la balda 2.');
  }
  const checklist = label('Job checklist','工作檢核表','Lista de control');
  function jobAid() {
    // Build a self-contained printable sheet from authored material only.
    const sheet = document.implementation.createHTMLDocument(course.title[lang]);
    sheet.documentElement.lang = lang;
    const charset = el('meta');
    charset.setAttribute('charset', 'utf-8');
    const viewport = el('meta');
    viewport.name = 'viewport';
    viewport.content = 'width=device-width,initial-scale=1';
    sheet.head.prepend(charset,viewport);
    sheet.head.append(el('style','',`
      body{max-width:44rem;margin:2rem auto;padding:0 1rem;font:1rem/1.5 system-ui,sans-serif;color:#183e59;overflow-wrap:anywhere}
      h1{font-size:1.5rem}h2{font-size:1.1rem;color:#176b67}section{break-inside:avoid;border-top:1px solid #afc1c9}
      p{margin:.5rem 0 1rem}label{display:block;font-weight:bold}input{width:1.2rem;height:1.2rem;vertical-align:middle}
      @media print{body{font-size:10pt;margin:0;padding:0}h1{font-size:15pt}h2{font-size:12pt}}`));
    sheet.body.append(el('h1','',course.title[lang] + ' · ' + checklist));
    for (const lesson of course.lessons) {
      const row = el('section');
      const check = el('input');
      check.type = 'checkbox';
      const task = el('label');
      task.append(check,' ',lesson.takeaway[lang]);
      row.append(el('h2','',lesson.heading[lang]),task,el('p','',lesson.method[lang]));
      sheet.body.append(row);
    }
    const record = checkedRecord();
    if (record) sheet.body.append(el('h2','',label('Worked record · training only','演練範例・僅供教學','Ejemplo de formación')),el('p','',record));
    sheet.body.append(el('section','',label('Reference _________   Owner _________   Next check _________',
      '紀錄編號 _________　負責人 _________　下次追蹤 _________','Referencia _________   Responsable _________   Próxima revisión _________')));
    const link = el('a','job-aid',label('Download checklist (HTML)','下載工作檢核表（HTML）','Descargar lista de control (HTML)'));
    link.download = course.slug + '-' + lang + '.html';
    link.href = 'data:text/html;charset=utf-8,' + encodeURIComponent('<!doctype html>' + sheet.documentElement.outerHTML);
    return link;
  }
  function workbench(step: Step) {
    const lab = course.lab;
    const panel = el('section', 'workbench');
    if (lab.kind === 'lot') {
      const note = el('p','lab-note');
      note.role = 'status';
      const release = step.mode === 'apply';
      if (!release && step.mode !== 'inspect') return panel;
      const title = el('label', '', release ? label('Try a partial release', '試算部分放行', 'Simula una autorización parcial') :
        label('Count the accepted units', '試算已驗收數量', 'Cuenta las piezas aceptadas'));
      const slider = el('input');
      slider.type = 'range';
      slider.min = '0';
      slider.max = release ? '12' : '120';
      const key = release ? 'release' : 'count';
      slider.value = String(state[key] ?? (release ? 0 : 120));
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
        if (state[key] === undefined) return;
        const target = release ? 8 : 108;
        const delta = Number(slider.value) - target;
        const units = Math.abs(delta);
        const reason = release ? label('Check the signed release for 8.', '請核對書面放行的 8 件。', 'Comprueba las 8 autorizadas por escrito.') :
          label('Check cart 3 against the 108 accepted units.', '請核對 3 號推車驗收合格的 108 件。', 'Coteja las 108 piezas del carro 3.');
        note.textContent = delta === 0 ?
          (release ? label('116 can ship. Keep 4 on hold until retested.', '可出貨 116 件，剩下 4 件留待複驗。','Pueden salir 116. Retén 4 hasta la revisión.') :
            label('All 120 located. Only 108 can ship.', '120 件都有下落，限出 108 件。', 'Las 120 están localizadas. Solo pueden salir 108.')) :
          (delta > 0 ? label('Over by ' + units + '. ', '多列 ' + units + ' 件。', 'Exceso de ' + units + '. ') :
            label('Short by ' + units + '. ', '少列 ' + units + ' 件。', 'Déficit de ' + units + '. ')) + reason;
      };
      slider.oninput = () => {
        state[key] = slider.valueAsNumber;
        updateLot();
      };
      slider.onchange = keepDraft;
      title.append(tally,slider);
      panel.append(title,bar,result,el('p','',release ?
        label('Move only the units covered by the new release.', '只移動這次取得放行的件數。', 'Mueve solo las piezas recién autorizadas.') :
        label('Try the cart count. How many pieces still need a location?', '拉到推車上的件數，還有幾件要找？', 'Prueba con el total del carro. ¿Cuántas quedan por localizar?')),note);
      updateLot();
    } else if (step.mode === 'inspect' || step.mode === 'decide') {
      const tools = el('div','sources');
      tools.role = 'group';
      tools.setAttribute('aria-label', lab.title[lang]);
      const fields = el('dl');
      fields.setAttribute('aria-live','polite');
      const controls = lab.records.map((row,index) => button(row.label[lang], () => {
        state.source = index;
        select(index);
        keepDraft();
      }));
      const select = (index: number) => {
        controls.forEach((control,i) => control.setAttribute('aria-pressed', String(i === index)));
        const values = lab.records[index].values;
        fields.replaceChildren(...lab.fields.flatMap((field,i) => [
          el('dt','',field[lang]), el('dd','',values[i][lang]),
        ]));
      }
      tools.append(...controls);
      panel.append(el('strong','',lab.title[lang]),tools,fields,el('p','',lab.tip[lang]));
      select(state.source ?? 0);
    }
    return panel;
  }
  function worksheet(lab: Extract<Case['lab'],{kind:'compare'}>) {
    const note = el('p','lab-note');
    note.role = 'status';
    const form = el('fieldset','worksheet');
    form.append(el('legend','',lab.task[lang]),
      el('p','',label('Optional · ungraded', '自由練習・不計分', 'Opcional · sin nota')));
    const report = () => {
      const error = lab.entries.find((entry,n) => state.worksheet?.[n] != null && state.worksheet[n] !== entry.source);
      note.textContent = error?.correction[lang] || checkedRecord() ||
        label('Choose the source for each field. You can revise any selection.', '請逐欄選擇資料來源，隨時可以修改。',
          'Elige la fuente de cada campo. Puedes cambiar tu selección.');
    };
    lab.entries.forEach((entry,n) => {
      const row = el('label','',(entry.label ?? lab.fields[entry.field])[lang]);
      const choice = el('select');
      choice.add(new Option(label('Choose a source','選擇資料來源','Elige una fuente'),''));
      lab.records.forEach((record,i) => choice.add(new Option(record.label[lang] + ' · ' + record.values[entry.field][lang], String(i))));
      choice.value = String(state.worksheet?.[n] ?? '');
      choice.onchange = () => {
        state.worksheet ??= lab.entries.map(() => null);
        state.worksheet[n] = choice.value === '' ? null : Number(choice.value);
        report();
        keepDraft();
      };
      row.append(choice);
      form.append(row);
    });
    report();
    form.append(note);
    return form;
  }
  function draw() {
    const steps = itinerary(course, answers);
    const i = answers.length - Number(state.review);
    const step = steps[i];
    const track = el('div', 'track');
    const progress = Math.max(state.page, state.furthest ?? 0);
    for (let n = 0; n < 4; n++) track.append(el('span', n < progress ? 'good' : n === progress ? 'now' : ''));
    const header = el('header');
    header.append(el('strong', '', course.title[lang]), track, el('span', '', label('Course progress', '課程進度', 'Progreso') + ' · ' + progress * 25 + '%'));
    root.replaceChildren(header);
    if (feedback) {
      const guidance = el('details', 'guidance');
      guidance.open = !answers.length;
      guidance.append(el('summary', '', label('Instructor feedback', '講師回饋', 'Comentarios del instructor')), el('p','',feedback));
      root.append(guidance);
    }
    const move = (page: number, practice = false) => {
      if (page < progress) state.furthest = progress;
      delete state.revisit;
      state.page = page;
      if (practice) state.practicing = true;
      else delete state.practicing;
      reading = performance.now();
      update();
    };
    const present = (node: HTMLElement, heading: HTMLElement) => {
      root.append(node);
      heading.tabIndex = -1;
      heading.focus({preventScroll:true});
      window.scrollTo(0,0);
    };
    const back = () => button(label('Previous lesson','上一節','Lección anterior'), () => move(state.page - 1));
    const current = state.revisit ?? state.page;
    const lesson = course.lessons[current];
    if (lesson) {
      const scene = el('section','scene lesson ' + course.slug);
      const side = el('aside');
      const art = el('img');
      art.src = image;
      art.alt = '';
      const index = el('ol','syllabus');
      course.lessons.forEach((unit, n) => {
        const line = el('li','',unit.heading[lang]);
        if (n === current) line.setAttribute('aria-current','step');
        index.append(line);
      });
      side.append(art,index,workbench(course.steps[current === 2 && course.lab.kind === 'lot' ? 3 : 0]));
      const body = el('section','teaching');
      const heading = el('h1','',lesson.heading[lang]);
      const example = el('section','worked');
      example.append(el('h2','',label('Worked example','現場示範','Ejemplo resuelto')),el('p','',lesson.example[lang]));
      const actions = el('div','lesson-actions');
      if (state.revisit !== undefined) {
        actions.append(button(state.practicing && step ? label('Return to practice','返回演練','Volver a la práctica') : checklist,
          () => move(3, state.practicing), 'primary'));
      } else {
        if (state.page) actions.append(back());
        actions.append(button(state.page === 2 ? label('Review the checklist','查看工作檢核表','Ver lista de control') :
          label('Next lesson','下一節','Siguiente lección'), () => move(state.page + 1), 'primary'));
      }
      body.append(el('small','',course.role[lang] + '   ·   ' + label('Lesson','教學','Lección') + ' ' + (current + 1) + ' / 3'),
        heading, el('p','',lesson.method[lang]), example);
      if (current === 0 && course.lab.kind === 'compare') body.append(worksheet(course.lab));
      body.append(el('p','takeaway',lesson.takeaway[lang]), actions);
      scene.append(side,body);
      present(scene,heading);
      return;
    }
    if (state.page === 4) {
      const summary = el('section','summary completed');
      const heading = el('h1','',label('Course complete','課程已完成','Curso completado'));
      summary.append(el('small','',course.title[lang]),heading,el('p','',label(
        'Save and close this course. Your learning platform records completion here. Any assigned exam is taken separately.',
        '請按「儲存並關閉」回到學習平台。這裡記錄完課，若有指派課後考試，請回平台另行應試。',
        'Guarda y cierra el curso. La plataforma registra la finalización. Los exámenes asignados se realizan por separado.')));
      summary.append(jobAid());
      present(summary,heading);
      return;
    }
    if (!state.practicing || !step) {
      const report = el('section', 'summary');
      const heading = el('h1','',checklist);
      const list = el('ol','checklist');
      for (const unit of course.lessons) list.append(el('li','',unit.takeaway[lang]));
      report.append(el('small','',course.title[lang]),heading,list,jobAid());
      const actions = el('div','lesson-actions');
      actions.append(back());
      if (step) {
        report.append(el('p','',label('Try a guided exercise if you want more practice. It carries no marks.',
          '想多練一次，可以進入情境演練。練習不計分，也不影響完課。','Puedes practicar con un caso guiado sin calificación.')));
        actions.append(button(answers.length || state.draft?.length ? label('Resume practice','繼續演練','Continuar práctica') :
          label('Guided practice','情境演練','Práctica guiada'), () => move(3,true),'practice'));
      }
      actions.append(button(label('Complete course','確認完課','Completar curso'), () => move(4),'primary'));
      report.append(actions);
      if (answers.length) report.append(el('h2','',label('Practice notes','演練紀錄','Notas de práctica')));
      answers.forEach(({picks}, n) => {
        const item = steps[n];
        const row = el('details');
        row.append(el('summary', '', (n + 1) + ' · ' + item.prompt[lang]), explain(item, picks));
        report.append(row);
      });
      present(report,heading);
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
    board.append(el('small','',label('Practice · ungraded','演練・不計分','Práctica sin nota')), el('small', '', (i + 1) + ' / ' + steps.length + '   ·   ' + mode), heading);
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
        keepDraft();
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
        label('Handle the fallout', '處理後續狀況', 'Resolver el incidente') : i + 1 === steps.length ? checklist :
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
    if (i + 1 !== steps.length || !state.review) board.append(button(checklist, () => move(3),'leave-practice'));
  }
  function update() {
    try { persist(); } catch { fail(); return; }
    draw();
  }
  addEventListener('pagehide', () => { api.Terminate(''); }, {once:true});
  update();
}
