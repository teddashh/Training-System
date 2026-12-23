/* Modernized from the API surface of David Hodges / OutermostLMSV5.js.
 * MIT attribution: vendor/scorm-reference/LICENSE.txt.
 * The synchronous SCORM API writes to an in-memory buffer; durable commits
 * are acknowledged asynchronously by the authenticated parent application.
 */
(() => {
  const cmi = {
    'cmi.core.lesson_status': 'not attempted', 'cmi.completion_status': 'unknown',
    'cmi.success_status': 'unknown', 'cmi.core.credit': 'credit', 'cmi.credit': 'credit',
    'cmi.core.lesson_mode': 'normal', 'cmi.mode': 'normal', 'cmi._version': '1.0',
    'cmi.student_preference.audio': '0', 'cmi.student_preference.speed': '0',
    'cmi.student_preference.text': '0', 'cmi.learner_preference.audio_level': '1',
    'cmi.learner_preference.delivery_speed': '1', 'cmi.learner_preference.audio_captioning': '0',
    'cmi.core.total_time': '0000:00:00.00', 'cmi.total_time': 'PT0S',
    'cmi.time_limit_action': 'continue,no message',
    'cmi.student_data.time_limit_action': 'continue,no message',
    ...CONFIG.cmi
  };
  let initialized = false, terminated = false, error = '0', sequence = 0, timer;
  let dirty = true, pending = false, explicitProgress = false;
  let nav = CONFIG.navigation, request = '_none_', discarded = false;
  const decimal = /^[+-]?(?:\d+\.?\d*|\.\d+)$/;
  const span = /^(?:P(?=\d|T\d)(?:\d+Y)?(?:\d+M)?(?:\d+D)?(?:T(?=\d)(?:\d+H)?(?:\d+M)?(?:\d+(?:\.\d{1,2})?S)?)?)$/;
  const clock = /^\d{2,4}:[0-5]\d:[0-5]\d(?:\.\d{1,2})?$/;
  const time = /^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,2})?$/;
  function timestamp(value) {
    const match = /^(\d{4})-(\d\d)-(\d\d)T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,2})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)?$/.exec(value);
    if (!match) return false;
    const date = new Date(match[0].slice(0, 10));
    return Number.isFinite(date.getTime()) && date.toISOString().startsWith(match[0].slice(0, 10));
  }

  // SCORM 1.2 uses CMIFeedback. SCORM 2004 reserves literal bracketed
  // delimiters, so a comma or period inside an identifier is ordinary text.
  function validResponse(modern, type, text, pattern) {
    const number = value => decimal.test(value) && Number.isFinite(+value);
    if (type === 'true-false') return (modern ? /^(?:true|false)$/ : /^[01tf]$/).test(text);
    if (!modern) {
      if (type === 'numeric') return number(text);
      if (type === 'likert') return /^[0-9a-z]$/.test(text);
      if (type === 'fill-in' || type === 'performance') return Array.from(text).length <= 255;
      if (type !== 'sequencing' && text.startsWith('{') && text.endsWith('}')) text = text.slice(1, -1);
      const item = type === 'matching' ? /^[0-9a-z]\.[0-9a-z]$/ : /^[0-9a-z]$/;
      return text.split(',').every(v => item.test(v));
    }
    function range(value) {
      const [low, high, extra] = value.split('[:]');
      if (high === undefined) return number(low);
      return extra === undefined && (!low || number(low)) && (!high || number(high))
        && (!low || !high || +low <= +high);
    }
    const identifier = value => value.length > 0 && !/[\s[\]{}<>"\\^\x00-\x1f\x7f]|%(?![\da-f]{2})/i.test(value);
    if (type === 'numeric') return pattern ? range(text) : number(text);
    if (type === 'likert') return identifier(text);
    if (type === 'other') return true;
    if (type === 'choice' || type === 'sequencing') {
      if (!text) return true;
      const parts = text.split('[,]');
      return parts.every(identifier) && (type === 'sequencing' || new Set(parts).size === parts.length);
    }
    if (type === 'matching') {
      if (!text) return !pattern;
      return text.split('[,]').every(pair => {
        const sides = pair.split('[.]');
        return sides.length === 2 && sides.every(identifier);
      });
    }
    const flags = new Set();
    if (pattern) {
      for (const flag of ['order_matters', 'case_matters']) {
        if ((flag === 'order_matters' && type !== 'long-fill-in') ||
            (flag === 'case_matters' && type !== 'performance')) flags.add(flag);
      }
    }
    while (/^\{(?:order_matters|case_matters)=/.test(text)) {
      const match = /^\{(order_matters|case_matters)=(true|false)\}/.exec(text);
      if (!match || !flags.delete(match[1])) return false;
      text = text.slice(match[0].length);
    }
    if (type === 'performance') {
      return text.split('[,]').every(step => {
        const [name, answer, extra] = step.split('[.]');
        return answer !== undefined && extra === undefined && !!(name || answer)
          && (!name || identifier(name)) && (!answer.includes('[:]') || (pattern && range(answer)));
      });
    }
    const values = type === 'fill-in' ? text.split('[,]') : [text];
    return values.every(value => {
      if (value.startsWith('{lang=')) {
        const language = /^\{lang=[a-z]{1,8}(?:-[a-z0-9]{1,8})*\}/i.exec(value);
        if (!language) return false;
        value = value.slice(language[0].length);
      }
      return !/^\{(?:lang|order_matters|case_matters)=/.test(value);
    });
  }

  // Apply manifest time actions in the isolated wrapper even when the SCO
  // itself never checks max_time_allowed. Do not discard an unacknowledged save.
  let limitTimer;
  function startLimit() {
    if (!Number.isFinite(CONFIG.time_limit_ms)) return;
    const legacy = CONFIG.cmi['cmi.student_data.time_limit_action'] != null;
    const action = cmi[legacy ? 'cmi.student_data.time_limit_action' : 'cmi.time_limit_action'];
    const exited = action.startsWith('exit,');
    const notify = action.endsWith(',message');
    if (!exited && !notify) return;
    const deadline = performance.now() + CONFIG.time_limit_ms;
    function check() {
      if (terminated) return;
      const remaining = deadline - performance.now();
      if (remaining > 0) {
        limitTimer = setTimeout(check, Math.min(2147483647, Math.ceil(remaining)));
        return;
      }
      if (exited) {
        terminated = true;
        clearInterval(timer);
        cmi[legacy ? 'cmi.core.exit' : 'cmi.exit'] = 'time-out';
        flush();
        document.getElementById('sco')?.remove();
      }
      parent.postMessage({ type: 'scorm.timeout', nonce: CONFIG.nonce, exited, notify }, CONFIG.origin);
    }
    limitTimer = setTimeout(check, Math.min(2147483647, CONFIG.time_limit_ms));
  }

  function evaluateStatus() {
    const progress = cmi['cmi.progress_measure'];
    if (progress != null && cmi['cmi.completion_threshold'] != null)
      cmi['cmi.completion_status'] = +progress >= +cmi['cmi.completion_threshold'] ? 'completed' : 'incomplete';
    const scaled = cmi['cmi.score.scaled'];
    if (scaled != null && cmi['cmi.scaled_passing_score'] != null)
      cmi['cmi.success_status'] = +scaled >= +cmi['cmi.scaled_passing_score'] ? 'passed' : 'failed';
    const raw = cmi['cmi.core.score.raw'];
    if (raw != null && cmi['cmi.student_data.mastery_score'] != null)
      cmi['cmi.core.lesson_status'] = +raw >= +cmi['cmi.student_data.mastery_score'] ? 'passed' : 'failed';
  }

  // Both APIs share the same launch buffer. Each uses its own names, access
  // rules and error codes. Indexed records use '#' only inside the schema.
  function model(modern) {
    const fields = new Map(), children = new Map(), arrays = new Set();
    const errors = modern ? {
      103: 'Already initialized', 104: 'Content instance terminated',
      112: 'Termination before initialization', 113: 'Termination after termination',
      122: 'Retrieve before initialization', 123: 'Retrieve after termination',
      132: 'Store before initialization', 133: 'Store after termination',
      142: 'Commit before initialization', 143: 'Commit after termination',
      301: 'General get failure', 351: 'General set failure', 391: 'General commit failure',
      401: 'Undefined data model element', 402: 'Unimplemented data model element',
      403: 'Value not initialized', 404: 'Read only', 405: 'Write only',
      406: 'Data type mismatch', 407: 'Value out of range', 408: 'Data model dependency not established'
    } : {
      202: 'Element cannot have children', 203: 'Element is not an array',
      301: 'Not initialized', 401: 'Not implemented', 402: 'Cannot set keyword',
      403: 'Read only', 404: 'Write only', 405: 'Incorrect data type'
    };
    Object.assign(errors, { 0: 'No error', 101: 'General exception', 201: 'Invalid argument' });
    function field(names, access = 'rw', valid = null, min = -Infinity, max = Infinity) {
      for (const name of names.split(' ')) {
        fields.set('cmi.' + name, { access, valid, min, max });
        const path = name.split('.');
        for (let i = 1; i < path.length; i++) {
          const group = 'cmi.' + path.slice(0, i).join('.');
          if (path[i] === '#') arrays.add(group);
          else {
            if (!children.has(group)) children.set(group, new Set());
            children.get(group).add(path[i]);
          }
        }
      }
    }
    const completion = /^(?:completed|incomplete|not attempted|unknown)$/;
    const success = /^(?:passed|failed|unknown)$/;
    const status = /^(?:passed|completed|failed|incomplete|browsed|not attempted)$/;
    const caption = /^(?:-1|0|1)$/;
    const id = /^\S{1,4000}$/;
    function score(key) {
      if (modern) field(key + '.scaled', 'rw', decimal, -1, 1);
      for (const part of ['raw', 'min', 'max'])
        field(key + '.' + part, 'rw', decimal, modern ? -Infinity : 0, modern ? Infinity : 100);
    }
    field('suspend_data');
    field('launch_data', 'r');
    // Some 1.2 packages also report this 2004 progress extension.
    field('progress_measure', 'rw', decimal, 0, 1);
    if (modern) {
      field('_version credit entry learner_id learner_name mode total_time completion_threshold scaled_passing_score max_time_allowed time_limit_action', 'r');
      field('location');
      field('completion_status', 'rw', completion);
      field('success_status', 'rw', success);
      field('session_time', 'w', span);
      field('exit', 'w', /^(?:timeout|time-out|suspend|logout|normal|)$/);
      score('score');
      field('learner_preference.audio_level learner_preference.delivery_speed', 'rw', decimal, 0);
      field('learner_preference.language', 'rw', /^(?:[a-z]{1,8}(?:-[a-z0-9]{1,8})*)?$/i);
      field('learner_preference.audio_captioning', 'rw', caption);
      for (const side of ['learner', 'lms']) {
        const prefix = 'comments_from_' + side + '.#.';
        const access = side === 'lms' ? 'r' : 'rw';
        field(prefix + 'comment ' + prefix + 'location', access);
        field(prefix + 'timestamp', access, timestamp);
      }
    } else {
      field('core.student_id core.student_name', 'r');
      field('core.lesson_location');
      field('core.credit', 'r');
      field('core.lesson_status', 'rw', status);
      field('core.entry', 'r');
      score('core.score');
      field('core.total_time core.lesson_mode', 'r');
      field('core.exit', 'w', /^(?:time-out|suspend|logout|)$/);
      field('core.session_time', 'w', clock);
      field('comments');
      field('comments_from_lms student_data.mastery_score student_data.max_time_allowed student_data.time_limit_action', 'r');
      field('student_preference.audio', 'rw', /^-?\d+$/, -1, 100);
      field('student_preference.language');
      field('student_preference.speed', 'rw', /^-?\d+$/, -100, 100);
      field('student_preference.text', 'rw', caption);
    }
    field('objectives.#.id', 'rw', id);
    score('objectives.#.score');
    if (modern) {
      field('objectives.#.success_status', 'rw', success);
      field('objectives.#.completion_status', 'rw', completion);
      field('objectives.#.description');
      field('objectives.#.progress_measure', 'rw', decimal, 0, 1);
    } else field('objectives.#.status', 'rw', status);
    const access = modern ? 'rw' : 'w';
    field('interactions.#.id interactions.#.objectives.#.id', access, id);
    field('interactions.#.type', access, modern
      ? /^(?:true-false|choice|fill-in|long-fill-in|matching|performance|sequencing|likert|numeric|other)$/
      : /^(?:true-false|choice|fill-in|matching|performance|sequencing|likert|numeric)$/);
    field('interactions.#.correct_responses.#.pattern', access);
    field('interactions.#.weighting', access, decimal);
    field(modern ? 'interactions.#.learner_response' : 'interactions.#.student_response', access);
    field('interactions.#.result', access, v => decimal.test(v) ||
      ['correct', modern ? 'incorrect' : 'wrong', 'unanticipated', 'neutral'].includes(v));
    field('interactions.#.latency', access, modern ? span : clock);
    if (modern) {
      field('interactions.#.timestamp', access, timestamp);
      field('interactions.#.description');
    } else field('interactions.#.time', access, time);

    function fail(code, result = 'false') { error = String(code); return result; }
    function state(before, after) { return modern ? (terminated ? after : before) : 301; }
    function schema(key) { return key.replace(/\.(?:0|[1-9]\d*)(?=\.|$)/g, '.#'); }
    function count(group) {
      const prefix = group + '.';
      const indexes = new Set();
      for (const key in cmi) {
        if (!key.startsWith(prefix)) continue;
        const index = key.slice(prefix.length).split('.', 1)[0];
        if (/^\d+$/.test(index)) indexes.add(index);
      }
      return indexes.size;
    }
    function get(key) {
      if (!initialized || terminated) return fail(state(122, 123), '');
      error = '0';
      if (typeof key !== 'string' || key.includes('#')) return fail(201, '');
      if (modern && (nav || CONFIG.version === '2004') && key.startsWith('adl.nav.')) {
        if (key === 'adl.nav.request') return request;
        if (key === 'adl.nav.request_valid.continue') return String(Boolean(nav?.next));
        if (key === 'adl.nav.request_valid.previous') return String(Boolean(nav?.previous));
        const choice = /^adl\.nav\.request_valid\.(?:choice|jump)\.\{target=([^}]+)\}$/.exec(key);
        if (choice) return String(Boolean(nav?.items.some(item => item.id === choice[1] && item.available)));
        return fail(401, '');
      }
      const path = schema(key);
      if (path.endsWith('._count')) {
        return arrays.has(path.slice(0, -7)) ? String(count(key.slice(0, -7))) : fail(modern ? 401 : 203, '');
      }
      if (path.endsWith('._children')) {
        const group = path.slice(0, -10);
        const names = children.get(arrays.has(group) ? group + '.#' : group);
        return names ? [...names].join(',') : fail(modern ? 401 : 202, '');
      }
      const rule = fields.get(path);
      if (!rule) return fail(modern ? 401 : 201, '');
      if (rule.access === 'w') return fail(modern ? 405 : 404, '');
      if (key.endsWith('_status')) evaluateStatus();
      if (modern && !Object.hasOwn(cmi, key)) return fail(403, '');
      return cmi[key] ?? '';
    }
    function set(key, value) {
      if (!initialized || terminated) return fail(state(132, 133));
      if (typeof key !== 'string' || key.includes('#') || !['string', 'number', 'boolean'].includes(typeof value)) return fail(201);
      if (modern && (nav || CONFIG.version === '2004') && key.startsWith('adl.nav.')) {
        if (key.startsWith('adl.nav.request_valid.')) return fail(404);
        if (key !== 'adl.nav.request') return fail(401);
        const match = /^\{target=([^}]+)\}(?:choice|jump)$/.exec(value);
        if (match ? !nav?.items.some(item => item.id === match[1])
          : !['_none_', 'continue', 'previous', 'exit', 'exitAll', 'suspendAll', 'abandon', 'abandonAll'].includes(value)) return fail(406);
        request = value;
        error = '0';
        return 'true';
      }
      const path = schema(key);
      if (/\._(?:count|children)$/.test(path)) return fail(modern ? 404 : 402);
      const rule = fields.get(path);
      if (!rule) return fail(modern ? 401 : 201);
      if (rule.access === 'r') return fail(modern ? 404 : 403);
      const text = String(value);
      const { valid, min, max } = rule;
      if (text.length > 64000 || (valid && !(valid instanceof RegExp ? valid.test(text) : valid(text))))
        return fail(modern ? 406 : 405);
      if ((valid === decimal && !Number.isFinite(+text)) || +text < min || +text > max)
        return fail(modern ? 407 : 405);
      if (path.includes('#')) {
        for (const index of key.matchAll(/\.(\d+)\./g)) {
          const group = key.slice(0, index.index);
          if (+index[1] > count(group)) return fail(modern ? 351 : 201);
          const row = group + '.' + index[1];
          if (group.startsWith('cmi.comments_') || group.endsWith('.correct_responses')) continue;
          if (key !== row + '.id' && !cmi[row + '.id']) return fail(modern ? 408 : 201);
          if (key === row + '.id' && group.endsWith('.objectives') && Object.keys(cmi).some(k =>
            k !== key && k.startsWith(group + '.') && k.endsWith('.id') && cmi[k] === text))
            return fail(modern ? 351 : 201);
        }
        if (/\.(?:learner_response|student_response|pattern)$/.test(path)) {
          const type = cmi[key.split('.').slice(0, 3).join('.') + '.type'];
          if (!type) return fail(modern ? 408 : 201);
          const pattern = path.endsWith('.pattern');
          if (modern && pattern && ['true-false', 'likert', 'numeric', 'other'].includes(type)
              && !key.endsWith('.correct_responses.0.pattern')) return fail(351);
          if (!validResponse(modern, type, text, pattern)) return fail(modern ? 406 : 405);
        }
      }
      if (key === 'cmi.progress_measure') explicitProgress = true;
      if (cmi[key] !== text) dirty = true;
      cmi[key] = text;
      error = '0';
      return 'true';
    }
    return {
      Initialize(value) {
        if (value !== '') return fail(201);
        if (initialized || terminated) return fail(modern ? (terminated ? 104 : 103) : 101);
        initialized = true;
        error = '0';
        timer = setInterval(() => flush(undefined, true), 15000);
        startLimit();
        return 'true';
      },
      GetValue: get,
      SetValue: set,
      Commit(value) {
        if (value !== '') return fail(201);
        if (!initialized || terminated) return fail(state(142, 143));
        flush(); error = '0'; return 'true';
      },
      Terminate(value) {
        if (value !== '') return fail(201);
        if (!initialized || terminated) return fail(state(112, 113));
        terminated = true;
        clearInterval(timer);
        if (limitTimer !== undefined) clearTimeout(limitTimer);
        discarded = request === 'abandon' || request === 'abandonAll';
        if (request === 'suspendAll') cmi['cmi.exit'] = 'suspend';
        flush(undefined, false, request === '_none_' ? undefined : request, true);
        error = '0'; return 'true';
      },
      GetLastError: () => error,
      GetErrorString: code => errors[code] || 'Unknown error',
      GetDiagnostic: code => errors[code || error] || 'Unknown error'
    };
  }
  function samplePackageProgress() {
    if (explicitProgress) return;
    try {
      const content = document.getElementById('sco')?.contentWindow;
      // Rise exports its own course percentage; do not infer it from quiz scores.
      if (content?.RiseLMSInterface?.isReady()) {
        const progress = content.RiseLMSInterface.getProgress();
        const percent = progress?.percentComplete ?? progress?.p;
        if (typeof percent === 'number' && Number.isFinite(percent) && percent >= 0 && percent <= 100)
          cmi['cmi.progress_measure'] = String(percent / 100);
      }
      // Adapt tracks required components, independently of assessment scores.
      if (content?.require?.defined?.('core/js/adapt')) {
        const adapt = content.require('core/js/adapt');
        const required = adapt.components?.models?.filter(m => m.get('_isAvailable') !== false && !m.get('_isOptional'));
        if (required?.length) cmi['cmi.progress_measure'] = String(required.filter(m => m.get('_isComplete')).length / required.length);
      }
    } catch { /* Other packages keep their standard SCORM reporting. */ }
  }
  function flush(closeRequest, automatic = false, navigationRequest, ended = false) {
    if (discarded) {
      parent.postMessage({ type: 'scorm.commit', nonce: CONFIG.nonce, sequence: ++sequence,
        close_request: closeRequest, navigation_request: request, terminated: true, cmi: {} }, CONFIG.origin);
      return;
    }
    const before = cmi['cmi.progress_measure'];
    samplePackageProgress();
    evaluateStatus();
    if (automatic && before === cmi['cmi.progress_measure'] && !dirty) {
      // A lost acknowledgement gets a retry on the next interval.
      dirty = pending;
      return;
    }
    dirty = false;
    pending = true;
    parent.postMessage({ type: 'scorm.commit', nonce: CONFIG.nonce, sequence: ++sequence, close_request: closeRequest, navigation_request: navigationRequest, terminated: ended, cmi: CONFIG.untracked ? {} : { ...cmi } }, CONFIG.origin);
  }
  window.API_1484_11 = model(true);
  window.API = Object.fromEntries(Object.entries(model(false)).map(([key, value]) =>
    [key === 'Terminate' ? 'LMSFinish' : 'LMS' + key, value]));
  addEventListener('message', event => {
    if (event.source !== parent || event.origin !== CONFIG.origin || event.data?.nonce !== CONFIG.nonce) return;
    if (event.data.type === 'scorm.flush' && typeof event.data.close_request === 'string') {
      // A close flush includes buffered values even after LMSFinish. The parent
      // only removes this frame after the matching durable save succeeds.
      if (initialized) flush(event.data.close_request, false,
        terminated && request !== '_none_' ? request : undefined, terminated);
      else parent.postMessage({ type: 'scorm.flushed', nonce: CONFIG.nonce, close_request: event.data.close_request }, CONFIG.origin);
    }
    if (event.data.type === 'scorm.ack' && event.data.sequence === sequence) {
      pending = false;
      if (event.data.ok && nav && event.data.navigation) nav = event.data.navigation;
      if (!event.data.ok) { dirty = true; error = '101'; }
    }
  });
  addEventListener('pagehide', () => { if (initialized && !terminated) flush(); });
})();
