from datetime import datetime, timedelta, timezone as dt_timezone
from zoneinfo import ZoneInfo
from django.test import TestCase, TransactionTestCase, override_settings
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from rest_framework.test import APIClient
from .models import User, Course, CourseSession, OutboundEmail
from .course_sessions import save_session
from .simple_training import TrainingSessionInput
from .notifications import session_content
from .test_notifications import TEST_SETTINGS


@override_settings(**TEST_SETTINGS)
class ParallelTimeZoneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('venue-owner', role='instructor')
        self.course = Course.objects.create(owner=self.owner, title='Zone workshop', venue='onsite',
            published=True, delivery_mode='scheduled', registration_key='synthetic-venue-key-' + 'x' * 24)
        self.start = datetime(2030, 12, 7, 15, tzinfo=dt_timezone.utc)
        self.session = CourseSession.objects.create(course=self.course, title='Session', location='Room',
            starts_at=self.start, ends_at=self.start+timedelta(hours=3, minutes=30))

    def test_manager_can_set_venue_zone_without_changing_instants_or_notifying(self):
        result = save_session(self.owner, self.course.pk, {'time_zone':'America/Chicago', 'revision':0}, self.session.pk)
        self.assertEqual(result['time_zone'], 'America/Chicago')
        self.session.refresh_from_db()
        self.assertEqual(self.session.starts_at, self.start)
        self.assertEqual(self.session.ends_at, self.start+timedelta(hours=3, minutes=30))
        self.assertFalse(OutboundEmail.objects.exists())
        client = APIClient()
        response = client.post('/api/registration/lookup/', {'key':self.course.registration_key}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['sessions'][0]['time_zone'], 'America/Chicago')

    def test_invalid_venue_zone_rejected_on_both_creation_and_edit(self):
        for zone in ['CST garbage', '../../etc/passwd', 'z'*65]:
            with self.subTest(zone=zone):
                form = TrainingSessionInput(data={'starts_at':self.start, 'ends_at':self.session.ends_at,
                    'location':'Room', 'time_zone':zone})
                self.assertFalse(form.is_valid())
                self.assertIn('time_zone',form.errors)
                from rest_framework.exceptions import ValidationError
                with self.assertRaises(ValidationError):
                    save_session(self.owner,self.course.pk,{'time_zone':zone,'revision':0},self.session.pk)
        self.session.refresh_from_db()
        self.assertEqual(self.session.time_zone,'')
        self.assertEqual(self.session.revision,0)

    def test_email_uses_venue_then_saved_recipient_and_preserves_cross_date(self):
        self.session.time_zone='America/Chicago'
        subject, text, html = session_content('You are registered', self.course, self.session, time_zone='Asia/Taipei')
        self.assertIn('9:00 AM–12:30 PM (CST)',text)
        self.assertIn('11:00 PM',text)
        self.assertIn('December 8, 2030',text)
        self.assertNotRegex(subject + text + html, r'Venue time|System time|Central Time|Eastern Time')
        self.assertIn('<br>',html)
        _, unknown, _=session_content('You are registered',self.course,self.session)
        self.assertIn('9:00 AM–12:30 PM (CST)',unknown)
        self.assertNotIn('December 8, 2030',unknown)

    def test_range_labels_both_offsets_when_clocks_change(self):
        from .i18n import format_when
        value = format_when(datetime(2026,11,1,5,30,tzinfo=dt_timezone.utc),
            datetime(2026,11,1,6,30,tzinfo=dt_timezone.utc),ZoneInfo('America/New_York'),'en')
        self.assertIn('1:30 AM EDT', value)
        self.assertIn('1:30 AM EST', value)

    def test_switching_a_course_online_hides_old_venue_metadata(self):
        from .notifications import message_content
        self.session.time_zone = 'America/Chicago'
        self.course.venue = 'online'
        _, text, _ = session_content('You are registered', self.course, self.session, time_zone='Asia/Taipei')
        self.assertNotIn('Venue time:', text)
        self.assertIn('11:00 PM', text)
        self.assertNotIn('9:00 AM', text)
        self.assertIn('Location: Online', text)
        _, text, _ = message_content('Enrollment removed', self.course, session=self.session,
                                    old_session=self.session, time_zone='Asia/Taipei')
        self.assertNotIn('Venue time:', text)
        self.assertIn('11:00 PM', text)
        self.assertNotIn('9:00 AM', text)


class SessionTimeZoneMigrationTests(TransactionTestCase):
    def test_old_code_can_insert_sessions_after_additive_migration(self):
        before=[('training','0035_user_time_zone')]
        after=[('training','0036_session_time_zone')]
        executor=MigrationExecutor(connection);latest=executor.loader.graph.leaf_nodes()
        try:
            executor.migrate(before)
            apps=executor.loader.project_state(before).apps
            owner=apps.get_model('training','User').objects.create(username='old-session-owner')
            course=apps.get_model('training','Course').objects.create(owner=owner,title='Old course')
            old_session=apps.get_model('training','CourseSession')
            values=dict(course=course,title='Old session',starts_at=datetime(2030,1,1,tzinfo=dt_timezone.utc),
                        ends_at=datetime(2030,1,1,1,tzinfo=dt_timezone.utc))
            existing=old_session.objects.create(**values)
            executor=MigrationExecutor(connection);executor.migrate(after)
            new_session=executor.loader.project_state(after).apps.get_model('training','CourseSession')
            self.assertEqual(new_session.objects.get(pk=existing.pk).time_zone,'')
            inserted=old_session.objects.create(**values)
            self.assertEqual(new_session.objects.get(pk=inserted.pk).time_zone,'')
        finally:
            MigrationExecutor(connection).migrate(latest)
