"""Server-side material and lesson availability for accounts and quiz-link guests."""
import io
import zipfile
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ._test_helpers import APIClient, close_quietly
from .material_timing import is_open, phase, state
from .models import (
    Attempt,
    AuditEvent,
    Course,
    CourseAssessment,
    CourseMaterial,
    CourseSession,
    Enrollment,
    GeneralInvitation,
    Identity,
    Invitation,
    ScormPackage,
    User,
)
from .services import hash_token, identity_for_user
from .tests import make_exam


class MaterialFixtures:
    def setUp(self):
        self.now = timezone.now()
        self.owner = User.objects.create_user('settings-owner', role='admin')
        self.learner = User.objects.create_user('settings-learner')
        self.course = Course.objects.create(owner=self.owner, title='Training', published=True,
                                           delivery_mode='scheduled', blocks=[{'type': 'text', 'text': 'Lesson'}])
        self.exam = make_exam(self.owner, limit=10)
        CourseAssessment.objects.create(course=self.course, exam=self.exam)
        self.session = CourseSession.objects.create(course=self.course, title='Now',
            starts_at=self.now - timedelta(hours=1), ends_at=self.now + timedelta(hours=1))
        Enrollment.objects.create(course=self.course, user=self.learner, session=self.session)
        self.manager, self.reader = APIClient(), APIClient()
        self.manager.force_authenticate(self.owner)
        self.reader.force_authenticate(self.learner)
        self.base = f'/api/courses/{self.course.pk}/'
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        setting = override_settings(MEDIA_ROOT=Path(self.files.name))
        setting.enable()
        self.addCleanup(setting.disable)

    def material(self, **changes):
        data = {'course': self.course, 'title': 'Material', 'file_key': 'fixture.pdf', 'filename': 'Lesson.pdf', 'size': 12}
        data.update(changes)
        row = CourseMaterial.objects.create(**data)
        if row.file_key:
            path = Path(self.files.name) / 'materials' / row.file_key
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b'%PDF-1.7\n%%EOF')
        return row

    def attempt(self, **changes):
        data = {'exam': self.exam, 'identity': identity_for_user(self.learner), 'number': 1,
                    'pass_score': 60, 'deadline': self.now + timedelta(minutes=20), 'last_seen_at': self.now}
        data.update(changes)
        return Attempt.objects.create(**data)

    def general_guest(self, materials='set'):
        link = GeneralInvitation.objects.create(exam=self.exam, token_hash=hash_token('general'),
            created_by=self.owner, materials=materials, own_rules=True, expires_at=self.now + timedelta(days=1))
        inv = Invitation.objects.create(general=link, identity=identity_for_user(self.learner), exam=self.exam,
            token_hash=hash_token('personal'), created_by=self.owner, require_email_verification=True,
            verification_email='reader@example.test', expires_at=link.expires_at)
        client = APIClient()
        session = client.session
        session['guest_invitation'] = session['guest_verified_invitation'] = str(inv.pk)
        session.save()
        return client, link

    def assert_view_status(self, client, row, expected, *, guest=False, headers=True):
        base = f'/api/guest/materials/{row.pk}/' if guest else f'/api/courses/{row.course_id}/materials/{row.pk}/'
        kwargs = {'HTTP_X_MATERIAL_VIEWER': '1'} if headers else {}
        identities = Identity.objects.count()
        with CaptureQueriesContext(connection) as queries:
            response = client.get(base + 'view-status/', **kwargs)
        self.assertEqual(response.status_code, expected, getattr(response, 'data', None))
        self.assertEqual(Identity.objects.count(), identities)
        self.assertFalse([q['sql'] for q in queries if q['sql'].lstrip().split()[0].upper()
                          in ('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'CREATE', 'ALTER', 'DROP')])
        view = client.get(base + 'view/', **kwargs)
        self.assertEqual(view.status_code, 200 if expected == 204 else expected)
        if expected == 204:
            self.assertEqual(response.content, b'')
            self.assertIn('private', response['Cache-Control'])
            self.assertIn('no-store', response['Cache-Control'])
        else:
            self.assertEqual(response.json(), view.json())
        close_quietly(view)
        return response


@override_settings(DEBUG=True)
class PhaseTests(MaterialFixtures, TestCase):
    def test_open_and_state_table(self):
        expected = {'always': ['open', 'open', 'open'], 'before': ['open', 'closed', 'closed'],
                    'after': ['later', 'later', 'open'], 'outside': ['open', 'during', 'open']}
        for timing, states in expected.items():
            for current, result in zip(('before', 'during', 'after'), states):
                with self.subTest(timing=timing, phase=current):
                    self.assertEqual(state(timing, current), result)
                    self.assertEqual(is_open(timing, current), result == 'open')

    def test_account_without_identity_and_no_quiz(self):
        self.assertEqual(phase(self.course, user=self.learner), 'before')
        self.assertFalse(Identity.objects.filter(user=self.learner).exists())
        self.attempt()
        self.course.assessment_links.all().delete()
        self.assertEqual(phase(self.course, user=self.learner), 'before')

    def test_internal_standard_left_reopened_and_expired(self):
        attempt = self.attempt()
        cases = [({}, 'during'),
                 # Leaving an internal sitting does not end it, however long ago it was last seen.
                 ({'last_seen_at': self.now - timedelta(seconds=121)}, 'during'),
                 ({'last_seen_at': self.now - timedelta(days=3)}, 'during'),
                 # Its time ran out while away: the quiz is open, it can be started again, so it still counts.
                 ({'deadline': self.now, 'last_seen_at': self.now}, 'during'),
                 ({'style': 'standard', 'deadline': self.now}, 'after'),
                 ({'deadline': self.now + timedelta(minutes=1), 'last_seen_at': None}, 'during'),
                 ({'style': 'internal', 'reopen_count': 1}, 'during'),
                 ({'deadline': self.now}, 'after'),
                 ({'reopen_count': 0, 'status': 'graded'}, 'after')]
        for changes, expected in cases:
            for key, value in changes.items():
                setattr(attempt, key, value)
            attempt.save()
            self.assertEqual(phase(self.course, user=self.learner, now=self.now), expected)
        self.attempt(number=2)
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'during')

    def test_left_internal_sitting_counts_until_it_can_no_longer_be_taken_up(self):
        attempt = self.attempt(last_seen_at=self.now - timedelta(hours=5))
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'during')
        type(self.exam).objects.filter(pk=self.exam.pk).update(ends_at=self.now + timedelta(hours=1))
        attempt.deadline = self.now - timedelta(minutes=1)
        attempt.save()
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'during')
        # The quiz has closed and nothing was submitted: the sitting no longer counts.
        type(self.exam).objects.filter(pk=self.exam.pk).update(ends_at=self.now)
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'before')
        # Extra time after the closing time keeps it open.
        attempt.deadline = self.now + timedelta(minutes=5)
        attempt.save()
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'during')
        # Closed for good: an earlier result decides again.
        attempt.deadline = self.now - timedelta(minutes=1)
        attempt.save()
        self.attempt(number=2, status='graded')
        self.assertEqual(phase(self.course, user=self.learner, now=self.now), 'after')

    def test_reader_rows_stay_closed_after_leaving_an_internal_quiz(self):
        outside = self.material(title='outside', timing='outside')
        self.material(title='before', timing='before')
        self.material(title='after', timing='after')
        self.course.content_timing = 'outside'
        self.course.save(update_fields=['content_timing'])
        started = self.reader.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(started.status_code, 200)
        attempt = Attempt.objects.get(pk=started.json()['id'])
        self.assertEqual((attempt.style, attempt.status, attempt.reopen_count), ('internal', 'in_progress', 0))
        Attempt.objects.filter(pk=attempt.pk).update(last_seen_at=self.now - timedelta(hours=2))
        rows = {row['title']: row for row in self.reader.get(self.base + 'materials/').json()}
        self.assertEqual({title: row['state'] for title, row in rows.items()}, {'outside': 'during', 'after': 'later'})
        self.assertFalse(any(row['available'] for row in rows.values()))
        self.assertEqual(self.reader.get(self.base).json()['lessons_state'], 'during')
        self.assertEqual(self.reader.get(f'{self.base}materials/{outside.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 403)
        # Finishing the quiz opens what is set for after it.
        Attempt.objects.filter(pk=attempt.pk).update(status='graded', submitted_at=self.now, score=100, passed=True)
        rows = {row['title']: row['state'] for row in self.reader.get(self.base + 'materials/').json()}
        self.assertEqual(rows, {'outside': 'open', 'after': 'open'})
        self.assertEqual(self.reader.get(self.base).json()['lessons_state'], 'open')

    def test_all_always_skips_attempt_query(self):
        with self.assertNumQueries(0):
            self.assertEqual(phase(self.course, user=self.learner, timings=['always', 'always']), 'before')

    def test_phase_combines_linked_quizzes_and_ignores_unlinked_attempts(self):
        self.attempt(status='submitted')
        unlinked = make_exam(self.owner)
        self.attempt(exam=unlinked)
        self.assertEqual(phase(self.course, user=self.learner), 'after')
        second = make_exam(self.owner)
        CourseAssessment.objects.create(course=self.course, exam=second)
        self.attempt(exam=second)
        self.assertEqual(phase(self.course, user=self.learner), 'during')


@override_settings(DEBUG=True)
class MaterialSettingsTests(MaterialFixtures, TestCase):
    def test_view_status_follows_readers_own_quiz_without_writes(self):
        outside = self.material(access='view', timing='outside')
        before = self.material(access='view', timing='before')
        for row in (outside, before):
            self.assert_view_status(self.reader, row, 204)
        self.assertFalse(Identity.objects.filter(user=self.learner).exists())
        self.assert_view_status(self.reader, outside, 403, headers=False)
        self.assert_view_status(APIClient(), outside, 403)
        data = self.reader.get(self.base + 'materials/').json()
        for row in data:
            self.assertEqual(row['view_status_url'], row['view_url'].replace('/view/', '/view-status/'))
        # Another participant's own quiz does not change this reader's access.
        self.attempt(identity=identity_for_user(self.owner))
        self.assert_view_status(self.reader, outside, 204)
        attempt = self.attempt()
        for row in (outside, before):
            self.assert_view_status(self.reader, row, 403)
        self.assertEqual(self.reader.get(self.base + 'materials/').json()[0]['view_status_url'], '')
        attempt.status = 'graded'; attempt.save(update_fields=['status'])
        self.assert_view_status(self.reader, outside, 204)
        self.assert_view_status(self.reader, before, 403)
        self.reader.force_authenticate(User.objects.create_user('status-outsider'))
        self.assert_view_status(self.reader, outside, 403)

    def test_view_status_matches_pdf_manager_and_storage_checks(self):
        row = self.material(timing='after', access='view')
        self.assert_view_status(self.manager, row, 204)
        attempt = self.attempt(identity=identity_for_user(self.owner))
        self.assert_view_status(self.manager, row, 403)
        attempt.status = 'graded'; attempt.save(update_fields=['status'])
        self.assert_view_status(self.manager, row, 204)
        # A download PDF is still accepted by the existing view route.
        download = self.material(access='download')
        self.assert_view_status(self.reader, download, 204)
        data = self.reader.get(self.base + 'materials/').json()
        self.assertEqual(next(item for item in data if item['id'] == download.pk)['view_status_url'], '')
        for material in (self.material(file_key='slides.pptx'), self.material(file_key='', url='https://example.test/reference')):
            self.assert_view_status(self.reader, material, 404)
        Path(self.files.name, 'materials', row.file_key).unlink()
        self.assert_view_status(self.manager, row, 404)

    def test_general_guest_view_status_respects_scope_and_link_policy(self):
        row = self.material(access='view', timing='outside')
        client, link = self.general_guest()
        self.assert_view_status(client, row, 204, guest=True)
        attempt = self.attempt()
        self.assert_view_status(client, row, 403, guest=True)
        # The link's override, rather than the material alone, decides.
        link.materials = 'always'; link.save(update_fields=['materials'])
        self.assert_view_status(client, row, 204, guest=True)
        link.materials = 'set'; link.save(update_fields=['materials'])
        attempt.status = 'graded'; attempt.save(update_fields=['status'])
        self.assert_view_status(client, row, 204, guest=True)
        row.timing = 'before'; row.save(update_fields=['timing'])
        self.assert_view_status(client, row, 403, guest=True)
        other = Course.objects.create(owner=self.owner, title='Unrelated', published=True, delivery_mode='scheduled')
        self.assert_view_status(client, self.material(course=other), 404, guest=True)
        for material in (self.material(file_key='slides.pptx'), self.material(file_key='', url='https://example.test/reference')):
            self.assert_view_status(client, material, 404, guest=True)
        self.assert_view_status(client, self.material(access='download'), 204, guest=True)
        link.materials = 'none'; link.save(update_fields=['materials'])
        self.assert_view_status(client, row, 404, guest=True)

    def test_defaults_create_update_and_audit(self):
        response = self.manager.post(self.base + 'materials/', {'title': 'PDF',
            'file': SimpleUploadedFile('test.pdf', b'%PDF-1.7\n%%EOF')}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        row = response.json()
        self.assertEqual((row['access'], row['timing'], row['state'], row['kind']), ('download', 'always', 'open', 'file'))
        self.assertTrue(row['download_url'])
        self.assertTrue(row['view_url'])
        self.assertTrue(row['available'])
        response = self.manager.patch(self.base + f"materials/{row['id']}/", {'access': 'view', 'timing': 'after'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['access'], 'view')
        self.assertEqual(response.data['timing'], 'after')
        self.assertEqual(set(AuditEvent.objects.get(action='course.material_updated').detail['fields']), {'access', 'timing'})
        self.assertEqual(self.manager.get(self.base + 'materials/').data[0]['state'], 'open')

    def test_default_materials_read_skips_attempts_and_requires_approved_enrollment(self):
        self.material()
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.reader.get(self.base + 'materials/').status_code, 200)
        self.assertFalse([q['sql'] for q in queries if 'FROM "training_attempt"' in q['sql']])
        Enrollment.objects.filter(course=self.course, user=self.learner).update(status='pending')
        self.assertEqual(self.reader.get(self.base + 'materials/').status_code, 403)

    def test_account_materials_require_release_except_for_managers(self):
        row = self.material()
        paths = ['materials/', f'materials/{row.pk}/download/', f'materials/{row.pk}/view/']
        for published, release_at, expected in ((True, None, 200), (False, None, 403),
                (True, self.now + timedelta(days=1), 403)):
            with self.subTest(published=published, release_at=release_at):
                self.course.published, self.course.release_at = published, release_at
                self.course.save()
                for client, status in ((self.reader, expected), (self.manager, 200)):
                    for path in paths:
                        response = client.get(self.base + path, HTTP_X_MATERIAL_VIEWER='1')
                        self.assertEqual(response.status_code, status, path)
                        close_quietly(response)

    def test_closed_material_detail_and_download_access_pdf_view(self):
        row = self.material(timing='before', access='download')
        path = self.base + f'materials/{row.pk}/'
        response = self.reader.get(path + 'view/', HTTP_X_MATERIAL_VIEWER='1')
        self.assertEqual(response.status_code, 200)
        close_quietly(response)
        self.attempt()
        self.assertEqual(self.reader.get(path).status_code, 404)
        self.assertEqual(self.reader.get(path + 'view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 403)

    def test_view_validation_on_link_and_pptx_and_choices(self):
        row = self.material(file_key='', filename='', url='https://example.test/doc')
        for path, data in [(self.base + f'materials/{row.pk}/', {'access': 'view'}),
                           (self.base + 'materials/', {'title': 'Link', 'url': row.url, 'access': 'view'})]:
            response = (self.manager.patch if path.endswith(f'{row.pk}/') else self.manager.post)(path, data, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), {'access': ['View-only access is available for PDF and MP4 files only.']})
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('[Content_Types].xml', '')
            archive.writestr('ppt/presentation.xml', '')
        response = self.manager.post(self.base + 'materials/', {'title': 'Slides', 'access': 'view',
            'file': SimpleUploadedFile('slides.pptx', output.getvalue())}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['access'], ['View-only access is available for PDF and MP4 files only.'])
        for field in ('access', 'timing'):
            self.assertEqual(self.manager.patch(self.base + f'materials/{row.pk}/', {field: 'bad'}, format='json').status_code, 400)

    def test_reader_rows_in_every_phase_and_one_attempt_query(self):
        for timing in ('always', 'before', 'after', 'outside'):
            self.material(title=timing, timing=timing)
        link = self.material(title='Link', file_key='', url='https://example.test/', timing='after')
        view = self.material(title='View', access='view')
        attempt = None
        for current, titles in [('before', {'always', 'before', 'after', 'outside', 'Link', 'View'}),
                                ('during', {'always', 'after', 'outside', 'Link', 'View'}),
                                ('after', {'always', 'after', 'outside', 'Link', 'View'})]:
            if current == 'during':
                attempt = self.attempt()
            if current == 'after':
                attempt.status = 'graded'; attempt.save()
            with CaptureQueriesContext(connection) as queries:
                response = self.reader.get(self.base + 'materials/')
            self.assertEqual(sum('FROM "training_attempt"' in q['sql'] for q in queries), 1)
            rows = response.json()
            self.assertEqual({row['title'] for row in rows}, titles)
            for row in rows:
                self.assertNotIn('timing', row)
                self.assertNotIn('created_by', row)
                self.assertNotIn('created_at', row)
                self.assertEqual(row['available'], row['state'] == 'open')
                if not row['available']:
                    self.assertEqual([row[key] for key in ('url', 'download_url', 'view_url')], ['', '', ''])
                elif row['title'] == 'View':
                    self.assertEqual(row['download_url'], '')
                    self.assertTrue(row['view_url'])
                elif row['id'] == link.pk:
                    self.assertEqual(row['url'], link.url)
                else:
                    self.assertTrue(row['download_url'])
                    self.assertEqual(row['view_url'], '')
        view.refresh_from_db()
        self.assertEqual(view.access, 'view')

    def test_file_permissions_header_and_availability(self):
        row = self.material(access='view')
        base = self.base + f'materials/{row.pk}/'
        self.assertEqual(self.reader.get(base + 'download/').data['detail'], 'This material can be viewed but not downloaded.')
        for client in (self.reader, self.manager):
            self.assertEqual(client.get(base + 'view/').status_code, 403)
            response = client.get(base + 'view/', HTTP_X_MATERIAL_VIEWER='1')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Type'], 'application/pdf')
            self.assertEqual(response['Content-Disposition'], 'inline; filename="material.pdf"')
            self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
            self.assertEqual(response['Cache-Control'], 'private, no-store')
            self.assertTrue(b''.join(response.streaming_content).startswith(b'%PDF-'))
        response = self.manager.get(base + 'download/')
        self.assertEqual(response.status_code, 200); close_quietly(response)
        row.access, row.timing = 'download', 'after'; row.save()
        for suffix in ('view/', 'download/'):
            response = self.reader.get(base + suffix, HTTP_X_MATERIAL_VIEWER='1')
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.data['detail'], 'This material is not available at this time.')
        self.reader.force_authenticate(User.objects.create_user('outsider'))
        self.assertEqual(self.reader.get(base + 'view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 403)
        nonpdf = self.material(file_key='slides.pptx', timing='after')
        self.assertEqual(self.manager.get(self.base + f'materials/{nonpdf.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 404)
        self.assertEqual(self.reader.get(self.base + f'materials/{nonpdf.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 403)
        self.reader.force_authenticate(self.learner)
        self.assertEqual(self.reader.get(self.base + f'materials/{nonpdf.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 404)
        self.assertEqual(APIClient().get(base + 'download/').status_code, 403)

    def test_general_settings_database_default_and_guest_rows(self):
        response = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk}, format='json')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['materials'], 'set')
        override = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk, 'materials': 'outside'}, format='json')
        self.assertEqual(override.status_code, 201)
        self.assertEqual(override.data['materials'], 'outside')
        self.assertEqual(self.manager.post('/api/general-invitations/', {'exam': self.exam.pk, 'materials': 'bad'}, format='json').status_code, 400)
        old_apps = MigrationExecutor(connection).loader.project_state([('training', '0033_exam_style')]).apps
        old = old_apps.get_model('training', 'GeneralInvitation').objects.create(exam_id=self.exam.pk,
            created_by_id=self.owner.pk, token_hash=hash_token('old'), expires_at=self.now + timedelta(days=1))
        self.assertEqual(GeneralInvitation.objects.get(pk=old.pk).materials, 'none')
        self.material(timing='after')
        client, link = self.general_guest()
        row = client.get('/api/guest/exam/').json()['materials'][0]
        self.assertEqual((row['state'], row['download_url']), ('later', ''))
        link.materials = 'always'; link.save()
        row = client.get('/api/guest/exam/').json()['materials'][0]
        self.assertEqual(row['training'], self.course.title)
        self.assertTrue(row['download_url'].startswith('/api/guest/materials/'))
        self.assertFalse(client.get('/api/guest/exam/').json()['training'])
        link.materials = 'none'; link.save()
        self.assertEqual(client.get('/api/guest/exam/').json()['materials'], [])
        self.assertEqual(self.manager.get('/api/general-invitations/').json()[0]['materials'], 'none')

    def test_verified_general_materials_survive_mail_off(self):
        row = self.material()
        client, _ = self.general_guest(materials='set')
        with patch('training.general_invitations.mail_enabled', return_value=False):
            response = client.get('/api/guest/exam/')
            self.assertEqual(response.status_code, 200)
            self.assertEqual([item['id'] for item in response.json()['materials']], [row.pk])

    def test_general_materials_follow_each_trainings_own_phase(self):
        before = self.material(title='First before', timing='before')
        later = self.material(title='First after', timing='after')
        other = Course.objects.create(owner=self.owner, title='Second training', published=True,
                                      delivery_mode='scheduled')
        CourseAssessment.objects.create(course=other, exam=self.exam)
        second = make_exam(self.owner)
        CourseAssessment.objects.create(course=other, exam=second)
        self.attempt(exam=second, status='submitted')
        hidden = self.material(course=other, title='Second before', timing='before')
        opened = self.material(course=other, title='Second after', timing='after')
        client, _ = self.general_guest()
        response = client.get('/api/guest/exam/')
        self.assertEqual(response.status_code, 200)
        rows = {item['id']: item for item in response.json()['materials']}
        self.assertEqual(set(rows), {before.pk, later.pk, opened.pk})
        self.assertNotIn(hidden.pk, rows)
        self.assertEqual(rows[before.pk]['state'], 'open')
        self.assertEqual(rows[later.pk]['state'], 'later')
        self.assertEqual(rows[opened.pk]['state'], 'open')

    def test_general_materials_exclude_unpublished_and_future_trainings(self):
        row = self.material()
        hidden = Course.objects.create(owner=self.owner, title='Hidden', published=False,
                                       delivery_mode='scheduled')
        CourseAssessment.objects.create(course=hidden, exam=self.exam)
        hidden_row = self.material(course=hidden, file_key='hidden.pdf')
        client, _ = self.general_guest()
        for published, release_at in ((False, None), (True, self.now + timedelta(days=1))):
            with self.subTest(published=published, release_at=release_at):
                hidden.published, hidden.release_at = published, release_at
                hidden.save()
                response = client.get('/api/guest/exam/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual([item['id'] for item in response.json()['materials']], [row.pk])
                for suffix in ('download/', 'view/'):
                    self.assertEqual(client.get(f'/api/guest/materials/{hidden_row.pk}/{suffix}',
                        HTTP_X_MATERIAL_VIEWER='1').status_code, 404)

    def test_general_material_scope_empty_for_revoked_or_expired_link(self):
        from .guest_materials import material_scope
        self.material()
        _, link = self.general_guest()
        for revoked, expires_at in ((True, link.expires_at), (False, self.now - timedelta(seconds=1))):
            with self.subTest(revoked=revoked):
                link.revoked, link.expires_at = revoked, expires_at
                link.save()
                inv = Invitation.objects.select_related('general').get(general=link)
                self.assertEqual(material_scope(None, inv), [])

    def test_guest_files_verified_session_availability_and_header(self):
        row = self.material(access='view')
        client, link = self.general_guest()
        base = f'/api/guest/materials/{row.pk}/'
        response = client.get(base + 'view/')
        self.assertEqual(response.status_code, 403)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('no-cache', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])
        response = client.get(base + 'view/', HTTP_X_MATERIAL_VIEWER='1')
        self.assertEqual(response.status_code, 200)
        self.assertIn('private', response['Cache-Control'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('no-cache', response['Cache-Control'])
        close_quietly(response)
        self.assertEqual(client.get(base + 'download/').status_code, 403)
        self.assertIn(APIClient().get(base + 'view/', HTTP_X_MATERIAL_VIEWER='1').status_code, (403, 404))
        row.access, row.timing = 'download', 'after'; row.save()
        self.assertEqual(client.get(base + 'download/').status_code, 403)
        link.materials = 'always'; link.save()
        response = client.get(base + 'download/')
        self.assertEqual(response.status_code, 200); close_quietly(response)
        link.materials = 'none'; link.save()
        response = client.get(base + 'download/')
        self.assertEqual(response.status_code, 404)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('no-cache', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])
        inv = Invitation.objects.get(general=link)
        inv.general = None; inv.save()
        self.assertEqual(client.get('/api/guest/exam/').json()['materials'][0]['state'], 'later')
        self.assertEqual(client.get(base + 'download/').status_code, 403)


@override_settings(DEBUG=True)
class ManagerMaterialSettingsTests(MaterialFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.author = User.objects.create_user('material-course-manager', role='course_creator')
        self.course.owner = self.author
        self.course.save(update_fields=['owner'])
        self.author_client = APIClient()
        self.author_client.force_authenticate(self.author)
        # The administrator manages this course without owning it.
        self.managers = ((self.author, self.author_client), (self.owner, self.manager))

    def test_own_quiz_applies_material_timing_and_access_until_graded(self):
        rows = {timing: self.material(title=timing, timing=timing, created_by=self.author)
                for timing in ('always', 'before', 'after', 'outside')}
        view = self.material(title='View only', access='view')
        slides = self.material(title='Slides', timing='outside', file_key='slides.pptx', filename='slides.pptx')
        link = self.material(title='Link', timing='outside', file_key='', url='https://example.test/reference')
        expected = {rows['always'].pk: 'open', rows['before'].pk: 'closed', rows['after'].pk: 'later',
                    rows['outside'].pk: 'during', view.pk: 'open', slides.pk: 'during', link.pk: 'during'}
        for user, client in self.managers:
            with self.subTest(role=user.role):
                attempt = self.attempt(identity=identity_for_user(user))
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(self.base + 'materials/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(sum('FROM "training_attempt"' in q['sql'] for q in queries), 1)
                data = {row['id']: row for row in response.json()}
                self.assertEqual({pk: row['state'] for pk, row in data.items()}, expected)
                for row in data.values():
                    self.assertTrue({'timing', 'created_by', 'created_at'} <= row.keys())
                    self.assertEqual(row['available'], row['state'] == 'open')
                    if not row['available']:
                        self.assertEqual([row[key] for key in ('url', 'download_url', 'view_url')], ['', '', ''])
                self.assertEqual(data[rows['before'].pk]['timing'], 'before')
                self.assertEqual(data[rows['before'].pk]['created_by'], self.author.pk)
                self.assertEqual(client.get(self.base + f"materials/{rows['before'].pk}/").data['state'], 'closed')
                for row in (rows['before'], rows['after'], rows['outside'], slides):
                    response = client.get(self.base + f'materials/{row.pk}/download/')
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.data['detail'], 'This material is not available at this time.')
                self.assertTrue(data[rows['always'].pk]['download_url'])
                self.assertEqual(data[rows['always'].pk]['view_url'], '')
                response = client.get(self.base + f"materials/{rows['always'].pk}/download/")
                self.assertEqual(response.status_code, 200)
                close_quietly(response)
                self.assertEqual(data[view.pk]['download_url'], '')
                self.assertTrue(data[view.pk]['view_url'])
                response = client.get(self.base + f'materials/{view.pk}/download/')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.data['detail'], 'This material can be viewed but not downloaded.')
                self.assertEqual(client.get(self.base + f'materials/{view.pk}/view/').status_code, 403)
                response = client.get(self.base + f'materials/{view.pk}/view/', HTTP_X_MATERIAL_VIEWER='1')
                self.assertEqual(response.status_code, 200)
                close_quietly(response)
                attempt.status = 'graded'
                attempt.save(update_fields=['status'])
                data = client.get(self.base + 'materials/').json()
                self.assertEqual({row['id'] for row in data}, set(expected))
                self.assertTrue(all(row['state'] == 'open' and row['available'] for row in data))
                self.assertEqual(next(row for row in data if row['id'] == link.pk)['url'], link.url)
                for row in (rows['before'], rows['after'], rows['outside'], slides, view):
                    response = client.get(self.base + f'materials/{row.pk}/download/')
                    self.assertEqual(response.status_code, 200)
                    close_quietly(response)

    def test_material_management_remains_available_during_own_quiz(self):
        self.material(title='Closed', timing='before')
        self.material(title='Locked', timing='outside')
        for user, client in self.managers:
            with self.subTest(role=user.role):
                self.attempt(identity=identity_for_user(user))
                response = client.post(self.base + 'materials/', {'title': 'New reference', 'timing': 'before',
                    'file': SimpleUploadedFile('new.pdf', b'%PDF-1.7\n%%EOF')}, format='multipart')
                self.assertEqual(response.status_code, 201, response.data)
                pk = response.data['id']
                path = self.base + f'materials/{pk}/'
                response = client.patch(path, {'title': 'Updated reference', 'access': 'view', 'timing': 'after'}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(client.get(path).data['state'], 'later')
                order = [row['id'] for row in reversed(client.get(self.base + 'materials/').json())]
                self.assertEqual(set(order), set(self.course.materials.values_list('pk', flat=True)))
                response = client.post(self.base + 'materials/', {'order': order}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(list(self.course.materials.values_list('pk', flat=True)), order)
                self.assertEqual(client.delete(path).status_code, 204)
                self.assertFalse(CourseMaterial.objects.filter(pk=pk).exists())

    def test_left_internal_sitting_keeps_managers_materials_closed(self):
        row = self.material(timing='outside')
        for user, client in self.managers:
            with self.subTest(role=user.role):
                self.attempt(identity=identity_for_user(user), style='internal',
                             deadline=self.now - timedelta(minutes=1), last_seen_at=self.now - timedelta(hours=2))
                self.assertEqual(phase(self.course, user=user), 'during')
                self.assertEqual(client.get(self.base + 'materials/').data[0]['state'], 'during')
                self.assertEqual(client.get(self.base + f'materials/{row.pk}/download/').status_code, 403)

    def test_manager_without_own_attempt_keeps_full_access(self):
        self.attempt()  # Another person's quiz does not restrict either manager.
        rows = [self.material(timing=timing, access='view') for timing in ('always', 'before', 'after', 'outside')]
        for user, client in self.managers:
            with self.subTest(role=user.role):
                data = client.get(self.base + 'materials/').json()
                self.assertEqual({row['id'] for row in data}, {row.pk for row in rows})
                for row in data:
                    self.assertEqual(row['state'], 'open')
                    self.assertTrue(row['available'] and row['download_url'] and row['view_url'])
                    self.assertIn('timing', row)
                    response = client.get(self.base + f"materials/{row['id']}/download/")
                    self.assertEqual(response.status_code, 200)
                    close_quietly(response)
                self.assertFalse(Identity.objects.filter(user=user).exists())

    def test_all_always_pdf_access_still_follows_managers_own_quiz(self):
        row = self.material(access='view')
        for user, client in self.managers:
            with self.subTest(role=user.role):
                self.attempt(identity=identity_for_user(user))
                data = client.get(self.base + 'materials/').data[0]
                self.assertEqual(data['state'], 'open')
                self.assertEqual(data['download_url'], '')
                self.assertTrue(data['view_url'])
                self.assertEqual(client.get(self.base + f'materials/{row.pk}/download/').status_code, 403)
                response = client.get(self.base + f'materials/{row.pk}/view/', HTTP_X_MATERIAL_VIEWER='1')
                self.assertEqual(response.status_code, 200)
                close_quietly(response)

    def test_all_always_without_pdf_skips_managers_attempt_query(self):
        self.material(file_key='slides.pptx', filename='slides.pptx')
        for user, client in self.managers:
            with self.subTest(role=user.role):
                self.attempt(identity=identity_for_user(user))
                with CaptureQueriesContext(connection) as queries:
                    response = client.get(self.base + 'materials/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data[0]['state'], 'open')
                self.assertFalse([q['sql'] for q in queries if 'FROM "training_attempt"' in q['sql']])


@override_settings(DEBUG=True)
class LessonTimingTests(MaterialFixtures, TestCase):
    def test_manager_keeps_stored_lessons_during_own_quiz(self):
        self.course.content_timing = 'outside'
        self.course.save(update_fields=['content_timing'])
        self.attempt(identity=identity_for_user(self.owner))
        response = self.manager.get(self.base)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['lessons_state'], 'open')
        self.assertEqual(response.data['blocks'], self.course.blocks)

    def test_closed_lessons_do_not_record_attendance_or_complete(self):
        attempt = self.attempt()
        for timing, expected in (('outside', 'during'), ('after', 'later'), ('before', 'closed')):
            with self.subTest(state=expected):
                self.course.content_timing = timing; self.course.save()
                with patch('training.attendance.record_content_access') as record:
                    response = self.reader.post(self.base + 'content/', {}, format='json')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['lessons_state'], expected)
                self.assertEqual(response.data['blocks'], [])
                record.assert_not_called()
                response = self.reader.post(self.base + 'complete/', {}, format='json')
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.data['detail'], 'Lessons are not available at this time.')
                enrollment = Enrollment.objects.get(course=self.course, user=self.learner)
                self.assertEqual(enrollment.progress, 0)
                self.assertIsNone(enrollment.completed_at)
                self.assertIsNone(enrollment.attended_at)
        # Once the submitted quiz opens after-quiz lessons, evidence and completion work.
        attempt.status = 'submitted'; attempt.save()
        self.course.content_timing = 'after'; self.course.venue = 'online'; self.course.save()
        from .attendance import record_content_access
        with patch('training.attendance.record_content_access', wraps=record_content_access) as record:
            response = self.reader.post(self.base + 'content/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['lessons_state'], 'open')
        self.assertTrue(response.data['blocks'])
        record.assert_called_once()
        enrollment.refresh_from_db()
        self.assertIsNotNone(enrollment.attended_at)
        response = self.reader.post(self.base + 'complete/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.progress, 100)
        self.assertIsNotNone(enrollment.completed_at)

    def test_course_detail_and_list_show_during_and_closed_lessons(self):
        self.attempt()
        for timing, expected in (('outside', 'during'), ('before', 'closed')):
            with self.subTest(state=expected):
                self.course.content_timing = timing; self.course.save()
                detail = self.reader.get(self.base)
                self.assertEqual(detail.status_code, 200)
                listing = self.reader.get('/api/courses/')
                self.assertEqual(listing.status_code, 200)
                item = next(row for row in listing.json() if row['id'] == self.course.pk)
                for payload in (detail.json(), item):
                    self.assertEqual(payload['lessons_state'], expected)
                    self.assertEqual(payload['blocks'], [])

    def test_lessons_settings_payload_and_launch(self):
        package = ScormPackage.objects.create(course=self.course, title='Interactive', version='1.2', launch_path='index.html')
        response = self.manager.patch(self.base, {'content_timing': 'after'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['lessons_state'], 'open')
        self.assertEqual(response.data['content_timing'], 'after')
        self.assertTrue(response.data['blocks'])
        self.assertIn('content_timing', AuditEvent.objects.get(action='course.updated').detail['fields'])
        self.assertEqual(self.reader.patch(self.base, {'content_timing': 'always'}, format='json').status_code, 403)
        self.assertEqual(self.manager.patch(self.base, {'content_timing': 'bad'}, format='json').status_code, 400)
        for current in ('before', 'during', 'after'):
            if current == 'during':
                attempt = self.attempt()
            if current == 'after':
                attempt.status = 'graded'; attempt.save()
            response = self.reader.get(self.base).json()
            self.assertEqual(response['lessons_state'], 'open' if current == 'after' else 'later')
            self.assertEqual(bool(response['blocks']), current == 'after')
            self.assertEqual(response['package'] is not None, current == 'after')
            launch = self.reader.post(f'/api/scorm/{package.pk}/launch/', {}, format='json')
            self.assertEqual(launch.status_code, 200 if current == 'after' else 403)
            if current != 'after':
                self.assertEqual(launch.data['detail'], 'Lessons are not available at this time.')

    def test_progress_already_launched_is_saved_when_lessons_close(self):
        package = ScormPackage.objects.create(course=self.course, title='Interactive', version='1.2', launch_path='index.html')
        launch = self.reader.post(f'/api/scorm/{package.pk}/launch/', {}, format='json').json()
        self.course.content_timing = 'after'; self.course.save()
        response = self.reader.post(f'/api/scorm/{package.pk}/commit/',
            {'nonce': launch['nonce'], 'cmi': {'cmi.core.lesson_status': 'completed'}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_default_course_list_runs_no_timing_attempt_query(self):
        # Isolate lesson timing from the existing per-quiz attempt summaries.
        self.course.assessment_links.all().delete()
        Course.objects.create(owner=self.owner, title='Second', published=True)
        with CaptureQueriesContext(connection) as queries:
            response = self.reader.get('/api/courses/')
        self.assertEqual(response.status_code, 200)
        self.assertFalse([q['sql'] for q in queries if 'FROM "training_attempt"' in q['sql']])

    def test_default_course_list_with_quiz_adds_no_timing_query(self):
        # Quiz summaries already prefetch attempts; timing must not add a second
        # attempt read per course to that existing bulk query.
        with CaptureQueriesContext(connection) as queries:
            response = self.reader.get('/api/courses/')
        self.assertEqual(response.status_code, 200)
        attempts = [q['sql'] for q in queries if 'FROM "training_attempt"' in q['sql']]
        self.assertEqual(len(attempts), 1)
        self.assertNotIn('training_courseassessment', attempts[0])


@override_settings(DEBUG=True)
class PersonalInvitationMaterialTests(MaterialFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.inv = Invitation.objects.create(exam=self.exam, identity=identity_for_user(self.learner),
            token_hash=hash_token('personal-material-link'), created_by=self.owner,
            require_email_verification=True, verification_email='reader@example.test',
            expires_at=self.now + timedelta(days=1), max_attempts=10)
        self.guest = APIClient()
        session = self.guest.session
        session['guest_invitation'] = session['guest_verified_invitation'] = str(self.inv.pk)
        session.save()

    def test_personal_link_materials_follow_before_during_and_after_and_view_only(self):
        before = self.material(timing='before')
        after = self.material(timing='after', access='view')
        outside = self.material(timing='outside')
        always = self.material(timing='always')
        def rows():
            response = self.guest.get('/api/guest/exam/')
            self.assertEqual(response.status_code, 200)
            return {item['id']: item for item in response.json()['materials']}
        self.assertEqual(rows()[before.pk]['state'], 'open')
        self.assertEqual(rows()[after.pk]['state'], 'later')
        response = self.guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        attempt = Attempt.objects.get(pk=response.data['id'])
        during = rows()
        self.assertNotIn(before.pk, during)
        self.assertEqual(during[after.pk]['state'], 'later')
        self.assertEqual(during[outside.pk]['state'], 'during')
        self.assertEqual(during[always.pk]['state'], 'open')
        for row in (before, after, outside):
            self.assertEqual(self.guest.get(f'/api/guest/materials/{row.pk}/view/',
                HTTP_X_MATERIAL_VIEWER='1').status_code, 403)
        from .services import finalize
        finalize(attempt)
        released = rows()
        self.assertNotIn(before.pk, released)
        self.assertEqual(released[after.pk]['state'], 'open')
        self.assertEqual(released[after.pk]['download_url'], '')
        self.assertEqual(self.guest.get(f'/api/guest/materials/{after.pk}/download/').status_code, 403)
        response = self.guest.get(f'/api/guest/materials/{after.pk}/view/', HTTP_X_MATERIAL_VIEWER='1')
        self.assertEqual(response.status_code, 200)
        close_quietly(response)
        self.assertEqual(released[outside.pk]['state'], 'open')

    def test_unverified_expired_revoked_and_unrelated_materials_are_denied(self):
        row = self.material()
        other = Course.objects.create(owner=self.owner, title='Other', published=True, delivery_mode='scheduled')
        outside = self.material(course=other)
        self.assertEqual(self.guest.get(f'/api/guest/materials/{outside.pk}/download/').status_code, 404)
        for changes in ({'published': False}, {'published': True, 'release_at': self.now + timedelta(days=1)}):
            Course.objects.filter(pk=self.course.pk).update(**changes)
            self.assertEqual(self.guest.get('/api/guest/exam/').json()['materials'], [])
            self.assertEqual(self.guest.get(f'/api/guest/materials/{row.pk}/view/', HTTP_X_MATERIAL_VIEWER='1').status_code, 404)
        Course.objects.filter(pk=self.course.pk).update(published=True, release_at=None)
        for key, value in (('revoked', True), ('expires_at', self.now - timedelta(seconds=1))):
            Invitation.objects.filter(pk=self.inv.pk).update(**{key: value})
            self.assertEqual(self.guest.get(f'/api/guest/materials/{row.pk}/download/').status_code, 403)
            Invitation.objects.filter(pk=self.inv.pk).update(revoked=False, expires_at=self.now + timedelta(days=1))
        session = self.guest.session
        session.pop('guest_verified_invitation')
        session.save()
        self.assertEqual(self.guest.get(f'/api/guest/materials/{row.pk}/download/').status_code, 403)

    def test_guest_preflight_exposes_round_policy_and_personal_allowance_separately(self):
        self.exam.max_attempts = 2
        self.exam.attempt_reset_minutes = 4320
        self.exam.save()
        self.inv.max_attempts = 1
        self.inv.save()
        result = self.guest.get('/api/guest/exam/').json()
        self.assertEqual((result['effective_attempt_limit'], result['round_attempts_used'], result['round_number']), (2, 0, 1))
        self.assertEqual((result['attempt_reset_minutes'], result['remaining'], result['invitation_remaining']), (4320, 1, 1))
