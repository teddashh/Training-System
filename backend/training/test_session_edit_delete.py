from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from . import notifications
from .models import AuditEvent, Course, CourseSession, Enrollment, OutboundEmail, User


@override_settings(DEBUG=True, EMAIL_NOTIFICATIONS_ENABLED=True,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   DEFAULT_FROM_EMAIL='training@example.test')
class SessionEditDeleteTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('session-editor', role='training_scheduler')
        self.learner = User.objects.create_user('session-attendee', email='attendee@example.test')
        self.course = Course.objects.create(owner=self.owner, title='Session corrections',
                                            published=True, delivery_mode='scheduled', venue='onsite')
        self.now = timezone.now()
        self.session = CourseSession.objects.create(course=self.course, title='Original session',
            location='Original room', starts_at=self.now + timedelta(days=2),
            ends_at=self.now + timedelta(days=2, hours=1), capacity=10)
        self.root = f'/api/courses/{self.course.pk}/'
        self.url = self.root + f'sessions/{self.session.pk}/'
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def edit(self, **data):
        return self.client.patch(self.url, {'revision': self.session.revision, **data}, format='json')

    def registration(self, user=None, **data):
        return Enrollment.objects.create(course=self.course, session=self.session,
                                         user=user or self.learner, **data)

    def test_title_location_times_and_options_can_change_in_every_session_state(self):
        for state in ('unpublished', 'in_progress', 'ended', 'cancelled', 'self_paced'):
            with self.subTest(state=state):
                self.course.published = state != 'unpublished'
                self.course.delivery_mode = 'self_paced' if state == 'self_paced' else 'scheduled'
                self.course.save()
                start = self.now + timedelta(days=-2 if state == 'ended' else 2)
                if state == 'in_progress':
                    start = self.now - timedelta(minutes=30)
                self.session.starts_at = start
                self.session.ends_at = start + timedelta(hours=1)
                self.session.cancelled = state == 'cancelled'
                self.session.registration_opens_at = self.session.registration_closes_at = None
                self.session.save()
                updated_start = start + timedelta(minutes=5)
                response = self.edit(title=f'Corrected {state}', location='Corrected room',
                    meeting_url='https://meeting.example.test/corrected', capacity=20,
                    starts_at=updated_start.isoformat(), ends_at=(updated_start + timedelta(hours=2)).isoformat(),
                    registration_opens_at=(start - timedelta(days=1)).isoformat(),
                    registration_closes_at=start.isoformat())
                self.assertEqual(response.status_code, 200, response.data)
                self.session.refresh_from_db()
                self.assertEqual(self.session.title, f'Corrected {state}')
                self.assertEqual(self.session.location, 'Corrected room')
                self.assertEqual(self.session.starts_at, updated_start)
                self.assertEqual(self.session.ends_at, updated_start + timedelta(hours=2))
                self.assertEqual(self.session.cancelled, state == 'cancelled')
                self.assertEqual(self.session.capacity, 20)
                self.assertEqual(self.session.meeting_url, 'https://meeting.example.test/corrected')

    def test_creation_still_requires_a_published_scheduled_course(self):
        for published, mode in ((False, 'scheduled'), (True, 'self_paced')):
            self.course.published, self.course.delivery_mode = published, mode
            self.course.save()
            response = self.client.post(self.root + 'sessions/', {'title': 'New', 'location': 'Room',
                'starts_at': self.session.starts_at.isoformat(), 'ends_at': self.session.ends_at.isoformat()}, format='json')
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.course.sessions.count(), 1)

    def test_update_preserves_validation_and_revision_conflicts(self):
        self.registration()
        other = User.objects.create_user('reserved-seat')
        self.registration(other, status='pending')
        for data in ({'location': ''}, {'ends_at': self.session.starts_at.isoformat()},
                     {'registration_closes_at': self.session.ends_at.isoformat()},
                     {'registration_opens_at': self.session.starts_at.isoformat()},
                     {'capacity': 1}, {'capacity': 0}, {'capacity': 10001},
                     {'meeting_url': 'http://meeting.example.test'}, {'title': ''}):
            with self.subTest(data=data):
                self.assertEqual(self.edit(**data).status_code, 400)
        self.assertEqual(self.edit(revision=99, location='Another room').status_code, 409)
        self.session.refresh_from_db()
        self.assertEqual(self.session.revision, 0)

    def test_past_corrections_do_not_queue_change_or_reschedule_mail(self):
        self.session.starts_at = self.now - timedelta(days=2)
        self.session.ends_at = self.session.starts_at + timedelta(hours=1)
        self.session.save()
        row = self.registration(attendance='present', attended_at=self.session.starts_at,
                                completed_at=self.session.ends_at)
        for data in ({'title': 'Corrected past title', 'location': 'Corrected past room'},
                     {'starts_at': (self.session.starts_at - timedelta(hours=1)).isoformat(),
                      'ends_at': (self.session.ends_at - timedelta(minutes=30)).isoformat()}):
            response = self.edit(**data)
            self.assertEqual(response.status_code, 200, response.data)
            self.session.refresh_from_db()
        self.assertFalse(OutboundEmail.objects.exists())
        row.refresh_from_db()
        self.assertEqual(row.attendance, 'present')
        self.assertEqual(row.attended_at, self.now - timedelta(days=2))

    def test_future_move_and_reschedule_still_queue_mail(self):
        self.registration()
        self.assertEqual(self.edit(location='New room').status_code, 200)
        self.session.refresh_from_db()
        self.assertEqual(OutboundEmail.objects.filter(kind='session_rescheduled').count(), 1)
        self.assertEqual(self.edit(ends_at=(self.session.ends_at + timedelta(hours=1)).isoformat()).status_code, 200)
        self.assertEqual(OutboundEmail.objects.filter(kind='session_rescheduled').count(), 2)

    def test_past_session_moved_to_future_still_queues_mail(self):
        self.session.starts_at = self.now - timedelta(days=2)
        self.session.ends_at = self.now - timedelta(days=1)
        self.session.save()
        self.registration()
        response = self.edit(starts_at=(self.now + timedelta(days=2)).isoformat(),
                             ends_at=(self.now + timedelta(days=3)).isoformat())
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(OutboundEmail.objects.filter(kind='session_rescheduled').count(), 1)

    def test_changed_end_time_still_reconciles_automatic_completion(self):
        row = self.registration()
        response = self.edit(starts_at=(self.now - timedelta(hours=2)).isoformat(),
                             ends_at=(self.now - timedelta(hours=1)).isoformat())
        self.assertEqual(response.status_code, 200, response.data)
        row.refresh_from_db()
        self.assertEqual(row.completed_at, self.now - timedelta(hours=1))
        self.session.refresh_from_db()
        self.assertEqual(self.edit(ends_at=(self.now + timedelta(hours=1)).isoformat()).status_code, 200)
        row.refresh_from_db()
        self.assertIsNone(row.completed_at)
        self.assertEqual(row.progress, 0)

    def test_delete_requires_cancellation(self):
        response = self.client.delete(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(str(response.data[0]), 'Cancel the session before deleting it.')
        self.assertTrue(CourseSession.objects.filter(pk=self.session.pk).exists())

    def test_delete_refuses_each_kind_of_attendance_evidence_in_every_status(self):
        self.session.cancelled = True
        self.session.save()
        row = self.registration()
        for status in ('approved', 'pending', 'cancelled', 'rejected', 'removed'):
            for evidence in ({'attendance': 'present'}, {'attendance': 'absent'},
                             {'attended_at': self.now}, {'completed_at': self.now}):
                with self.subTest(status=status, evidence=evidence):
                    Enrollment.objects.filter(pk=row.pk).update(status=status, attendance='',
                        attended_at=None, completed_at=None)
                    Enrollment.objects.filter(pk=row.pk).update(**evidence)
                    response = self.client.delete(self.url)
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(str(response.data[0]), 'This session has attendance records and cannot be deleted.')
                    row.refresh_from_db()
                    self.assertEqual(row.session_id, self.session.pk)
                    self.assertEqual(row.revision, 0)
        self.assertFalse(AuditEvent.objects.filter(action='course.session_deleted').exists())

    def test_only_course_managers_can_edit_or_delete(self):
        self.session.cancelled = True
        self.session.save()
        outsider = User.objects.create_user('other-session-manager', role='training_scheduler')
        for user in (self.learner, outsider):
            self.client.force_authenticate(user)
            self.assertEqual(self.edit(location='Forbidden').status_code, 403)
            self.assertEqual(self.client.delete(self.url).status_code, 403)

    def test_cancel_then_delete_preserves_queued_cancellation_notices(self):
        approved = self.registration(revision=3)
        pending_user = User.objects.create_user('pending-attendee', email='pending@example.test')
        pending = self.registration(pending_user, status='pending', revision=4)
        registered = OutboundEmail.objects.create(kind='registered', to_email=self.learner.email,
            context={'course_id': self.course.pk, 'session_id': self.session.pk, 'enrollment_id': approved.pk})
        response = self.edit(cancelled=True)
        self.assertEqual(response.status_code, 200, response.data)
        notices = list(OutboundEmail.objects.filter(kind='session_cancelled', context__session_id=self.session.pk))
        self.assertEqual(len(notices), 2)
        self.assertEqual({mail.context['enrollment_id'] for mail in notices}, {approved.pk, pending.pk})
        rendered = {mail.pk: (mail.subject, mail.body_text, mail.body_html) for mail in notices}
        count = OutboundEmail.objects.count()

        self.assertEqual(self.client.delete(self.url).status_code, 204)
        for mail in notices:
            mail.refresh_from_db()
            self.assertEqual(mail.status, 'queued')
            self.assertNotIn('enrollment_id', mail.context)
            self.assertEqual(mail.context, {'course_id': self.course.pk, 'session_id': self.session.pk})
            self.assertEqual(notifications.stale_reason(mail), '')
            self.assertEqual((mail.subject, mail.body_text, mail.body_html), rendered[mail.pk])
        registered.refresh_from_db()
        self.assertEqual(registered.status, 'cancelled')
        self.assertEqual(registered.last_error, 'Session deleted before delivery.')
        self.assertEqual(OutboundEmail.objects.count(), count)
        self.assertFalse(CourseSession.objects.filter(pk=self.session.pk).exists())
        for row, revision in ((approved, 4), (pending, 5)):
            row.refresh_from_db()
            self.assertIsNone(row.session_id)
            self.assertEqual(row.status, 'cancelled')
            self.assertEqual(row.revision, revision)

    def test_failed_cancellation_notice_can_be_retried_after_delete(self):
        row = self.registration()
        self.assertEqual(self.edit(cancelled=True).status_code, 200)
        notice = OutboundEmail.objects.get(kind='session_cancelled', context__session_id=self.session.pk)
        rendered = (notice.subject, notice.body_text, notice.body_html)
        notice.status, notice.last_error, notice.attempts = 'failed', 'Synthetic delivery failure.', 3
        notice.expires_at = self.now - timedelta(days=1)
        notice.save(update_fields=['status', 'last_error', 'attempts', 'expires_at'])
        other_failed = OutboundEmail.objects.create(kind='registered', status='failed',
            to_email=self.learner.email, context={'session_id': self.session.pk, 'enrollment_id': row.pk})
        count = OutboundEmail.objects.count()

        self.assertEqual(self.client.delete(self.url).status_code, 204)
        notice.refresh_from_db()
        self.assertEqual(notice.status, 'failed')
        self.assertEqual(notice.last_error, 'Synthetic delivery failure.')
        self.assertNotIn('enrollment_id', notice.context)
        self.assertEqual((notice.subject, notice.body_text, notice.body_html), rendered)
        other_failed.refresh_from_db()
        self.assertEqual(other_failed.status, 'failed')
        self.assertEqual(other_failed.context['enrollment_id'], row.pk)

        admin = User.objects.create_user('session-mail-admin', role='admin')
        self.client.force_authenticate(admin)
        response = self.client.post(f'/api/email/{notice.pk}/retry/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        notice.refresh_from_db()
        self.assertEqual(notice.status, 'queued')
        self.assertEqual(notice.last_error, '')
        self.assertEqual(notice.attempts, 3)
        self.assertGreaterEqual(notice.next_attempt_at, self.now)
        self.assertGreater(notice.expires_at, self.now + timedelta(days=6))
        self.assertEqual(notifications.stale_reason(notice), '')
        self.assertEqual(OutboundEmail.objects.count(), count)

    @override_settings(INTERFACE_LANGUAGES=['es'], LANGUAGE_CODE='es', LANGUAGES=[('es', 'Spanish')])
    def test_delete_stores_english_mail_cancellation_reason_for_spanish_request(self):
        self.session.cancelled = True
        self.session.save()
        row = self.registration()
        mail = OutboundEmail.objects.create(kind='registered', to_email=self.learner.email,
            context={'course_id': self.course.pk, 'session_id': self.session.pk, 'enrollment_id': row.pk})
        self.assertEqual(self.client.delete(self.url, HTTP_ACCEPT_LANGUAGE='es').status_code, 204)
        mail.refresh_from_db()
        self.assertEqual(mail.status, 'cancelled')
        self.assertEqual(mail.last_error, 'Session deleted before delivery.')

    def test_delete_refuses_online_content_progress_without_attendance(self):
        self.course.venue = 'online'
        self.course.save()
        self.session.cancelled = True
        self.session.save()
        row = self.registration(progress=50, revision=3)
        pending_user = User.objects.create_user('progress-pending')
        pending = self.registration(pending_user, status='pending', revision=4)
        mail = OutboundEmail.objects.create(kind='registered', to_email=self.learner.email,
            context={'session_id': self.session.pk, 'enrollment_id': row.pk})
        response = self.client.delete(self.url)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(str(response.data[0]), 'This session has attendance records and cannot be deleted.')
        self.assertTrue(CourseSession.objects.filter(pk=self.session.pk).exists())
        for registration, status, revision in ((row, 'approved', 3), (pending, 'pending', 4)):
            registration.refresh_from_db()
            self.assertEqual(registration.session_id, self.session.pk)
            self.assertEqual(registration.status, status)
            self.assertEqual(registration.revision, revision)
        self.assertEqual(row.progress, 50)
        self.assertEqual(row.attendance, '')
        self.assertIsNone(row.attended_at)
        self.assertIsNone(row.completed_at)
        mail.refresh_from_db()
        self.assertEqual(mail.status, 'queued')
        self.assertFalse(AuditEvent.objects.filter(action='course.session_deleted').exists())

    def test_delete_detaches_registrations_preserves_cancellation_notices_and_audits(self):
        self.session.cancelled = True
        self.session.save()
        registrations = []
        for index, status in enumerate(('approved', 'pending', 'cancelled', 'rejected', 'removed')):
            user = self.learner if index == 0 else User.objects.create_user(f'detached-{index}')
            registrations.append(self.registration(user, status=status, revision=3))
        mail = OutboundEmail.objects.create(kind='session_cancelled', to_email=self.learner.email,
            context={'course_id': self.course.pk, 'session_id': self.session.pk, 'enrollment_id': registrations[0].pk})
        sent = OutboundEmail.objects.create(kind='session_rescheduled', to_email=self.learner.email,
            status='sent', context={'course_id': self.course.pk, 'session_id': self.session.pk})
        unrelated = OutboundEmail.objects.create(kind='assignment', to_email=self.learner.email,
            context={'course_id': self.course.pk})
        count = OutboundEmail.objects.count()
        response = self.client.delete(self.url)
        self.assertEqual(response.status_code, 204)
        self.assertFalse(CourseSession.objects.filter(pk=self.session.pk).exists())
        self.assertEqual(Enrollment.objects.filter(course=self.course).count(), 5)
        for row, expected in zip(registrations, ('cancelled', 'cancelled', 'cancelled', 'rejected', 'removed')):
            row.refresh_from_db()
            self.assertIsNone(row.session_id)
            self.assertEqual(row.status, expected)
            self.assertEqual(row.revision, 4)
        mail.refresh_from_db(); sent.refresh_from_db(); unrelated.refresh_from_db()
        self.assertEqual(mail.status, 'queued')
        self.assertNotIn('enrollment_id', mail.context)
        self.assertEqual(notifications.stale_reason(mail), '')
        self.assertEqual(sent.status, 'sent')
        self.assertEqual(unrelated.status, 'queued')
        self.assertEqual(OutboundEmail.objects.count(), count)
        audit = AuditEvent.objects.get(action='course.session_deleted')
        self.assertEqual(audit.target, str(self.course.pk))
        self.assertEqual(audit.actor, self.owner)
        self.assertEqual(audit.detail, {'session_id': self.session.pk, 'title': self.session.title,
            'starts_at': self.session.starts_at.isoformat(), 'detached_registrations': 5})
        self.assertEqual(self.client.get(self.root + 'sessions/').data, [])
        self.assertEqual(self.client.get(self.root + 'training/').data['sessions'], [])
        self.assertEqual(self.client.delete(self.url).status_code, 404)

        next_session = CourseSession.objects.create(course=self.course, title='Another session', location='Next room',
            starts_at=self.now + timedelta(days=3), ends_at=self.now + timedelta(days=3, hours=1))
        self.client.force_authenticate(self.learner)
        response = self.client.post(self.root + 'enroll/', {'session': next_session.pk,
            'revision': registrations[0].revision}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        registrations[0].refresh_from_db()
        self.assertEqual(registrations[0].status, 'approved')
        self.assertEqual(registrations[0].session_id, next_session.pk)
        self.assertEqual(registrations[0].revision, 5)
        self.assertEqual(Enrollment.objects.filter(course=self.course, user=self.learner).count(), 1)

    def test_delete_works_when_unpublished_and_in_the_past(self):
        self.course.published = False
        self.course.save()
        self.session.cancelled = True
        self.session.starts_at = self.now - timedelta(days=2)
        self.session.ends_at = self.now - timedelta(days=1)
        self.session.save()
        row = self.registration()
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        row.refresh_from_db()
        self.assertIsNone(row.session_id)
        self.assertEqual(row.status, 'cancelled')
