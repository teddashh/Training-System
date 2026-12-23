from uuid import uuid4

from django.test import TestCase

from ._test_helpers import APIClient
from .models import Course, CourseAssessment, CourseMaterial, Enrollment, Exam, User


class NativeLessonTests(TestCase):
    def setUp(self):
        self.teacher = User.objects.create_user('teacher', role='instructor')
        self.learner = User.objects.create_user('learner')
        self.course = Course.objects.create(owner=self.teacher, published=True, title='Training',
                                            blocks=[{'type': 'heading', 'text': 'Workshop'}])
        self.client = APIClient()
        self.client.force_authenticate(self.teacher)
        self.student = APIClient()
        self.student.force_authenticate(self.learner)
        self.row = Enrollment.objects.create(user=self.learner, course=self.course, status='approved')
        self.path = f'/api/courses/{self.course.id}/'
        self.url = self.path + 'lessons/'
        self.video = CourseMaterial.objects.create(course=self.course, title='Clip', file_key='clip.mp4',
                                                   filename='clip.mp4', access='view')
        self.link = CourseMaterial.objects.create(course=self.course, title='Manual', url='https://example.com')
        self.exam = Exam.objects.create(owner=self.teacher, title='Test', published=True, audience='all')
        CourseAssessment.objects.create(course=self.course, exam=self.exam)
        self.marker = {'at': 5, 'title': 'Check', 'question': 'Which tool?', 'choices': ['A', 'B'], 'answer': 1}
        self.lesson = {'title': 'Controls', 'module': 'Equipment', 'published': True, 'video': self.video.pk,
                       'resources': [self.link.pk], 'exam': self.exam.pk,
                       'markers': [self.marker, {'at': 0, 'title': 'Setup'}]}

    def save(self, data=None, status=200):
        res = self.client.post(self.url, self.lesson if data is None else data, format='json')
        self.assertEqual(res.status_code, status, res.content[:200])
        return res.data

    def test_publish_reorder_edit_and_preserve_privacy(self):
        initial = self.client.get(self.url)
        self.assertEqual(initial.status_code, 200)
        section = initial.data['sections'][0]['id']
        first = self.save({**self.lesson, 'section': section})['lessons'][0]
        self.assertEqual([m['at'] for m in first['markers']], [0, 5])
        second = self.save({'title': 'Draft', 'module': 'Practice'})['lessons'][1]
        ids = [first['id'], second['id']]
        self.save({'order': [ids[0]]}, 400)
        moved = self.save({'order': ids[::-1], 'previous': ids})
        self.assertEqual(moved['lessons'][0]['id'], second['id'])
        self.save({'order': ids[::-1], 'previous': ids}, 409)
        published = self.student.get(self.url).data
        self.assertEqual(len(published['lessons']), 1)
        self.assertNotIn('answer', published['lessons'][0]['markers'][1])
        self.assertEqual(published['lessons'][0]['exam'], self.exam.id)
        self.assertFalse(next(m for m in published['materials'] if m['id'] == self.video.id)['download_url'])
        self.assertEqual(self.student.post(self.url, self.lesson, format='json').status_code, 403)
        self.save({**first, 'title': 'Updated'})
        self.save({**first, 'title': 'Stale'}, 409)
        self.save({'delete': second['id'], 'revision': second['revision']})
        self.assertEqual(len(self.client.get(self.url).data['lessons']), 1)

    def test_cross_course_and_malformed_inputs_never_partially_save(self):
        other = Course.objects.create(title='Other', owner=self.teacher)
        file = CourseMaterial.objects.create(course=other, title='Other', file_key='other.mp4')
        exam = Exam.objects.create(title='Not linked', owner=self.teacher)
        for change in [{'video': file.id}, {'video': self.link.pk}, {'resources': [file.id]},
                       {'exam': exam.id}, {'section': 'xxx'}, {'video': None},
                       {'markers': [self.marker, self.marker]}, {'markers': [{**self.marker, 'at': -1}]},
                       {'markers': [{**self.marker, 'answer': 3}]}, {'markers': [{**self.marker, 'choices': ['A', ' a ']}]}]:
            self.save({**self.lesson, **change}, 400)
        self.assertEqual(self.client.get(self.url).data['lessons'], [])

    def test_self_paced_files_require_a_published_lesson_and_approved_enrollment(self):
        self.assertEqual(self.student.get(self.path + 'materials/').status_code, 403)
        draft = self.save({**self.lesson, 'published': False})['lessons'][0]
        self.assertEqual(self.student.get(self.path + 'materials/').data, [])
        self.save({**draft, 'published': True})
        self.assertEqual(len(self.student.get(self.path + 'materials/').data), 2)
        hidden = self.client.post(self.path + 'materials/', {'title': 'Draft only', 'url': 'https://example.com/private'})
        self.assertEqual(hidden.status_code, 201)
        self.assertNotIn('Draft only', str(self.student.get(self.url).data))
        self.assertEqual(self.student.get(self.path + f'materials/{hidden.data["id"]}/download/').status_code, 403)
        self.assertEqual(self.client.delete(self.path + f'materials/{self.video.pk}/').status_code, 400)
        self.row.status = 'removed'
        self.row.save()
        for path in [self.url, self.path + 'materials/', self.path + f'materials/{self.video.pk}/stream/']:
            self.assertEqual(self.student.get(path).status_code, 403)

    def test_watch_checkpoint_resume_and_lesson_completion_update_native_progress(self):
        lesson = self.save()['lessons'][0]
        endpoint = self.url + str(lesson['id']) + '/activity/'
        def send(kind, status=200, **fields):
            response = self.student.post(endpoint, {'kind': kind, 'revision': 1, **fields}, format='json')
            self.assertEqual(response.status_code, status, response.content[:160])
            return response.data

        # "Complete all" on legacy blocks never passes active video checks.
        self.assertEqual(self.student.post(self.path + 'complete/').data['progress'], 50)
        send('complete', 400)
        send('answer', 400, at=8, option=1, attempt=1)
        send('answer', 400, at=5, option=3, attempt=1)
        watch = {'session': str(uuid4()), 'duration_ms': 9000,
                 'watched_ms': 5000, 'sequence': 1, 'position_ms': 5000}
        send('watch', **watch)
        send('watch', **watch)
        send('watch', 400, **{**watch, 'position_ms': 9001})
        wrong = send('answer', at=5, option=0, attempt=1)
        self.assertEqual(wrong['answers']['5'], {'attempts': 1, 'correct': False})
        self.assertEqual(send('answer', at=5, option=0, attempt=1), wrong)
        self.assertFalse(send('answer', at=5, option=1, attempt=1)['answers']['5']['correct'])
        send('answer', at=5, option=1, attempt=2)
        send('complete', 400)
        state = self.student.get(self.url).data['lessons'][0]
        self.assertEqual(state['position_ms'], 5000)
        self.assertNotIn('answer', state['markers'][1])
        send('watch', **{**watch, 'sequence': 2, 'position_ms': 9000, 'watched_ms': 8600})
        self.assertTrue(send('watch', **watch)['finished_video'])
        self.assertEqual(send('complete')['progress'], 100)
        self.assertTrue(send('complete')['completed'])
        self.assertTrue(self.student.get(self.path + 'grades/?mine=1').data['rows'][0]['modules'][-1]['completed'])
        stats = self.url + str(lesson['id']) + '/statistics/'
        self.assertEqual(self.student.get(stats).status_code, 403)
        report = self.client.get(stats).data
        self.assertEqual(report['total'], 1)
        self.assertEqual(report['results'][0]['sessions'], 1)
        self.assertEqual(report['results'][0]['watched_ms'], 8600)
        self.assertEqual(report['results'][0]['answers']['5'], {'attempts': 2, 'correct': True})
        history = self.client.get(stats, {'learner': self.learner.id}).data
        self.assertEqual(history['results'][0]['position_ms'], 9000)
        self.assertNotIn(watch['session'], str(history))
        self.assertIn(b'8600', self.client.get(stats, {'csv': '1'}).content)
        self.save({'delete': lesson['id'], 'revision': 1}, 400)
        self.save({**lesson, 'body': 'Changed content'})
        send('complete', 409)
        self.assertFalse(self.student.get(self.url).data['lessons'][0]['completed'])
        self.row.status = 'removed'
        self.row.save()
        send('watch', 403, **watch)

    def test_video_timing_hides_chapters_and_protects_every_event(self):
        self.video.timing = 'after'
        self.video.save()
        lesson = self.save()['lessons'][0]
        state = self.student.get(self.url).data['lessons'][0]
        self.assertFalse(state['markers'])
        self.assertTrue(state['video_locked'])
        endpoint = self.url + str(lesson['id']) + '/activity/'
        for kind in ['answer', 'complete', 'watch']:
            self.assertEqual(self.student.post(endpoint, {'kind': kind, 'revision': 1}, format='json').status_code, 403)

    def test_plain_lesson_completes_a_course_without_blocks(self):
        self.course.blocks = []
        self.course.save()
        row = self.save({'title': 'Practice', 'body': 'Test the controls.', 'module': 'Review', 'published': True})['lessons'][0]
        self.assertTrue(self.student.post(self.path + 'content/').data['has_lessons'])
        result = self.student.post(self.url + str(row['id']) + '/activity/',
                                   {'kind': 'complete', 'revision': row['revision']}, format='json')
        self.assertEqual(result.data['progress'], 100)

    def test_duplicate_remaps_resources_without_activity_and_scorm_cannot_mask_lessons(self):
        from .duplication import duplicate_course
        lesson = self.save({**self.lesson, 'video': None, 'markers': []})['lessons'][0]
        self.student.post(self.url + str(lesson['id']) + '/activity/',
                          {'kind': 'complete', 'revision': 1}, format='json')
        self.video.delete()
        copy, exams = duplicate_course(self.course, {self.exam.id: self.exam}, self.teacher, [])
        copied = copy.lessons.get()
        self.assertEqual(copied.exam_id, exams[0]['id'])
        self.assertEqual(copied.resources.get().course_id, copy.id)
        self.assertFalse(copied.studies.exists())
        self.assertTrue(self.course.lessons.get().studies.exists())
        admin = User.objects.create_user('admin', role='admin')
        self.client.force_authenticate(admin)
        denied = self.client.post(self.path + 'upload/', {}, format='multipart')
        self.assertIn('native lessons', str(denied.data))
