from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from .course_sessions import save_session
from .models import Course, CourseSession, Enrollment, OutboundEmail, User
from .notifications import enqueue, session_content
from .test_notifications import TEST_SETTINGS


@override_settings(**TEST_SETTINGS)
class RecipientTimeZoneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('zone-owner', role='instructor', time_zone='America/New_York')
        self.user = User.objects.create_user('zone-learner', email='learner@example.test')
        self.course = Course.objects.create(owner=self.owner, title='Local-time workshop', published=True,
                                           delivery_mode='scheduled', venue='onsite')
        self.start = datetime(timezone.now().year + 1, 1, 12, 9, tzinfo=ZoneInfo('America/Chicago'))
        self.session = CourseSession.objects.create(course=self.course, title='Morning', starts_at=self.start,
                                                    ends_at=self.start + timedelta(hours=3, minutes=30),
                                                    location='Training room', capacity=10, time_zone='America/Chicago')
        self.client = APIClient()
        self.client.force_login(self.user)

    def register(self, **values):
        return self.client.post(f'/api/courses/{self.course.pk}/enroll/',
                                {'session': self.session.pk, **values}, format='json')

    def test_registration_omits_duplicate_recipient_time(self):
        response = self.register(time_zone='America/Chicago')
        self.assertEqual(response.status_code, 200, response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.time_zone, 'America/Chicago')
        notice = OutboundEmail.objects.get(recipient_user=self.user)
        self.assertIn('9:00 AM', notice.subject)
        for body in [notice.body_text, notice.body_html]:
            self.assertIn('9:00 AM–12:30 PM', body)
            self.assertIn('(CST)', body)
            self.assertNotIn('(EST)', body)
            self.assertNotRegex(body, r'Central Time|Eastern Time|Venue time|System time')
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.time_zone, 'America/New_York')

    def test_later_organizer_updates_keep_recipient_time_deduplicated(self):
        self.assertEqual(self.register(time_zone='America/Chicago').status_code, 200)
        save_session(self.owner, self.course.pk,
                     {'starts_at': self.start + timedelta(hours=1),
                      'ends_at': self.session.ends_at + timedelta(hours=1), 'revision': 0}, self.session.pk)
        notice = OutboundEmail.objects.get(kind='session_rescheduled', recipient_user=self.user)
        self.assertIn('10:00 AM', notice.subject)
        self.assertIn('10:00 AM–1:30 PM', notice.body_text)
        self.assertIn('9:00 AM–12:30 PM', notice.body_text)
        self.assertNotIn('(EST)', notice.body_text)

    def test_retrying_registration_can_refresh_zone_without_duplicate_mail(self):
        self.assertEqual(self.register(time_zone='America/Chicago').status_code, 200)
        self.assertEqual(self.register(time_zone='America/Denver').status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.time_zone, 'America/Denver')
        self.assertEqual(OutboundEmail.objects.count(), 1)
        self.assertEqual(Enrollment.objects.count(), 1)

    def test_legacy_client_without_zone_uses_venue_only(self):
        self.assertEqual(self.register().status_code, 200)
        notice = OutboundEmail.objects.get(recipient_user=self.user)
        self.assertIn('9:00 AM–12:30 PM (CST)', notice.body_text)
        self.assertNotIn('(EST)', notice.body_text)

    def test_missing_zone_does_not_clear_previously_saved_zone(self):
        self.user.time_zone = 'America/Chicago'
        self.user.save(update_fields=['time_zone'])
        self.assertEqual(self.register().status_code, 200)
        self.assertIn('9:00 AM–12:30 PM', OutboundEmail.objects.get().body_text)

    def test_invalid_zone_cannot_change_admission_or_preference(self):
        for value in ['Not/AZone', '../../etc/passwd', 'x' * 65, '']:
            with self.subTest(value=value):
                response = self.register(time_zone=value)
                self.assertEqual(response.status_code, 400)
                self.assertIn('time_zone', response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.time_zone, '')
        self.assertFalse(Enrollment.objects.exists())
        self.assertFalse(OutboundEmail.objects.exists())

    def test_failed_seat_request_rolls_back_zone_update(self):
        self.session.cancelled = True
        self.session.save(update_fields=['cancelled'])
        response = self.register(time_zone='America/Chicago')
        self.assertGreaterEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.time_zone, '')
        self.assertFalse(OutboundEmail.objects.exists())

    def test_summer_mail_uses_daylight_offset_at_event_date(self):
        self.session.starts_at = self.start.replace(month=7)
        self.session.ends_at = self.session.starts_at + timedelta(hours=3, minutes=30)
        subject, text, html = session_content('You are registered', self.course, self.session,
                                            time_zone='America/Chicago')
        self.assertIn('9:00 AM', subject)
        self.assertIn('9:00 AM–12:30 PM', text)
        self.assertIn('9:00 AM–12:30 PM', html)

    def test_reminder_today_label_uses_venue_date(self):
        from unittest.mock import patch
        # 23:30 Central and 00:30 Eastern fall on different calendar dates.
        now = self.start.replace(hour=23, minute=30)
        self.session.starts_at = now + timedelta(minutes=15)
        self.session.ends_at = now + timedelta(minutes=25)
        with patch('training.notifications.timezone.now', return_value=now):
            subject, text, _ = session_content('Session tomorrow', self.course, self.session,
                                              time_zone='America/Chicago')
        self.assertTrue(subject.startswith('Session reminder:'))
        self.assertIn('11:45 PM', subject)
        self.assertIn('(CST)', text)

    def test_assignment_due_date_uses_saved_recipient_zone(self):
        self.user.time_zone = 'America/Chicago'
        self.user.save(update_fields=['time_zone'])
        enqueue(kind='assigned', user=self.user, target=self.course, event='New training assigned',
                dedupe_key='zone-due', due_at=self.start, actor=self.owner)
        self.assertIn('9:00 AM', OutboundEmail.objects.get().body_text)


