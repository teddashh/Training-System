import type { Course, User } from '../src/types.ts';
import { access, type DemoData, type DemoEnrollment } from './data.ts';
import { missingRequirement } from './admission.ts';

// Keep quoted commas, doubled quotes and embedded newlines in the same field.
function readTable(text: string) {
  const table: string[][] = [];
  const input = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n') + '\n';
  let row: string[] = [], field = '', quoted = false, closed = false;
  for (let i = 0; i < input.length; i++) {
    const char = input[i];
    if (quoted) {
      if (char !== '"') field += char;
      else if (input[i + 1] === '"') { field += '"'; i++; }
      else { quoted = false; closed = true; }
    } else if (char === ',' || char === '\n') {
      if (char === '\n' && !field && !closed && !row.length) continue;
      row.push(field.trim()); field = ''; closed = false;
      if (char === '\n') { table.push(row); row = []; }
      if (table.length > 501 || row.length > 9) return null;
    } else if (closed) return null;
    else if (!field && char === '"') quoted = true;
    else field += char;
  }
  return quoted ? null : table;
}

type Register = (course: Course, userId: number, session: number | null, approve: boolean) => DemoEnrollment;

export function importParticipants(data: DemoData, body: Record<string, unknown>, now: number, register: Register) {
  if (typeof body.csv !== 'string' || body.csv.length > 1_000_000) return 'The CSV file must be smaller than 1 MB.';
  const records = readTable(body.csv);
  if (!records) return 'The CSV file is malformed.';
  const headers = records.shift()?.map(key => key.toLowerCase()) || [];
  const native = headers.includes('firstname') || headers.includes('lastname');
  const allowed = native ? ['firstname', 'lastname', 'email', 'username', 'password', 'institute', 'department', 'roll_no', 'remove']
    : ['username', 'email', 'employee_id', 'display_name', 'department', 'employment', 'remove'];
  if (new Set(headers).size !== headers.length || headers.some(key => !allowed.includes(key)) ||
      !(native ? ['firstname', 'lastname', 'email'].every(key => headers.includes(key)) : headers.includes('username')))
    return 'CSV needs a username column or firstname, lastname and email. Use only supported columns.';
  if (!records.length) return 'Import between 1 and 500 participants at a time.';
  const course = data.courses.find(c => c.id === body.course);
  if (!course && (body.course || body.session || body.notify)) return 'Select a course for enrollment changes.';
  const session = course?.sessions.find(s => s.id === body.session);
  if (course?.delivery_mode === 'scheduled' ? !session || session.cancelled || Date.parse(session.ends_at) <= now : !!body.session)
    return 'Choose an available session.';
  const changes = {created: 0, enrolled: 0, removed: 0, unchanged: 0, notified: 0};
  let seats = session ? session.capacity - data.enrollments.filter(e => e.session?.id === session.id && ['approved', 'pending'].includes(e.status)).length : Infinity;
  const users = [...data.users];
  const edits = new Map<number, 'approved' | 'removed'>();
  const seen = new Set<number>();
  const errors: {row: number; message: string}[] = [];
  for (const [index, cells] of records.entries()) {
    const fail = (message: string) => errors.push({row:index + 2, message});
    if (cells.length !== headers.length) { fail('The number of CSV values does not match the header.'); continue; }
    const row = Object.fromEntries(headers.map((key, i) => [key, cells[i]]));
    if (row.password) { fail('Remove passwords from the CSV before importing.'); continue; }
    if (native && (!row.firstname || !row.lastname || !row.email)) { fail('Enter a first name, last name and email.'); continue; }
    if (!native && !row.username) { fail('Enter a username.'); continue; }
    if (row.remove && !['true', 'false'].includes(row.remove.toLowerCase())) { fail('Use true or false for remove.'); continue; }
    const removing = row.remove?.toLowerCase() === 'true';
    if (removing && !course) { fail('Select a course for enrollment changes.'); continue; }
    const ids = {username:row.username, email:row.email, employee_id:row.employee_id || row.roll_no};
    const keys = Object.values(ids).filter(Boolean).map(s => s.toLowerCase());
    const matches = users.filter(u => [u.username, u.email, u.employee_id].some(s => s && keys.includes(s.toLowerCase())));
    let user = matches[0];
    if (user) {
      if (!course || matches.length > 1 || (Object.keys(ids) as (keyof typeof ids)[]).some(k => ids[k] && ids[k].toLowerCase() !== user[k]?.toLowerCase())) {
        fail('The sign-in identifiers do not match one account.'); continue;
      }
      if (!removing && !user.is_active) { fail('Select active participants.'); continue; }
    } else {
      if (removing) { fail('The participant to remove was not found.'); continue; }
      const username = row.username || row.email;
      if (!/^[\p{L}\p{N}_@.+-]{1,150}$/u.test(username) || (row.email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(row.email)) ||
          (row.employment && !['employee','contractor'].includes(row.employment))) { fail('Check the required fields.'); continue; }
      user = {
        id: Math.max(0, ...users.map(u => u.id)) + 1, username, email: row.email || '', employee_id: ids.employee_id || null,
        display_name: native ? row.firstname + ' ' + row.lastname : row.display_name || '',
        role: 'learner', access: access(false), employment: row.employment || 'employee', is_active:true,
        department:[row.institute, row.department].filter(Boolean).join(' / '),
      } satisfies User;
      users.push(user); changes.created++;
    }
    if (!course) continue;
    if (seen.has(user.id)) { fail('Listed twice'); continue; }
    seen.add(user.id);
    const existing = data.enrollments.find(e => e.course === course.id && e.user_id === user.id);
    if (existing?.session && existing.session.id !== session?.id) { fail('This participant is registered for another session.'); continue; }
    const status = removing ? 'removed' : 'approved';
    if (existing?.status === status && existing.session?.id === session?.id) { changes.unchanged++; continue; }
    if (!removing && missingRequirement(data, course, user.id)) { fail('Prerequisite not met'); continue; }
    if (existing?.session && ['approved', 'pending'].includes(existing.status)) seats++;
    if (removing) changes.removed++;
    else { changes.enrolled++; seats--; }
    edits.set(user.id, status);
  }
  if (seats < 0) return 'No seats left';
  const valid = errors.length === 0, applied = valid && body.apply === true;
  if (applied) {
    data.users = users;
    if (course) for (const [id, status] of edits) {
      const row = register(course, id, session?.id || null, true);
      row.status = status;
      row.reviewed_at = new Date(now).toISOString();
    }
  }
  return {valid, applied, errors, count: records.length, ...(course && valid && {changes})};
}
