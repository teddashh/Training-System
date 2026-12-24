import { addFinals, createData, type DemoData } from './data.ts';
export const storageKey = 'training-demo-state';
type Storage = Pick<globalThis.Storage, 'getItem' | 'setItem' | 'removeItem'>;
export function createState(storage?: Storage, now = Date.now()) {
  let data = createData(now);
  let volatile = !storage;
  try {
    const saved = JSON.parse(storage?.getItem(storageKey) || 'null') as DemoData | null;
    if (saved?.version === data.version && Array.isArray(saved.users) && Array.isArray(saved.attempts) && Array.isArray(saved.generalInvitations) && Array.isArray(saved.earlyQuizzes)
      && new Date(saved.createdAt).toDateString() === new Date(now).toDateString()) {
      if (!Array.isArray(saved.questionBank)) saved.questionBank = data.questionBank;
      saved.lessons ??= {};
      saved.lessonStudies ??= {};
      saved.teams ??= {};
      const scheduler = saved.users.find(u => u.id === 2 && u.role === 'training_scheduler');
      if (scheduler) scheduler.access = data.users[1].access;
      saved.practice ??= {};
      saved.topics ??= [];
      saved.announcements ??= [];
      saved.budgets ??= {};
      if (!saved.showcaseVersion) {
        // An existing tab can already have authored courses at ID 9 and beyond.
        let next = Math.max(8, ...saved.courses.map(c => c.id));
        for (const course of data.courses.filter(c => c.package)) {
          if (course.id === 4) {
            const existing = saved.courses.find(c => c.package?.id === course.package?.id);
            if (existing) existing.package = course.package;
          } else saved.courses.push({...course, id: ++next});
        }
      }
      if (saved.showcaseVersion !== data.showcaseVersion) {
        addFinals(saved.courses,saved.exams,data.exams[0]);
        saved.showcaseVersion = data.showcaseVersion;
      }
      data = saved;
    } else if (saved) {
      storage?.removeItem(storageKey);
    }
  } catch { volatile = true; }
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
  const save = () => {
    if (storage) {
      try { storage.setItem(storageKey, JSON.stringify(data)); volatile = false; }
      catch { volatile = true; }
    }
    listeners.forEach(listener => listener());
  };
  // Only the current launch for the signed-in demo user can recover in-memory LMS values.
  function launchContext(packageId: string, nonce: string) {
    const course = data.courses.find(c => c.package?.id === packageId);
    if (!course || !nonce) return;
    const active = data.scormActivity.find(a => a.course === course.id && a.user === data.userId);
    if (active?.nonce !== nonce) return;
    return {
      'cmi.launch_data': course.caseSourceId ?? packageId,
      'cmi.entry': active.suspend ? 'resume' : 'ab-initio',
      'cmi.suspend_data': active.suspend,
      ...(active.feedback ? {'cmi.comments_from_lms.0.comment': active.feedback} : {}),
    };
  }
  return { subscribe, launchContext, review: undefined as {course:number;lesson:string} | undefined, get volatile() { return volatile; }, get data() { return data; }, save, reset() { data = createData(); save(); }, switchView(view: DemoData['view']) { data.learnerViewUser = null; data.view = view; data.userId = view === 'admin' ? 1 : view === 'teacher' ? 2 : 3; save(); } };
}
export type DemoState = ReturnType<typeof createState>;
