"""Session-owned completion, including lazy reads and historical enrollment rows."""
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from . import attendance
from .course_sessions import save_session
from .management.commands.run_scheduler import scheduler_tick
from .models import AuditEvent, Course, CourseSession, Enrollment, OutboundEmail, User
from .roster_import import apply_roster
from .services import exam_audience_sets
from .test_notifications import TEST_SETTINGS
from .tests import make_exam


class OnsiteCompletionTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.owner = User.objects.create_user('completion-owner', role='instructor')
        self.learner = User.objects.create_user('completion-learner', email='learner@example.test')
        self.course = Course.objects.create(
            title='Session completion', owner=self.owner, published=True,
            venue='onsite', delivery_mode='scheduled',
        )
        self.session = CourseSession.objects.create(
            course=self.course, title='Ended', location='Room A',
            starts_at=self.now - timedelta(hours=2), ends_at=self.now - timedelta(hours=1),
        )
        self.row = Enrollment.objects.create(course=self.course, user=self.learner, session=self.session)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.base = f'/api/courses/{self.course.pk}/'

    def assert_completion(self, completed=True, at=None):
        self.row.refresh_from_db()
        self.assertEqual(self.row.progress, 100 if completed else 0)
        self.assertTrue(self.row.progress_known)
        self.assertEqual(self.row.completed_at, (at or self.session.ends_at) if completed else None)

    def test_r1_scheduler_completes_ended_unmarked(self):
        with patch('training.management.commands.run_scheduler.call_command'), \
             patch('training.management.commands.run_scheduler.produce_reminders'), \
             patch('training.management.commands.run_scheduler.deliver_queued'), \
             patch('training.management.commands.run_scheduler.scheduled_sync'), \
             patch('django.utils.timezone.now', return_value=self.now):
            scheduler_tick()
        self.assert_completion()

    def test_r1_mine_completes_without_scheduler(self):
        with patch('django.utils.timezone.now', return_value=self.session.ends_at):
            response = self.client.get('/api/courses/mine/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['progress'], 100)
        self.assertEqual(response.data[0]['enrollment']['progress'], 100)
        self.assert_completion()

    def test_r1_filters_and_idempotence_one_update_no_signals(self):
        from unittest.mock import Mock

        from django.db.models.signals import post_save
        receiver = Mock()
        post_save.connect(receiver, sender=Enrollment)
        self.addCleanup(post_save.disconnect, receiver, sender=Enrollment)
        self.row.progress_known = False
        self.row.save(update_fields=['progress_known'])
        receiver.reset_mock()
        with self.assertNumQueries(2):
            self.assertEqual(attendance.complete_ended_sessions(now=self.now), 1)
        self.assert_completion()
        with self.assertNumQueries(1):
            self.assertEqual(attendance.complete_ended_sessions(now=self.now + timedelta(days=1)), 0)
        self.assert_completion()
        receiver.assert_not_called()

    def test_idle_completion_executes_one_select_and_no_update(self):
        for completed in (False, True):
            with self.subTest(completed=completed):
                if completed:
                    attendance.complete_ended_sessions(now=self.now)
                with CaptureQueriesContext(connection) as queries:
                    self.assertEqual(attendance.complete_ended_sessions(
                        now=self.now if completed else self.session.starts_at,
                    ), 0)
                statements = [q['sql'].lstrip().upper() for q in queries]
                self.assertEqual(len(statements), 1)
                self.assertTrue(statements[0].startswith('SELECT'))
                self.assertFalse(any(sql.startswith('UPDATE') for sql in statements))

    def test_r1_nonqualifying_rows_untouched(self):
        for changes in (
            {'status': 'pending'}, {'status': 'rejected'}, {'status': 'removed'},
            {'status': 'cancelled'}, {'session': None}, {'attendance': 'absent'},
        ):
            with self.subTest(changes=changes):
                Enrollment.objects.filter(pk=self.row.pk).update(**changes)
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)
                self.assert_completion(False)
                Enrollment.objects.filter(pk=self.row.pk).update(status='approved', session=self.session, attendance='')
        for changes in ({'cancelled': True}, {'ends_at': self.now + timedelta(hours=1)}):
            with self.subTest(session=changes):
                CourseSession.objects.filter(pk=self.session.pk).update(**changes)
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)
                self.assert_completion(False)
                CourseSession.objects.filter(pk=self.session.pk).update(cancelled=False, ends_at=self.session.ends_at)
        for changes in ({'venue': 'online'}, {'delivery_mode': 'self_paced'}):
            with self.subTest(course=changes):
                Course.objects.filter(pk=self.course.pk).update(**changes)
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)
                self.assert_completion(False)
                Course.objects.filter(pk=self.course.pk).update(venue='onsite', delivery_mode='scheduled')

    def test_r1_present_legacy_rows_complete_but_existing_timestamp_is_preserved(self):
        for manual in ('present', ''):
            with self.subTest(manual=manual):
                Enrollment.objects.filter(pk=self.row.pk).update(
                    attendance=manual, attended_at=self.session.starts_at, progress=0, completed_at=None,
                )
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 1)
                self.assert_completion()
                Enrollment.objects.filter(pk=self.row.pk).update(
                    completed_at=self.session.starts_at, progress_known=False,
                )
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 1)
                self.assert_completion(at=self.session.starts_at)
                self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)

    def mark(self, value, now=None):
        with patch('django.utils.timezone.now', return_value=now or self.now):
            attendance.mark_attendance(self.owner, self.course.pk, self.session.pk,
                                       {'enrollment': self.row.pk, 'attendance': value})

    def test_r2_absent_before_end_stays_incomplete(self):
        self.mark('absent', self.session.starts_at)
        self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)
        self.assert_completion(False)

    def test_r2_absent_revokes_automatic_completion_and_clear_reapplies(self):
        attendance.complete_ended_sessions(now=self.now)
        self.mark('absent')
        self.assert_completion(False)
        self.mark('')
        self.assert_completion()
        self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)

    def test_r2_present_before_or_after_end_keeps_its_timestamp(self):
        early = self.session.starts_at + timedelta(minutes=1)
        self.mark('present', early)
        self.assert_completion(at=early)
        self.assertEqual(attendance.complete_ended_sessions(now=self.now), 0)
        self.assert_completion(at=early)
        self.mark('present')
        self.assert_completion()

    def test_r2_clear_before_end_is_incomplete(self):
        early = self.session.starts_at + timedelta(minutes=1)
        self.mark('present', early)
        self.mark('', early)
        self.assert_completion(False)

    def future_session(self):
        return CourseSession.objects.create(
            course=self.course, title='Next', location='Room B',
            starts_at=self.now + timedelta(days=1), ends_at=self.now + timedelta(days=1, hours=1),
        )

    def apply_roster(self, session, **kwargs):
        return apply_roster(self.owner, self.course, session,
                            [{'person': self.learner, 'outcome': None, 'input': self.learner.username}],
                            notify=False, **kwargs)

    def test_r3_organizer_move_then_new_session_end(self):
        attendance.complete_ended_sessions(now=self.now)
        later = self.future_session()
        result = self.apply_roster(later, move_started=True)
        self.assertEqual(result['counts']['moved'], 1)
        self.assert_completion(False)
        self.row.refresh_from_db()
        self.assertEqual(self.row.session_id, later.pk)
        self.assertEqual(attendance.complete_ended_sessions(now=later.ends_at), 1)
        self.assert_completion(at=later.ends_at)

    def test_r3_learner_switch_from_rescheduled_session(self):
        attendance.complete_ended_sessions(now=self.now)
        save_session(self.owner, self.course.pk, {
            'revision': 0, 'starts_at': self.now + timedelta(hours=2),
            'ends_at': self.now + timedelta(hours=3),
        }, self.session.pk)
        self.assert_completion(False)
        later = self.future_session()
        response = self.client.post(self.base + 'enroll/', {'session': later.pk, 'revision': 0}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assert_completion(False)
        attendance.complete_ended_sessions(now=later.ends_at)
        self.assert_completion(at=later.ends_at)

    def test_r3_session_end_moves_past_future_and_cancellation(self):
        attendance.complete_ended_sessions(now=self.now)
        revised_end = self.now - timedelta(minutes=30)
        save_session(self.owner, self.course.pk, {'revision': 0, 'ends_at': revised_end}, self.session.pk)
        self.assert_completion(at=revised_end)
        save_session(self.owner, self.course.pk, {'revision': 1, 'ends_at': self.now + timedelta(hours=1)}, self.session.pk)
        self.assert_completion(False)
        save_session(self.owner, self.course.pk, {'revision': 2, 'ends_at': revised_end}, self.session.pk)
        self.assert_completion(at=revised_end)
        save_session(self.owner, self.course.pk, {'revision': 3, 'cancelled': True}, self.session.pk)
        self.assert_completion(False)
        save_session(self.owner, self.course.pk, {'revision': 4, 'cancelled': False}, self.session.pk)
        self.assert_completion(at=revised_end)

    def test_r3_present_and_legacy_present_completion_survive_session_edits(self):
        early = self.session.starts_at
        for manual in ('present', ''):
            with self.subTest(manual=manual):
                Enrollment.objects.filter(pk=self.row.pk).update(
                    attendance=manual, attended_at=early, progress=100, completed_at=early,
                )
                save_session(self.owner, self.course.pk, {'revision': self.session.revision,
                    'ends_at': self.now + timedelta(hours=1), 'cancelled': True}, self.session.pk)
                self.session.refresh_from_db()
                self.assert_completion(at=early)

    def test_r3_removed_completion_survives_session_edits(self):
        attendance.complete_ended_sessions(now=self.now)
        Enrollment.objects.filter(pk=self.row.pk).update(status='removed')
        save_session(self.owner, self.course.pk, {'revision': 0, 'cancelled': True}, self.session.pk)
        self.assert_completion()

    def test_removal_before_scheduler_preserves_the_earned_completion(self):
        self.client.force_authenticate(self.owner)
        response = self.client.post(self.base + f'enrollments/{self.row.pk}/review/',
            {'revision': 0, 'decision': 'removed', 'note': 'Remove access'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'removed')
        self.assert_completion()

    def test_r3_online_completion_survives_session_edits(self):
        Course.objects.filter(pk=self.course.pk).update(venue='online')
        Enrollment.objects.filter(pk=self.row.pk).update(progress=100, completed_at=self.session.ends_at)
        save_session(self.owner, self.course.pk, {'revision': 0, 'cancelled': True}, self.session.pk)
        self.assert_completion()

    def test_r3_reregistration_clears_marks_and_completion_for_new_session(self):
        later = self.future_session()
        for present in (False, True):
            with self.subTest(present=present):
                Enrollment.objects.filter(pk=self.row.pk).update(
                    session=self.session, status='cancelled', attendance='present' if present else '',
                    progress=100, completed_at=self.session.ends_at,
                )
                self.row.refresh_from_db()
                response = self.client.post(self.base + 'enroll/',
                    {'session': later.pk, 'revision': self.row.revision}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assert_completion(False)
                self.assertEqual(self.row.attendance, '')
                self.assertIsNone(self.row.attended_at)
                self.assertIsNone(self.row.attendance_marked_at)
                self.assertIsNone(self.row.attendance_marked_by_id)

    def test_r3_reregistering_same_session_preserves_existing_history(self):
        Enrollment.objects.filter(pk=self.row.pk).update(status='cancelled', progress=100,
                                                         completed_at=self.session.ends_at)
        save_session(self.owner, self.course.pk, {
            'revision': 0, 'starts_at': self.now + timedelta(hours=2),
            'ends_at': self.now + timedelta(hours=3),
        }, self.session.pk)
        # No session change: retain existing history, just as before automatic completion.
        self.assert_completion()
        response = self.client.post(self.base + 'enroll/',
            {'session': self.session.pk, 'revision': 0}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assert_completion()

    def test_r3_roster_reregistration_clears_present_and_audits_previous_evidence(self):
        self.mark('present')
        Enrollment.objects.filter(pk=self.row.pk).update(status='cancelled', attended_at=self.session.starts_at)
        later = self.future_session()
        self.apply_roster(later)
        self.assert_completion(False)
        self.assertEqual(self.row.session_id, later.pk)
        self.assertEqual(self.row.attendance, '')
        self.assertIsNone(self.row.attended_at)
        self.assertIsNone(self.row.attendance_marked_at)
        self.assertIsNone(self.row.attendance_marked_by_id)
        event = AuditEvent.objects.get(action='enrollment.roster_added')
        self.assertEqual(event.detail['previous_attendance'], 'present')
        self.assertEqual(event.detail['previous_attended_at'], self.session.starts_at.isoformat())
        self.assertEqual(event.detail['previous_progress'], 100)
        self.assertEqual(event.detail['previous_completed_at'], self.session.ends_at.isoformat())

    def test_r3_import_old_rows_completes_and_dry_run_does_not_write(self):
        Enrollment.objects.filter(pk=self.row.pk).delete()
        self.apply_roster(self.session, dry_run=True)
        self.assertFalse(Enrollment.objects.exists())
        self.apply_roster(self.session)
        self.row = Enrollment.objects.get(user=self.learner, course=self.course)
        self.assert_completion()

    @override_settings(**TEST_SETTINGS)
    def test_r4_old_rows_have_no_side_records_or_past_reminders(self):
        from .models import CourseAssessment, ReminderBatch
        old_end = self.now - timedelta(days=30)
        CourseSession.objects.filter(pk=self.session.pk).update(
            starts_at=old_end - timedelta(hours=1), ends_at=old_end, reminders_seen_at=old_end,
        )
        Course.objects.filter(pk=self.course.pk).update(reminders=True)
        exam = make_exam(self.owner)
        link = CourseAssessment.objects.create(course=self.course, exam=exam, release='after_session')
        CourseAssessment.objects.filter(pk=link.pk).update(created_at=old_end - timedelta(hours=1))
        before = (AuditEvent.objects.count(), OutboundEmail.objects.count(), ReminderBatch.objects.count())
        attendance.complete_ended_sessions(now=self.now)
        self.assert_completion(at=old_end)
        self.assertEqual((AuditEvent.objects.count(), OutboundEmail.objects.count(), ReminderBatch.objects.count()), before)
        self.assertEqual(len(mail.outbox), 0)
        with patch('training.management.commands.run_scheduler.call_command'), \
             patch('training.management.commands.run_scheduler.scheduled_sync'):
            scheduler_tick()
        self.assertEqual((AuditEvent.objects.count(), OutboundEmail.objects.count(), ReminderBatch.objects.count()), before)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(**TEST_SETTINGS)
    def test_scheduler_completes_and_sends_quiz_ready_once_to_non_absent_participants(self):
        from .models import CourseAssessment
        Course.objects.filter(pk=self.course.pk).update(reminders=True)
        exam = make_exam(self.owner)
        exam.audience = 'course'
        exam.save(update_fields=['audience'])
        CourseAssessment.objects.create(course=self.course, exam=exam, release='after_session', allow_before_session_end=False)
        present_user = User.objects.create_user('present-completion', email='present@example.test')
        absent_user = User.objects.create_user('absent-completion', email='absent@example.test')
        present = Enrollment.objects.create(course=self.course, user=present_user, session=self.session)
        absent = Enrollment.objects.create(course=self.course, user=absent_user, session=self.session)
        with patch('django.utils.timezone.now', return_value=self.session.starts_at):
            for row, mark in ((present, 'present'), (absent, 'absent')):
                attendance.mark_attendance(self.owner, self.course.pk, self.session.pk,
                                           {'enrollment': row.pk, 'attendance': mark})
        with patch('training.management.commands.run_scheduler.call_command'), \
             patch('training.management.commands.run_scheduler.scheduled_sync'):
            scheduler_tick()
            self.assert_completion()
            present.refresh_from_db()
            absent.refresh_from_db()
            self.assertEqual((present.progress, present.completed_at), (100, self.session.starts_at))
            self.assertEqual((absent.progress, absent.completed_at), (0, None))
            self.assertCountEqual(list(OutboundEmail.objects.values_list('recipient_user_id', 'kind', 'status')),
                                  [(self.learner.pk, 'quiz_ready', 'sent'), (present_user.pk, 'quiz_ready', 'sent')])
            self.assertCountEqual([message.to for message in mail.outbox],
                                  [[self.learner.email], [present_user.email]])
            scheduler_tick()
        self.assertEqual(OutboundEmail.objects.count(), 2)
        self.assertEqual(len(mail.outbox), 2)

    def test_payload_effective_attendance_and_scoped_lazy_reads(self):
        other = User.objects.create_user('other-completion')
        other_row = Enrollment.objects.create(course=self.course, user=other, session=self.session)
        for manual, attended, expected in (('', None, ''), ('present', None, 'present'),
                                         ('', self.now, 'present'), ('absent', self.now, 'absent')):
            Enrollment.objects.filter(pk=self.row.pk).update(attendance=manual, attended_at=attended)
            for path in ('/api/courses/', '/api/courses/mine/', self.base):
                with self.subTest(mark=manual, evidence=attended, path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200)
                    payload = response.data if path == self.base else response.data[0]
                    self.assertEqual(payload['enrollment']['attendance'], expected)
        other_row.refresh_from_db()
        self.assertEqual(other_row.progress, 0)

    def test_each_learner_read_path_refreshes_completion(self):
        for path in ('/api/courses/', self.base, '/api/assignments/', '/api/results/', '/api/exams/'):
            with self.subTest(path=path):
                Enrollment.objects.filter(pk=self.row.pk).update(progress=0, completed_at=None)
                if path == '/api/assignments/':
                    from .models import LearningAssignment
                    LearningAssignment.objects.get_or_create(course=self.course, user=self.learner, created_by=self.owner)
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.data)
                self.assert_completion()

    def test_exam_release_remains_in_step_with_completion(self):
        from .models import CourseAssessment
        exam = make_exam(self.owner)
        exam.audience = 'course'
        exam.save(update_fields=['audience'])
        CourseAssessment.objects.create(course=self.course, exam=exam, release='after_session', allow_before_session_end=False)
        self.assertIn(exam.pk, exam_audience_sets(self.learner)['participation'])
        self.assert_completion()
        self.mark('absent')
        self.assertNotIn(exam.pk, exam_audience_sets(self.learner)['participation'])
        self.assert_completion(False)

    def test_organizer_roster_overview_and_exports_refresh_course_rows(self):
        self.client.force_authenticate(self.owner)
        other = User.objects.create_user('roster-other')
        other_row = Enrollment.objects.create(course=self.course, user=other, session=self.session)
        for path in (self.base + 'enrollments/?status=all',
                     self.base + f'sessions/{self.session.pk}/attendance/',
                     self.base + f'sessions/{self.session.pk}/export/?kind=attendance',
                     self.base + 'training/', '/api/dashboard/'):
            with self.subTest(path=path):
                Enrollment.objects.filter(course=self.course).update(progress=0, completed_at=None)
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assert_completion()
                other_row.refresh_from_db()
                self.assertEqual(other_row.progress, 100)

    def test_course_payload_and_roster_only_update_when_completion_qualifies(self):
        for user, path in ((self.learner, '/api/courses/mine/'),
                           (self.owner, self.base + 'enrollments/?status=all')):
            with self.subTest(path=path):
                self.client.force_authenticate(user)
                Enrollment.objects.filter(pk=self.row.pk).update(progress=0, completed_at=None)
                counts = []
                for qualifies in (True, False):
                    with CaptureQueriesContext(connection) as queries:
                        self.assertEqual(self.client.get(path).status_code, 200)
                    statements = [q['sql'].lstrip() for q in queries]
                    checks = [sql for sql in statements if sql.startswith('SELECT 1 AS')
                              and '"training_enrollment"."progress_known"' in sql]
                    self.assertEqual(len(checks), 1)
                    self.assertEqual(sum(sql.startswith('UPDATE') for sql in statements), int(qualifies))
                    counts.append(len(statements))
                self.assertEqual(counts[0], counts[1] + 1)