from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class TimeZoneMigrationTests(TransactionTestCase):
    def test_existing_users_and_old_code_inserts_keep_working(self):
        before = [('training', '0034_material_settings')]
        after = [('training', '0035_user_time_zone')]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(before)
            old_user = executor.loader.project_state(before).apps.get_model('training', 'User')
            existing = old_user.objects.create(username='before-zone-migration')
            executor = MigrationExecutor(connection)
            executor.migrate(after)
            new_user = executor.loader.project_state(after).apps.get_model('training', 'User')
            self.assertEqual(new_user.objects.get(pk=existing.pk).time_zone, '')
            inserted_by_old_code = old_user.objects.create(username='old-code-after-zone-migration')
            self.assertEqual(new_user.objects.get(pk=inserted_by_old_code.pk).time_zone, '')
        finally:
            MigrationExecutor(connection).migrate(latest)


@override_settings(**TEST_SETTINGS)
class VenueLocalMailContentTests(TestCase):
    def test_all_templates_show_parenthesized_zones_without_row_headings(self):
        from .management.commands.render_notification_samples import sample_messages
        for name, (subject, text, html) in sample_messages().items():
            with self.subTest(template=name):
                for value in (subject, text, html):
                    self.assertNotRegex(value, r'Central Time:|Eastern Time:|Venue time|System time|Your saved time zone|Your computer')
                if 'Date and time:' in text or 'Due:' in text or 'Exam closes:' in text:
                    for body in (text, html):
                        self.assertRegex(body, r'\((?:CST|EST)\)')
                if name in ('registration-cancelled', 'session-cancelled', 'session-changed', 'session-rescheduled'):
                    self.assertIn('(CST)', subject)
                    self.assertIn('(EST)', subject)
                    self.assertLess(subject.index('(CST)'), subject.index('(EST)'))

    def test_dates_aliases_seasons_and_unknown_recipient(self):
        from .notifications import format_time, subject_time, session_when
        from datetime import timezone as utc
        value = datetime(2026, 12, 8, 5, 30, tzinfo=utc.utc)
        text = format_time(value, 'America/New_York', 'America/Chicago')
        self.assertEqual(text, 'Mon, Dec 7, 2026, 11:30 PM (CST)\nTue, Dec 8, 2026, 12:30 AM (EST)')
        self.assertEqual(format_time(value, 'America/Indiana/Knox', 'America/Chicago').count('\n'), 0)
        self.assertEqual(format_time(value, None, 'America/Chicago'), text.splitlines()[0])
        self.assertEqual(format_time(value, 'invalid/zone', 'America/Chicago'), text.splitlines()[0])
        subject = subject_time(value, time_zone='America/New_York', venue_zone='America/Chicago')
        self.assertIn('Mon Dec 7, 2026, 11:30 PM (CST) / Tue Dec 8, 2026, 12:30 AM (EST)', subject)
        summer = format_time(value.replace(month=7), 'America/New_York', 'America/Chicago')
        self.assertIn('(CDT)', summer); self.assertIn('(EDT)', summer)
        self.assertNotIn('\n', format_time(value, 'America/Phoenix', 'America/Denver'))
        self.assertIn('\n', format_time(value.replace(month=7), 'America/Phoenix', 'America/Denver'))
        session = CourseSession(time_zone='America/Denver',
            starts_at=datetime(2026, 3, 8, 8, 30, tzinfo=utc.utc), ends_at=datetime(2026, 3, 8, 9, 30, tzinfo=utc.utc))
        transition = session_when(session, 'America/Phoenix')
        self.assertEqual(len(transition.splitlines()), 2)
        self.assertIn('1:30 AM (MST)', transition); self.assertIn('3:30 AM (MDT)', transition)
