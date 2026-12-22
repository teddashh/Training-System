"""Synthetic video uploads and account/link delivery; no sockets or codec tools."""
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from . import test_training_links as link_tests
from ._test_helpers import APIClient, close_quietly, set_options
from .material_uploads import MAX_VIDEO_BYTES, UPLOAD_SALT, partial_path, upload_data
from .models import (
    AuditEvent,
    Course,
    CourseMaterial,
    Identity,
    Invitation,
    TrainingLinkVisitor,
    User,
)
from .services import identity_for_user
from .test_material_settings import MaterialFixtures

VIDEO = b'\x00\x00\x00\x18ftypisom' + bytes(range(60))
VIDEO_SIZE = len(VIDEO)


@override_settings(DEBUG=True, MATERIAL_UPLOAD_PART_BYTES=16, MATERIAL_STORAGE_RESERVE_BYTES=100)
class VideoUploadTests(MaterialFixtures, TestCase):
    def setUp(self):
        super().setUp()
        set_options(video_materials=True)
        self.uploads = self.base + 'materials/uploads/'
        storage = patch('training.material_uploads.shutil.disk_usage', return_value=SimpleNamespace(free=10**12))
        storage.start()
        self.addCleanup(storage.stop)

    def start(self, size=VIDEO_SIZE, **changes):
        data = {'filename': 'Lesson.mp4', 'size': size}
        data.update(changes)
        response = self.manager.post(self.uploads, data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['offset'], 0)
        self.assertEqual(response.data['part_size'], 16)
        return response.data['upload']

    def partial(self, token):
        return partial_path(upload_data(token, self.course.pk, self.owner.pk))

    def part(self, token, offset, content, client=None, base=None):
        return (client or self.manager).post((base or self.uploads) + 'part/',
            {'upload': token, 'offset': offset, 'part': SimpleUploadedFile('part', content)}, format='multipart')

    def fill(self, content=VIDEO, **options):
        token = self.start(len(content), **options)
        for offset in range(0, len(content), 16):
            response = self.part(token, offset, content[offset:offset + 16])
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data, {'offset': min(offset + 16, len(content))})
        return token

    def finish(self, token, **changes):
        data = {'title': 'Video lesson', 'access': 'view', 'timing': 'outside', 'position': 3, 'upload': token}
        data.update(changes)
        return self.manager.post(self.base + 'materials/', data, format='json')

    def test_disabled_video_refuses_start_parts_finish_and_direct_file_but_accepts_pdf(self):
        token = self.fill()
        set_options(video_materials=False)
        responses = [
            self.manager.post(self.uploads, {'filename': 'lesson.mp4', 'size': len(VIDEO)}, format='json'),
            self.part(token, 0, VIDEO[:16]),
            self.finish(token),
            self.manager.post(self.base + 'materials/', {
                'title': 'Refused video', 'file': SimpleUploadedFile('lesson.mp4', VIDEO),
            }, format='multipart'),
        ]
        for response in responses:
            self.assertEqual(response.status_code, 400)
            self.assertIn('Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.', str(response.data))
        self.assertFalse(self.course.materials.exists())
        response = self.manager.post(self.base + 'materials/', {
            'title': 'Allowed document', 'file': SimpleUploadedFile('lesson.pdf', b'%PDF-1.4 synthetic'),
        }, format='multipart')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(self.course.materials.get().filename, 'lesson.pdf')
        self.assertEqual(self.manager.delete(self.uploads, {'upload': token}, format='json').status_code, 204)

    def test_start_restrictions_and_storage_guard(self):
        self.assertEqual(self.reader.post(self.uploads, {'filename': 'a.mp4', 'size': 12}, format='json').status_code, 403)
        for data in ({'filename': 'a.pdf', 'size': 12}, {'filename': 'a.mp4', 'size': 0},
                     {'filename': 'a.mp4', 'size': MAX_VIDEO_BYTES + 1}):
            response = self.manager.post(self.uploads, data, format='json')
            self.assertEqual(response.status_code, 400, response.data)
        self.course.delivery_mode = 'self_paced'; self.course.save()
        self.assertEqual(self.manager.post(self.uploads, {'filename': 'a.mp4', 'size': 12}, format='json').status_code, 400)
        self.course.delivery_mode = 'scheduled'; self.course.save()
        with patch('training.material_uploads.shutil.disk_usage', return_value=SimpleNamespace(free=111)):
            response = self.manager.post(self.uploads, {'filename': 'a.mp4', 'size': 12}, format='json')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), ['There is not enough storage for this file.'])
        # The upper bound fits PositiveIntegerField on PostgreSQL, despite the visible label "2 GB".
        token = self.start(MAX_VIDEO_BYTES)
        self.assertTrue(self.partial(token).exists())

    def test_start_removes_old_but_preserves_fresh_and_locked_partials(self):
        old, fresh, active = [self.partial(self.start()) for _ in range(3)]
        before = time.time() - 86401
        os.utime(old, (before, before)); os.utime(active, (before, before))
        import fcntl
        with active.open('r+b') as output:
            fcntl.flock(output, fcntl.LOCK_EX)
            self.start()
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(active.exists())

    def test_part_offsets_limits_and_no_course_row_lock(self):
        token = self.start(20)
        with patch('django.db.models.query.QuerySet.select_for_update', side_effect=AssertionError('row lock')):
            self.assertEqual(self.part(token, 0, VIDEO[:12]).json(), {'offset': 12})
        for offset in (0, 19):
            response = self.part(token, offset, b'ab')
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json(), {'offset': 12})
            self.assertEqual(self.partial(token).read_bytes(), VIDEO[:12])
        for content in (b'', b'x' * 17, b'x' * 9):
            response = self.part(token, 12, content)
            self.assertEqual(response.status_code, 400, response.data)
            self.assertEqual(self.partial(token).stat().st_size, 12)
        self.assertEqual(self.part(token, 12, b'12345678').json(), {'offset': 20})

    def test_tokens_bound_to_user_course_age_and_signature_for_all_routes(self):
        token = self.start()
        other = Course.objects.create(owner=self.owner, title='Other', delivery_mode='scheduled')
        other_user = User.objects.create_user('second-video-manager', role='admin')
        other_client = APIClient(); other_client.force_authenticate(other_user)
        with patch('django.core.signing.time.time', return_value=time.time() - 86401):
            expired = signing.dumps(upload_data(token, self.course.pk, self.owner.pk), salt=UPLOAD_SALT)
        cases = [(token + 'broken', self.manager, self.uploads), (expired, self.manager, self.uploads),
                 (token, other_client, self.uploads),
                 (token, self.manager, f'/api/courses/{other.pk}/materials/uploads/')]
        for value, client, base in cases:
            with self.subTest(base=base, user=client is other_client, expired=value == expired):
                self.assertEqual(self.part(value, 0, b'a', client, base).status_code, 400)
                self.assertEqual(client.delete(base, {'upload': value}, format='json').status_code, 400)
                self.assertEqual(client.post(base.removesuffix('uploads/'),
                    {'upload': value, 'title': 'Video'}, format='json').status_code, 400)
        self.assertEqual(self.partial(token).stat().st_size, 0)

    def test_incomplete_and_wrong_contents(self):
        token = self.start()
        self.part(token, 0, VIDEO[:10])
        response = self.finish(token)
        self.assertEqual((response.status_code, response.json()), (409, {'offset': 10}))
        self.assertEqual(self.partial(token).stat().st_size, 10)
        token = self.fill(b'not a video')
        response = self.finish(token)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), ['The file contents do not match the file type.'])
        self.assertFalse(self.partial(token).exists())
        self.assertFalse(CourseMaterial.objects.exists())

    def test_finish_moves_and_creates_row_permissions_and_audit(self):
        token = self.fill(filename='dir/安全.MP4')
        source = self.partial(token)
        inode = source.stat().st_ino
        with patch('training.material_uploads.os.replace', wraps=os.replace) as replace:
            response = self.finish(token)
        self.assertEqual(response.status_code, 201, response.data)
        row = CourseMaterial.objects.get()
        self.assertEqual((row.title, row.filename, row.size, row.access, row.timing, row.position),
                         ('Video lesson', '安全.MP4', len(VIDEO), 'view', 'outside', 3))
        self.assertRegex(row.file_key, r'^[0-9a-f]{32}\.mp4$')
        dest = Path(self.files.name, 'materials', row.file_key)
        self.assertEqual(dest.read_bytes(), VIDEO)
        self.assertEqual(dest.stat().st_ino, inode)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o644)
        for directory in (dest.parent, source.parent, Path(self.files.name)):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
        replace.assert_called_once_with(source, dest)
        self.assertFalse(source.exists())
        event = AuditEvent.objects.get(action='course.material_created')
        self.assertEqual((event.actor_id, event.detail), (self.owner.pk, {'course': self.course.pk}))
        self.assertTrue(response.data['stream_url'])
        self.assertEqual(response.data['view_url'], '')
        self.assertEqual(self.finish(token).status_code, 400)
        self.assertEqual(self.manager.patch(self.base + f'materials/{row.pk}/', {'access': 'view'}, format='json').status_code, 200)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.manager.delete(self.base + f'materials/{row.pk}/').status_code, 204)
        self.assertFalse(dest.exists())

    def test_cancel_and_create_source_exclusivity_and_document_upload_refusal(self):
        token = self.fill()
        for extra in ({'url': 'https://example.test/video'}, {'url': ''},
                      {'file': SimpleUploadedFile('a.pdf', b'%PDF-1.7')}):
            response = self.manager.post(self.base + 'materials/', {'upload': token, 'title': 'Video', **extra},
                                         format='multipart')
            self.assertEqual(response.status_code, 400)
            self.assertTrue(self.partial(token).exists())
        self.assertEqual(self.manager.delete(self.uploads, {'upload': token}, format='json').status_code, 204)
        self.assertFalse(self.partial(token).exists())
        self.assertEqual(self.manager.delete(self.uploads, {'upload': token}, format='json').status_code, 204)
        for access in ('view', 'download'):
            response = self.manager.post(self.base + 'materials/', {'title': 'Video', 'access': access,
                'file': SimpleUploadedFile('a.mp4', VIDEO)}, format='multipart')
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), ['Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.'])

    def test_part_and_cancel_require_current_management_and_scheduled_course(self):
        token = self.start()
        self.assertEqual(self.part(token, 0, b'a', client=self.reader).status_code, 403)
        self.assertEqual(self.reader.delete(self.uploads, {'upload': token}, format='json').status_code, 403)
        self.course.delivery_mode = 'self_paced'; self.course.save()
        self.assertEqual(self.part(token, 0, b'a').status_code, 400)
        self.assertEqual(self.manager.delete(self.uploads, {'upload': token}, format='json').status_code, 400)
        self.assertEqual(self.finish(token).status_code, 400)
        self.assertEqual(self.partial(token).stat().st_size, 0)


