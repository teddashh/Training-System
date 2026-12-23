"""Offline course transfers use a temporary media tree and synthetic records."""
import json
import zipfile
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from ._test_helpers import APIClient, set_options
from .models import (
    Course,
    CourseAssessment,
    CourseLesson,
    CourseMaterial,
    Enrollment,
    Exam,
    User,
)


class PortableCoursesTests(TestCase):
    def setUp(self):
        set_options(duplicate=True, video_materials=True)
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=root.name))
        self.media = Path(root.name) / 'materials'
        self.media.mkdir()
        self.owner = User.objects.create_user('mentor', role='instructor')
        self.other = User.objects.create_user('elsewhere', role='instructor')
        self.student = User.objects.create_user('participant')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.source = Course.objects.create(owner=self.owner, title='Safety [1]', description='A <b>start</b>',
            blocks=[{'type': 'heading', 'text': 'Before use'}, {'type': 'callout', 'text': 'Read first.'}],
            published=True, registration_key='private-code')
        self.url = f'/api/courses/{self.source.pk}/portable/'
        Enrollment.objects.create(course=self.source, user=self.student, status='approved')
        self.exam = Exam.objects.create(owner=self.owner, title='Knowledge check', description='Private grading',
                                        audience='course')
        CourseAssessment.objects.create(course=self.source, exam=self.exam)
        self.manual = CourseMaterial.objects.create(course=self.source, title='Setup',
            filename='流程.pdf', file_key='private.pdf', size=9)
        (self.media / self.manual.file_key).write_bytes(b'%PDF-test')
        self.link = CourseMaterial.objects.create(course=self.source, title='Reference', url='https://example.org/')
        self.lesson = CourseLesson.objects.create(position=1, course=self.source, title='Prepare', body='Bring PPE.',
            module='Setup', published=True, exam=self.exam)
        self.lesson.resources.set([self.manual, self.link])

    def download(self, kind='zip'):
        response = self.client.get(self.url, {'kind': kind})
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertIn('attachment', response.headers['Content-Disposition'])
        return b''.join(response.streaming_content) if response.streaming else response.content

    def test_zip_indices_offline_files_and_plain_markdown(self):
        raw = self.download()
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            self.assertEqual(set(archive.namelist()), {'course.json', 'README.md', 'files/1.pdf'})
            self.assertEqual(archive.read('files/1.pdf'), b'%PDF-test')
            manifest = json.loads(archive.read('course.json'))
            self.assertEqual(manifest['lessons'][0]['exam'], 1)
            self.assertEqual(manifest['lessons'][0]['resources'], [1, 2])
            self.assertEqual(manifest['materials'][1]['url'], self.link.url)
            self.assertIn(b'(files/1.pdf)', archive.read('README.md'))
            for content in (archive.read('course.json'), archive.read('README.md')):
                for phrase in (b'participant', b'private-code', b'private.pdf', b'Private grading', b'owner'):
                    self.assertNotIn(phrase, content)
        md = self.download('markdown')
        self.assertIn(b'## Before use', md)
        self.assertIn(b'#### Prepare', md)
        self.assertNotIn(b'<b>', md)
        self.assertNotIn(self.link.url.encode(), md)

    def test_authority_and_restricted_content_fail_closed(self):
        for actor in (self.other, self.student):
            self.client.force_authenticate(actor)
            self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.force_authenticate(self.owner)
        Exam.objects.filter(pk=self.exam.pk).update(owner=self.other)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        Exam.objects.filter(pk=self.exam.pk).update(owner=self.owner)
        for field, value in [('access', 'view'), ('timing', 'after')]:
            CourseMaterial.objects.filter(pk=self.manual.pk).update(**{field: value})
            self.assertEqual(self.client.get(self.url).status_code, 403)
            self.manual.save()
        self.source.hidden = True
        self.source.save()
        self.assertEqual(self.client.get(self.url, {'kind': 'markdown'}).status_code, 403)
        set_options(duplicate=False)
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_storage_keys_never_escape_the_media_directory(self):
        self.assertEqual(self.client.get(self.url, {'kind': 'html'}).status_code, 400)
        for key in ['../hidden.pdf', '/hidden.pdf', 'missing.pdf', 'private.exe']:
            CourseMaterial.objects.filter(pk=self.manual.pk).update(file_key=key)
            self.assertEqual(self.client.get(self.url).status_code, 400)

    def transfer(self, raw, name='course.zip', status=200, **fields):
        response = self.client.post('/api/courses/restore/', {
            'file': SimpleUploadedFile(name, raw), **fields}, format='multipart')
        self.assertEqual(response.status_code, status, response.content[:200])
        return response.data

    def test_signed_preview_and_draft_restore_with_exam_remap_and_independent_files(self):
        video = CourseMaterial.objects.create(course=self.source, title='Tour', filename='Tour.mp4',
            file_key='private.mp4', size=12)
        (self.media / video.file_key).write_bytes(b'....ftypisom')
        self.lesson.video = video
        self.lesson.markers = [{'at': 1, 'title': 'Check', 'question': 'Ready?', 'choices': ['Yes', 'No'], 'answer': 0}]
        self.lesson.save()
        CourseAssessment.objects.filter(course=self.source).update(release='after_completion')
        mapped = Exam.objects.create(title='Mapped', owner=self.owner, audience='course')
        foreign = Exam.objects.create(title='Not mine', owner=self.other)
        raw = self.download()
        preview = self.transfer(raw)
        self.assertEqual(preview['exams'], [self.exam.title])
        self.assertNotIn(foreign.title, str(preview))
        self.assertNotIn('answer', str(preview))
        self.assertEqual(Course.objects.count(), 1)
        self.assertEqual(len(list(self.media.iterdir())), 2)
        token = preview['preview']
        for bad in ([], [foreign.pk], ['invalid'], [True]):
            self.transfer(raw, status=400, preview=token, mapping=json.dumps(bad))
        self.transfer(raw, status=400, preview=token+'x', mapping='[null]')
        self.client.force_authenticate(self.other)
        self.transfer(raw, status=400, preview=token, mapping='[null]')
        self.client.force_authenticate(self.student)
        self.transfer(raw, status=403)
        self.client.force_authenticate(self.owner)
        self.assertEqual(Course.objects.count(), 1)
        result = self.transfer(raw, status=201, preview=token, mapping=json.dumps([mapped.pk]))
        draft = Course.objects.get(pk=result['id'])
        self.assertFalse(draft.published)
        self.assertEqual(draft.owner, self.owner)
        self.assertEqual(draft.blocks, self.source.blocks)
        self.assertFalse(draft.enrollments.exists())
        self.assertFalse(draft.registration_key)
        self.assertEqual(draft.assessments.get(), mapped)
        self.assertEqual(draft.assessment_links.get().release, 'after_completion')
        lesson = draft.lessons.get()
        self.assertFalse(lesson.published)
        self.assertEqual(lesson.exam, mapped)
        self.assertEqual(lesson.markers, self.lesson.markers)
        self.assertNotEqual(lesson.video_id, video.pk)
        self.assertEqual(lesson.resources.get(url=self.link.url).course, draft)
        copied = lesson.resources.get(filename=self.manual.filename)
        self.assertNotEqual(copied.file_key, self.manual.file_key)
        self.assertEqual((self.media / copied.file_key).read_bytes(), b'%PDF-test')
        self.assertTrue(draft.versions.exists())
        self.assertFalse(Exam.objects.get(pk=mapped.pk).published)

    def test_markdown_uploads_are_text_only_and_bound_to_the_previewed_file(self):
        source = self.download('markdown')
        self.transfer(b'No title', 'title.md', 400)
        self.transfer(b'# Title\x00', 'title.md', 400)
        preview = self.transfer(source, 'title.md')
        token = preview['preview']
        self.transfer(source+b' changed', 'title.md', 400, preview=token, mapping='[]')
        result = self.transfer(source, 'title.md', 201, preview=token, mapping='[]')
        draft = Course.objects.get(pk=result['id'])
        self.assertEqual(draft.title, self.source.title)
        self.assertEqual(draft.description, self.source.description)
        self.assertEqual(draft.blocks, self.source.blocks)
        self.assertEqual(draft.lessons.get().body, self.lesson.body)
        self.assertFalse(draft.materials.exists())
        self.assertFalse(draft.assessments.exists())

    def test_path_size_compression_and_reference_guards(self):
        with zipfile.ZipFile(BytesIO(self.download())) as archive:
            items = {name: archive.read(name) for name in archive.namelist()}

        def pack(**changes):
            stream = BytesIO()
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                for name, value in {**items, **changes}.items():
                    archive.writestr(name, value)
            return stream.getvalue()

        self.transfer(pack())
        self.transfer(b'not a zip', status=400)
        for path in ('../bad', '/root.pdf', 'files\\1.pdf', 'files/../bad.pdf', 'script.js', 'FILES/1.PDF'):
            self.transfer(pack(**{path: b'bad'}), status=400)
        for change in ({'README.md': b'x'*500000}, {'files/1.pdf': b'MZxxxx'}, {'course.json': b'{"title":1,"title":2}'}):
            self.transfer(pack(**change), status=400)
        for name in ('../../bad.pdf', 'bad.exe', '.bad.pdf', 'bad\nfile.pdf'):
            data = json.loads(items['course.json'])
            data['materials'][0]['filename'] = name
            self.transfer(pack(**{'course.json': json.dumps(data)}), status=400)
        for change in ({'id': 7}, {'video': 1}, {'resources': [45]}, {'exam': 2}, {'published': True}, {'section': '#bad'}):
            data = json.loads(items['course.json'])
            data['lessons'][0].update(change)
            self.transfer(pack(**{'course.json': json.dumps(data)}), status=400)
        self.assertEqual(Course.objects.count(), 1)

    def test_cleanup_on_write_failure_and_mapping_skip(self):
        raw = self.download()
        preview = self.transfer(raw)['preview']
        with patch('training.portable_courses.audit', side_effect=OSError):
            self.transfer(raw, status=400, preview=preview, mapping='[null]')
        self.assertEqual(len(list(self.media.iterdir())), 1)
        self.assertEqual(Course.objects.count(), 1)
        draft = self.transfer(raw, status=201, preview=preview, mapping='[null]')
        self.assertIsNone(Course.objects.get(pk=draft['id']).lessons.get().exam)

    def test_zip_links_are_rejected_even_if_the_name_is_expected(self):
        raw = self.download()
        out = BytesIO()
        with zipfile.ZipFile(BytesIO(raw)) as archive, zipfile.ZipFile(out, 'w') as forged:
            for name in archive.namelist():
                info = zipfile.ZipInfo(name)
                if name == 'files/1.pdf':
                    info.external_attr = 0o120777 << 16
                forged.writestr(info, archive.read(name))
        self.transfer(out.getvalue(), status=400)
        self.transfer(raw[:-2], status=400)
        self.transfer(raw, 'backup.exe', status=400)
        self.transfer(raw, '.hidden.zip', status=400)
        self.transfer(raw.replace(b'%PDF-test', b'%PDF-fake'), status=400)
        self.transfer(b'# T\n### Empty module', 'lesson.md', status=400)
        self.transfer(b'# T\n## Heading\n' + b'X\n'*101, 'lesson.md', status=400)
        self.assertEqual(Course.objects.count(), 1)

    def test_detached_exam_and_changed_section_never_break_or_cross_course_exports(self):
        CourseAssessment.objects.filter(course=self.source, exam=self.exam).delete()
        Exam.objects.filter(pk=self.exam.pk).update(owner=self.other)
        raw = self.download()
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            data = json.loads(archive.read('course.json'))
            self.assertIsNone(data['lessons'][0]['exam'])
            self.assertEqual(data['exams'], [])
        self.lesson.section = 'stale-key'
        self.lesson.save()
        preview = self.transfer(self.download())
        self.assertEqual(preview['lessons'], [self.lesson.title])
        blocks = [{'type': 'text', 'text': 'First standalone paragraph.'}]
        self.source.blocks = blocks
        self.source.description = ''
        self.source.save()
        md = self.download('markdown')
        checked = self.transfer(md, 'lesson.md')
        draft = self.transfer(md, 'lesson.md', 201, preview=checked['preview'], mapping='[]')
        self.assertEqual(Course.objects.get(pk=draft['id']).blocks, blocks)
