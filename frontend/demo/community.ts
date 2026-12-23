import type { Course, User } from '../src/types.ts';
import { courseSections } from './courseGrades.ts';
import type { DemoData, DemoEnrollment } from './data.ts';

type Entry = {
  id: number; subject: string; body: string; created_at: string; author: string | null; hidden: boolean;
};
export type Topic = Entry & { course: number; module: string; parent: number | null; anonymous: boolean };
export type Announcement = Entry & {
  course: number; session: number | null; request: string; owner: number;
  recipients: { enrollment: number; user: number; read: boolean }[];
};

function page<T extends {id: number}>(rows: T[], before: number) {
  const items = rows.filter(row => row.id < before).slice(0, 31);
  return {items: items.slice(0, 30), next: items.length > 30 ? items[29].id : null};
}

export function community(data: DemoData, user: User, id: number, area: string, query: URLSearchParams,
    input: Record<string, unknown> | null, context: {
      manage: boolean; now: number; released: (course: Course) => boolean; lessonsOpen: (course: Course) => boolean;
      json: (value: unknown, status?: number) => Response; changed: (value: unknown, status?: number) => Response;
      error: (message: string, status?: number) => Response;
    }) {
  const {manage, now, released, json, changed, error} = context;
  const denied = () => error('Permission denied.', 403);
  const missing = () => error('Not found.', 404);
  const invalid = () => error('Invalid request.');
  const before = Number(query.get('before') ?? Number.MAX_SAFE_INTEGER);
  if (!Number.isSafeInteger(before) || before < 1) return invalid();
  const course = data.courses.find(c => c.id === id);
  function admitted(c: Course, row: DemoEnrollment) {
    return row.active && row.course === c.id && row.status === 'approved' && (c.delivery_mode === 'scheduled'
      ? c.sessions.some(s => s.id === row.session?.id && !s.cancelled) : !row.session);
  }
  const audience = course ? data.enrollments.filter(row => admitted(course, row)) : [];
  if (area !== 'inbox' && (!course || !manage && (!released(course) || !audience.some(r => r.user_id === user.id)))) return denied();
  const subject = typeof input?.subject === 'string' ? input.subject.trim() : '';
  const body = typeof input?.body === 'string' ? input.body.trim() : '';
  const entry = {subject, body, hidden:false, author:user.display_name, created_at:new Date(now).toISOString()};
  if (area === 'discussion' && course) {
    const modules = context.lessonsOpen(course) ? courseSections(course).map(({id,title}) => ({id,title})) : [];
    const allowed = (module: unknown) => module === '' || modules.some(m => m.id === module);
    const posts = data.topics.filter(t => t.course === id && allowed(t.module) && (manage || !t.hidden));
    const counts = new Map<number,number>();
    for (const post of posts) if (post.parent) counts.set(post.parent, (counts.get(post.parent) || 0) + 1);
    function view(t: Topic) {
      return {id:t.id, subject:t.subject, body:t.body, created_at:t.created_at, author:t.author, anonymous:t.anonymous,
        hidden:t.hidden, replies:counts.get(t.id) || 0};
    }
    if (input) {
      if (input.action === 'moderate') {
        if (!manage) return denied();
        const post = posts.find(t => t.id === input.id);
        if (!post) return missing();
        if (typeof input.hidden !== 'boolean') return invalid();
        post.hidden = input.hidden;
        return changed(view(post));
      }
      if (!released(course)) return denied();
      const parent = input.action === 'reply' ? posts.find(t => t.id === input.parent && !t.parent && !t.hidden) : null;
      if (input.action === 'reply' && !parent) return missing();
      const module = parent ? parent.module : input.module ?? '';
      if (!body || body.length > 5000 || typeof module !== 'string' || !allowed(module) ||
          (!parent && (input.action !== 'post' || !subject || subject.length > 160))) return invalid();
      const anonymous = input.anonymous === true;
      const post = {...entry, id:(data.topics[0]?.id || 0)+1, course:id, module, parent:parent?.id ?? null,
        anonymous, author:anonymous ? null : entry.author};
      data.topics.unshift(post);
      return changed(view(post), 201);
    }
    const module = query.get('module') || '';
    const thread = posts.find(p => p.id === Number(query.get('thread')) && !p.parent);
    if (query.has('thread') && !thread) return missing();
    if (!allowed(module) || thread && query.has('module') && module !== thread.module) return invalid();
    const rows = posts.filter(p => thread ? p.parent === thread.id : !p.parent && p.module === module);
    return json({manage, modules, thread:thread ? view(thread) : null, ...page(rows.map(view),before)});
  }
  const managing = area === 'announcements' && manage;
  const sessions = managing && course?.delivery_mode === 'scheduled' ? course.sessions.filter(s => !s.cancelled) : [];
  if (input && area === 'announcements' && course) {
    if (!manage || input.email) return denied();
    if (input.action === 'withdraw') {
      const notice = data.announcements.find(n => n.course === id && n.id === input.id);
      if (!notice) return missing();
      notice.hidden = true;
      return changed({id:notice.id, hidden:true});
    }
    if (!released(course)) return denied();
    const request = input.request_id;
    if (input.action !== 'publish' || typeof request !== 'string' || !request || !subject ||
        subject.length > 160 || !body || body.length > 5000) return invalid();
    const session = sessions.find(s => s.id === input.session)?.id ?? null;
    if (input.session != null && !session) return missing();
    const previous = data.announcements.find(n => n.course === id && n.owner === user.id && n.request === request);
    if (previous) {
      if (previous.hidden || previous.subject !== subject || previous.body !== body || previous.session !== session)
        return error('This announcement request changed. Review it and try again.', 409);
      return json({count:previous.recipients.length,queued:0});
    }
    const recipients = audience.filter(row => !session || row.session?.id === session)
      .map(row => ({enrollment:row.id,user:row.user_id,read:false}));
    if (!recipients.length) return error('There are no approved participants in this audience.');
    data.announcements.unshift({...entry, id:(data.announcements[0]?.id || 0)+1, course:id,
      owner:user.id, request, session, recipients});
    return changed({count:recipients.length,queued:0},201);
  }
  const courses = new Map(data.courses.map(c => [c.id,c]));
  const mine = new Map(data.enrollments.filter(r => r.user_id === user.id).map(r => [r.id,r]));
  const notices = [];
  let unread = 0;
  for (const notice of data.announcements) {
    if (area !== 'inbox' && notice.course !== id) continue;
    const c = courses.get(notice.course);
    if (!c) continue;
    let read = true;
    if (!managing) {
      const receipt = notice.recipients.find(r => r.user === user.id);
      const row = receipt && mine.get(receipt.enrollment);
      if (notice.hidden || !released(c) || !receipt || !row || !admitted(c,row) ||
          notice.session && notice.session !== row.session?.id) continue;
      if (input && notice.id === input.id) {
        if (typeof input.read !== 'boolean') return invalid();
        receipt.read = input.read;
        return changed({id:notice.id, read:receipt.read});
      }
      read = receipt.read;
      if (!read) unread++;
      if (read && query.get('unread') === '1' && query.get('summary') !== '1') continue;
    }
    const {id:noticeId, subject, body, author, created_at, hidden} = notice;
    notices.push({id:noticeId, subject, body, author, created_at, hidden, read, course:c.id,
      course_title:c.title, session:c.sessions.find(s => s.id === notice.session)?.title || ''});
  }
  if (input) return missing();
  if (area === 'inbox' && query.get('summary') === '1')
    return json({unread, latest:notices[0]?.id ?? null, total:notices.length});
  return json({...page(notices,before), ...(area === 'inbox' ? {unread} :
    {manage,can_email:false,sessions:sessions.map(({id,title}) => ({id,title}))})});
}
