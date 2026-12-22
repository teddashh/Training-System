"""Atomic creation, enrollment and removal from current and Yaksh participant CSV."""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import AuditEvent, Course, CourseSession, Enrollment, OutboundEmail, User


class ParticipantImportTests(TestCase):
    header = 'FirstName,Lastname,email,username,password,institute,department,roll_no,remove\n'
    first = 'Mei,Lin,mei@example.test,,,Office,QA,QA001,false\n'
    second = 'Bea,Tan,bea@example.test,,,Office,QA,,true\n'

    def setUp(self):
        self.admin = User.objects.create_user('manager', role='admin')
        self.learner = User.objects.create_user('existing', email='bea@example.test', display_name='Saved Name')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.course = Course.objects.create(owner=self.admin, title='Safety', published=True)

    def submit(self, text, **options):
        return self.client.post('/api/users/import/', {'csv': text, 'course': self.course.pk, **options}, format='json')

    def scheduled(self):
        self.course.delivery_mode = 'scheduled'
        self.course.save()
        return CourseSession.objects.create(course=self.course, starts_at=timezone.now()+timedelta(hours=2),
                                             ends_at=timezone.now()+timedelta(hours=4), capacity=1)

    def test_preview_apply_and_replay_mixed_native_rows_keep_identity_and_history(self):
        previous = Enrollment.objects.create(course=self.course, user=self.learner, progress=86)
        content = self.header + self.first + self.second
        result = self.submit(content)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data['changes'], {'created': 1, 'enrolled': 1, 'removed': 1, 'unchanged': 0, 'notified': 0})
        self.assertEqual(User.objects.count(), 2)
        previous.refresh_from_db()
        self.assertEqual(previous.status, 'approved')
        self.assertFalse(AuditEvent.objects.exists())
        result = self.submit(content, apply=True)
        self.assertTrue(result.data['applied'])
        added = User.objects.get(username='mei@example.test')
        self.assertFalse(added.has_usable_password())
        self.assertEqual((added.display_name, added.employee_id, added.department), ('Mei Lin', 'QA001', 'Office / QA'))
        self.assertTrue(Enrollment.objects.filter(course=self.course, user=added, status='approved').exists())
        previous.refresh_from_db()
        self.assertEqual((previous.status, previous.progress), ('removed', 86))
        self.assertEqual(previous.user.display_name, 'Saved Name')
        self.assertFalse(OutboundEmail.objects.exists())
        result = self.submit(content, apply=True, notify=True)
        self.assertEqual(result.data['changes']['unchanged'], 2)
        self.assertEqual(AuditEvent.objects.filter(action='user.imported').count(), 1)
        self.assertFalse(OutboundEmail.objects.exists())

    def test_scheduled_swaps_consume_released_seats_before_additions(self):
        session = self.scheduled()
        previous = Enrollment.objects.create(course=self.course, user=self.learner, session=session, status='pending')
        failed = self.submit(self.header + self.first, apply=True, session=session.pk, notify=True)
        self.assertEqual(failed.status_code, 200)
        self.assertFalse(failed.data['valid'])
        self.assertFalse(User.objects.filter(email='mei@example.test').exists())
        result = self.submit(self.header + self.first + self.second, apply=True, session=session.pk)
        self.assertTrue(result.data['applied'])
        previous.refresh_from_db()
        self.assertEqual(previous.status, 'removed')
        self.assertTrue(Enrollment.objects.filter(user__email='mei@example.test', session=session, status='approved').exists())

    def test_an_old_detached_record_cannot_consume_an_unavailable_seat(self):
        session = self.scheduled()
        other = User.objects.create_user('another')
        Enrollment.objects.create(course=self.course, session=session, user=other)
        previous = Enrollment.objects.create(course=self.course, user=self.learner, status='pending')
        response = self.submit('username\nexisting\n', apply=True, session=session.pk)
        self.assertFalse(response.data['valid'])
        previous.refresh_from_db()
        self.assertIsNone(previous.session_id)
        self.assertEqual(previous.status, 'pending')

    def test_wrong_sessions_and_unavailable_targets_are_never_silently_accepted(self):
        session = self.scheduled()
        self.assertEqual(self.submit(self.header + self.first, apply=True).status_code, 400)
        session.cancelled = True
        session.save()
        self.assertEqual(self.submit(self.header + self.first, apply=True, session=session.pk).status_code, 400)
        other = User.objects.create_user('organizer', role='instructor')
        self.client.force_authenticate(other)
        self.assertEqual(self.submit(self.header + self.first, apply=True).status_code, 403)
        self.assertFalse(User.objects.filter(email='mei@example.test').exists())

    def test_ambiguous_missing_or_sensitive_input_rolls_back_every_change(self):
        for text in [
            self.header + self.first + self.second.replace('bea@', 'nobody@'),
            self.header + self.first + self.second.replace('true', 'sometimes'),
            self.header + self.first + self.first,
            self.header + self.first.replace(',,,Office', ',,forbidden,Office'),
            'username,email,remove\nexisting,someone@example.test,true\n',
            'username,email,remove\nother,bea@example.test,false\n',
        ]:
            result = self.submit(text, apply=True)
            self.assertEqual(result.status_code, 200)
            self.assertFalse(result.data['valid'])
            self.assertNotIn('forbidden', str(result.data))
            self.assertFalse(Enrollment.objects.exists())
            self.assertFalse(AuditEvent.objects.exists())
            self.assertEqual(User.objects.count(), 2)

    @patch('training.notifications.enrollment_notification', return_value=True)
    def test_notifications_only_when_requested_on_applied_released_changes(self, notify):
        source = 'username,remove\nexisting,false\n'
        self.assertTrue(self.submit(source, notify=True).data['valid'])
        notify.assert_not_called()
        result = self.submit(source, apply=True, notify=True)
        self.assertEqual(result.data['changes']['notified'], 1)
        notify.assert_called_once()
        self.course.published = False
        self.course.save()
        self.assertTrue(self.submit(source.replace('false', 'true'), apply=True, notify=True).data['applied'])
        notify.assert_called_once()

    def test_admin_csv_cannot_bypass_prerequisite_or_confuse_sessions(self):
        self.course.prerequisite = Course.objects.create(owner=self.admin, title='Basics')
        self.course.save()
        result = self.submit('username\nexisting\nnew-account\n', apply=True)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(len(result.data['errors']), 2)
        self.assertFalse(User.objects.filter(username='new-account').exists())
        self.assertFalse(Enrollment.objects.exists())
