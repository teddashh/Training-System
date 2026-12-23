import type { DemoData } from './data.ts';

// Removing a draft must also clear ID-indexed state before the next allocation.
export function removeTraining(d: DemoData, kind: 'course' | 'exam', id: number) {
  d.assignments = d.assignments.filter(a => a.kind !== kind || a.target_id !== id);
  if (kind === 'course') {
    d.courses = d.courses.filter(c => c.id !== id);
    d.enrollments = d.enrollments.filter(r => r.course !== id);
    d.announcements = d.announcements.filter(r => r.course !== id);
    d.topics = d.topics.filter(r => r.course !== id);
    d.trainingLinks = d.trainingLinks.filter(r => r.course !== id);
    d.materials = d.materials.filter(r => r.course !== id);
    d.scormActivity = d.scormActivity.filter(r => r.course !== id);
    d.earlyQuizzes = d.earlyQuizzes.filter(pair => !pair.startsWith(id + ':'));
    for (const paper of d.exams) {
      paper.courses = paper.courses.filter(course => course !== id);
      paper.course_links = paper.course_links.filter(course => course.id !== id);
    }
    for (const installed of Object.values(d.starters))
      for (const key of Object.keys(installed)) if (installed[key] === id) delete installed[key];
    const ids = new Set(d.lessons[id]?.map(row => row.id));
    for (const key of Object.keys(d.lessonStudies))
      if (ids.has(Number(key.split('/')[0]))) delete d.lessonStudies[key];
    delete d.lessons[id];
    delete d.registrationKeys[id];
    delete d.sectionDates[id];
    delete d.gradePolicies[id];
    delete d.teams[id];
  } else {
    d.exams = d.exams.filter(exam => exam.id !== id);
    d.previews = d.previews.filter(p => p.exam_id !== id);
    d.regrades = d.regrades.filter(r => r.exam !== id);
    d.earlyQuizzes = d.earlyQuizzes.filter(pair => !pair.endsWith(':' + id));
    d.generalInvitations = d.generalInvitations.filter(link => link.exam !== id);
    for (const row of Object.values(d.lessons).flat()) if (row.exam === id) row.exam = null;
    for (const grade of Object.values(d.gradePolicies)) {
      if (grade.policy?.exams.some(exam => exam.id === id)) {
        grade.policy = null;
        grade.revision++;
      }
    }
    for (const key of Object.keys(d.budgets)) if (key.startsWith(id + '/')) delete d.budgets[key];
    delete d.practice[id];
  }
}
