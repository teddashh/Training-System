import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { courseProgressLabels } from './courseProgress.ts';

test('a personal course card calls a course started only for measured progress between 0 and 100', () => {
  const cases: [Parameters<typeof courseProgressLabels>[0], string, string][] = [
    [{ progress: 0 }, 'Not started', 'Open'],
    [{ progress: 1 }, 'In progress', 'Continue'],
    [{ progress: 99, progress_known: true }, 'In progress', 'Continue'],
    [{ progress: 100 }, 'Not started', 'Open'],
    [{ progress: null }, 'Not started', 'Open'],
    [{ progress: 50, progress_known: false }, 'Not started', 'Open'],
    [{ progress: null, progress_known: false }, 'Not started', 'Open'],
  ];
  for (const [course, status, action] of cases)
    assert.deepEqual(courseProgressLabels(course), { status, action }, JSON.stringify(course));
});

test('only an explicit absence after the own session ends prevents completion', async () => {
  const { endedAbsent } = await import('./courseProgress.ts');
  const row = {enrollment: {attendance: 'absent', session: {ends_at: new Date(2000).toISOString()}}} as import('./types').Course;
  assert.equal(endedAbsent(row, 1999), false);
  assert.equal(endedAbsent(row, 2000), true);
  row.enrollment!.attendance = '';
  assert.equal(endedAbsent(row, 3000), false);
  delete row.enrollment!.attendance;
  assert.equal(endedAbsent(row, 3000), false);
  assert.equal(endedAbsent({enrollment: null}, 3000), false);
});