class VideoReadHelpers(MaterialFixtures):
    def video(self, **changes):
        import uuid
        row = self.material(file_key=uuid.uuid4().hex + '.mp4', filename='Lesson.mp4', size=len(VIDEO), **changes)
        Path(self.files.name, 'materials', row.file_key).write_bytes(VIDEO)
        return row

    def read(self, client, row, suffix='stream/', expected=200, guest=False, **headers):
        base = f'/api/guest/materials/{row.pk}/' if guest else f'{self.base}materials/{row.pk}/'
        identities = Identity.objects.count()
        with CaptureQueriesContext(connection) as queries:
            response = client.get(base + suffix, **headers)
        self.assertEqual(response.status_code, expected, getattr(response, 'data', None))
        self.assertEqual(Identity.objects.count(), identities)
        self.assertFalse([q['sql'] for q in queries if q['sql'].lstrip().split()[0].upper()
                          in ('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'CREATE', 'ALTER', 'DROP')])
        return response


@override_settings(DEBUG=True, MATERIAL_ACCEL_PREFIX='')
class VideoReadTests(VideoReadHelpers, TestCase):
    def test_existing_video_streams_and_remains_manageable_when_uploads_disabled(self):
        row = self.video(access='view', timing='always')
        set_options(video_materials=False)
        listed = self.manager.get(self.base + 'materials/').data
        self.assertEqual(listed[0]['id'], row.pk)
        self.assertTrue(listed[0]['stream_url'])
        response = self.read(self.reader, row)
        self.assertEqual(b''.join(response.streaming_content), VIDEO)
        close_quietly(response)
        path = f'{self.base}materials/{row.pk}/'
        self.assertEqual(self.manager.patch(path, {'title': 'Renamed video'}, format='json').status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.title, 'Renamed video')
        self.assertEqual(self.manager.post(self.base + 'materials/', {'order': [row.pk]}, format='json').status_code, 200)
        row.refresh_from_db()
        self.assertEqual(row.position, 0)
        self.assertEqual(self.manager.delete(path).status_code, 204)
        self.assertFalse(self.course.materials.exists())

    def test_lists_and_own_quiz_recheck_all_states_and_accounts(self):
        outside = self.video(access='view', timing='outside')
        before = self.video(access='view', timing='before')
        later = self.video(access='download', timing='after')
        outsider = APIClient(); outsider.force_authenticate(User.objects.create_user('video-outsider'))
        self.read(outsider, outside, expected=403)
        self.assertEqual(outsider.get(self.base + 'materials/').status_code, 403)
        for row in (outside, before):
            close_quietly(self.read(self.reader, row))
            self.read(self.reader, row, 'view-status/', expected=204, HTTP_X_MATERIAL_VIEWER='1')
        self.assertFalse(Identity.objects.filter(user=self.learner).exists())
        # A manager's sitting must not close a learner's access.
        manager_attempt = self.attempt(identity=identity_for_user(self.owner))
        close_quietly(self.read(self.reader, outside))
        self.read(self.manager, outside, expected=403)
        manager_attempt.status = 'graded'; manager_attempt.save()
        attempt = None
        for current in ('before', 'during', 'after'):
            if current == 'during':
                attempt = self.attempt()
            if current == 'after':
                attempt.status = 'graded'; attempt.save()
            rows = {row['id']: row for row in self.reader.get(self.base + 'materials/').json()}
            for row in (outside, before, later):
                available = row == outside and current != 'during' or row == before and current == 'before' or row == later and current == 'after'
                if row == before and current != 'before':
                    self.assertNotIn(row.pk, rows)
                else:
                    item = rows[row.pk]
                    self.assertEqual(item['available'], available)
                    self.assertEqual(bool(item['stream_url']), available)
                    self.assertEqual(bool(item['view_status_url']), available)
                    self.assertEqual(bool(item['download_url']), available and row.access == 'download')
                    self.assertEqual(item['view_url'], '')
                    self.assertEqual(item['url'], '')
                    self.assertEqual(item['kind'], 'file')
                    self.assertNotIn('timing', item)
                response = self.read(self.reader, row, expected=200 if available else 403)
                close_quietly(response)
                self.read(self.reader, row, 'view-status/', expected=204 if available else 403, HTTP_X_MATERIAL_VIEWER='1')

    def test_manager_own_quiz_even_when_always_and_list_metadata(self):
        row = self.video(access='view', timing='before')
        item = self.manager.get(self.base + 'materials/').json()[0]
        self.assertTrue(item['stream_url']); self.assertTrue(item['download_url'])
        self.assertEqual(item['timing'], 'before')
        self.assertIn('created_by', item); self.assertIn('created_at', item)
        self.attempt(identity=identity_for_user(self.owner))
        item = self.manager.get(self.base + 'materials/').json()[0]
        self.assertEqual((item['state'], item['stream_url']), ('closed', ''))
        self.read(self.manager, row, expected=403)
        # Timing "always" remains unchanged: available, but manager loses download privilege.
        row.timing = 'always'; row.save()
        item = self.manager.get(self.base + 'materials/').json()[0]
        self.assertTrue(item['stream_url']); self.assertEqual(item['download_url'], '')
        self.read(self.manager, row, expected=403, HTTP_SEC_FETCH_DEST='document')
        self.read(self.manager, row, 'download/', expected=403)

    def test_ranges_bytes_and_headers(self):
        row = self.video(access='view')
        cases = [(None, 200, VIDEO, None), ('bytes=0-1', 206, VIDEO[:2], f'bytes 0-1/{len(VIDEO)}'),
                 ('bytes=7-', 206, VIDEO[7:], f'bytes 7-{len(VIDEO)-1}/{len(VIDEO)}'),
                 ('bytes=-5', 206, VIDEO[-5:], f'bytes {len(VIDEO)-5}-{len(VIDEO)-1}/{len(VIDEO)}'),
                 ('bytes=0-1,4-5', 200, VIDEO, None), ('bytes=900-', 416, b'', f'bytes */{len(VIDEO)}'),
                 ('bytes=-0', 416, b'', f'bytes */{len(VIDEO)}'),
                 ('bytes=5-2', 416, b'', f'bytes */{len(VIDEO)}'),
                 ('bytes=0-999', 206, VIDEO, f'bytes 0-{len(VIDEO)-1}/{len(VIDEO)}')]
        for value, status, content, content_range in cases:
            with self.subTest(value=value):
                response = self.read(self.reader, row, expected=status, **({'HTTP_RANGE': value} if value else {}))
                self.assertEqual(response['Content-Type'], 'video/mp4')
                self.assertEqual(response['Content-Disposition'], 'inline')
                self.assertEqual(response['Accept-Ranges'], 'bytes')
                self.assertEqual(response['Cache-Control'], 'private, no-store')
                self.assertEqual(response['Content-Length'], str(len(content)))
                self.assertEqual(response.get('Content-Range'), content_range)
                self.assertEqual(b''.join(response.streaming_content) if response.streaming else response.content, content)
        self.read(self.reader, row, 'view/', expected=404, HTTP_X_MATERIAL_VIEWER='1')
        self.read(self.reader, row, 'view-status/', expected=403)

    def test_range_larger_than_a_read_block_is_not_shortened(self):
        row = self.video()
        content = VIDEO * 4000
        Path(self.files.name, 'materials', row.file_key).write_bytes(content)
        response = self.read(self.reader, row, expected=206, HTTP_RANGE='bytes=3-180002')
        self.assertEqual(response['Content-Length'], '180000')
        self.assertEqual(response['Content-Range'], f'bytes 3-180002/{len(content)}')
        self.assertEqual(b''.join(response.streaming_content), content[3:180003])

    def test_fetch_destination_download_and_accel_have_same_authorization(self):
        row = self.video(access='view', timing='outside')
        for accel in ('', '/_material_media/'):
            with override_settings(MATERIAL_ACCEL_PREFIX=accel):
                self.read(self.reader, row, expected=403, HTTP_SEC_FETCH_DEST='document')
                self.read(self.reader, row, 'download/', expected=403)
                for client, dest in ((self.reader, None), (self.reader, 'video'), (self.manager, 'document')):
                    headers = {'HTTP_RANGE': 'bytes=0-1'}
                    if dest:
                        headers['HTTP_SEC_FETCH_DEST'] = dest
                    response = self.read(client, row, expected=200 if accel else 206, **headers)
                    self.assertEqual(response['Content-Type'], 'video/mp4')
                    self.assertEqual(response['Content-Disposition'], 'inline')
                    self.assertEqual(response.get('Accept-Ranges'), None if accel else 'bytes')
                    self.assertEqual(response['Cache-Control'], 'private, no-store')
                    if accel:
                        self.assertEqual(response.content, b'')
                        self.assertEqual(response['Content-Length'], '0')
                        self.assertEqual(response['X-Accel-Redirect'], accel + row.file_key)
                    close_quietly(response)
                row.access = 'download'; row.save()
                response = self.read(self.reader, row, HTTP_SEC_FETCH_DEST='document')
                close_quietly(response)
                response = self.read(self.reader, row, 'download/')
                self.assertTrue(response['Content-Disposition'].startswith('attachment;'))
                if accel:
                    self.assertEqual(response.content, b'')
                    self.assertEqual(response['X-Accel-Redirect'], accel + row.file_key)
                close_quietly(response)
                attempt = self.attempt(number=1 if not accel else 2)
                self.read(self.reader, row, expected=403)
                self.read(self.reader, row, 'view-status/', expected=403, HTTP_X_MATERIAL_VIEWER='1')
                attempt.status = 'graded'; attempt.save()
                row.access = 'view'; row.save()
        with override_settings(MATERIAL_ACCEL_PREFIX='/_material_media/'):
            bad = self.material(file_key='invalid.mp4')
            self.read(self.reader, bad, expected=404)
        for accel in ('', '/_material_media/'):
            with override_settings(MATERIAL_ACCEL_PREFIX=accel):
                Path(self.files.name, 'materials', row.file_key).unlink(missing_ok=True)
                self.read(self.reader, row, expected=404)
                self.read(self.reader, row, 'view-status/', expected=404, HTTP_X_MATERIAL_VIEWER='1')

    def test_general_and_personal_invitation_scope_and_quiz(self):
        row = self.video(access='view', timing='outside')
        client, link = self.general_guest()
        for personal in (False, True):
            if personal:
                Invitation.objects.filter(general=link).update(general=None)
            for accel in ('', '/_material_media/'):
                with override_settings(MATERIAL_ACCEL_PREFIX=accel):
                    data = client.get('/api/guest/exam/').json()['materials'][0]
                    self.assertTrue(data['stream_url']); self.assertTrue(data['view_status_url'])
                    self.assertEqual(data['training'], self.course.title)
                    close_quietly(self.read(client, row, guest=True))
                    response = self.read(client, row, expected=200 if accel else 206, guest=True, HTTP_RANGE='bytes=0-1')
                    if not accel:
                        self.assertEqual(b''.join(response.streaming_content), VIDEO[:2])
                    close_quietly(response)
                    self.read(client, row, 'view-status/', expected=204, guest=True, HTTP_X_MATERIAL_VIEWER='1')
                    self.read(client, row, 'download/', expected=403, guest=True)
                    self.read(client, row, expected=403, guest=True, HTTP_SEC_FETCH_DEST='document')
                    other = Course.objects.create(owner=self.owner, title='Unrelated video', published=True, delivery_mode='scheduled')
                    self.read(client, self.video(course=other), expected=404, guest=True)
                    attempt = self.attempt(number=10 + int(personal) * 2 + bool(accel))
                    self.read(client, row, expected=403, guest=True)
                    self.read(client, row, 'view-status/', expected=403, guest=True, HTTP_X_MATERIAL_VIEWER='1')
                    attempt.status = 'graded'; attempt.save()
                    close_quietly(self.read(client, row, guest=True))
                    row.timing = 'before'; row.save()
                    self.read(client, row, expected=403, guest=True)
                    row.timing = 'outside'; row.save()
            if not personal:
                link.materials = 'none'; link.save()
                self.assertEqual(client.get('/api/guest/exam/').json()['materials'], [])
                self.read(client, row, expected=404, guest=True)
                self.read(client, row, 'view-status/', expected=404, guest=True, HTTP_X_MATERIAL_VIEWER='1')
            # Start the next independent case before any quiz.
            self.exam.attempt_set.all().delete()


@override_settings(DEBUG=True, MATERIAL_ACCEL_PREFIX='', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class VideoTrainingLinkTests(VideoReadHelpers, TestCase):
    create_link = link_tests.TrainingLinkTests.create_link
    exchange = link_tests.TrainingLinkTests.exchange
    request_code = link_tests.TrainingLinkTests.request_code
    enter = link_tests.TrainingLinkTests.enter

    def test_training_link_scope_override_and_own_quiz_without_writes(self):
        row = self.video(access='view', timing='always')
        client, payload = self.enter(self.create_link(materials='outside'))
        self.assertTrue(payload['materials'][0]['stream_url'])
        visitor = TrainingLinkVisitor.objects.get()
        for accel in ('', '/_material_media/'):
            with override_settings(MATERIAL_ACCEL_PREFIX=accel):
                close_quietly(self.read(client, row, guest=True))
                self.read(client, row, 'view-status/', expected=204, guest=True, HTTP_X_MATERIAL_VIEWER='1')
                self.read(client, row, expected=403, guest=True, HTTP_SEC_FETCH_DEST='document')
                other = Course.objects.create(owner=self.owner, title='Outside link', published=True, delivery_mode='scheduled')
                self.read(client, self.video(course=other), expected=404, guest=True)
                attempt = self.attempt(identity=visitor.identity, number=1 if not accel else 2)
                self.read(client, row, expected=403, guest=True)
                data = client.get('/api/guest/training/').json()['materials'][0]
                self.assertEqual((data['state'], data['stream_url'], data['view_status_url']), ('during', '', ''))
                attempt.status = 'graded'; attempt.save()
                close_quietly(self.read(client, row, guest=True))
                visitor.link.materials = 'before'; visitor.link.save()
                self.read(client, row, expected=403, guest=True)
                visitor.link.materials = 'outside'; visitor.link.save()
        visitor.link.revoked = True; visitor.link.save()
        self.read(client, row, expected=403, guest=True)
