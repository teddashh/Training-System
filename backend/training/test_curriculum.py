from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from ._test_helpers import APIClient
from .models import AuditEvent, Course, Enrollment, Exam, OutboundEmail, User

URL = '/api/settings/curriculum/'


class CurriculumTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user('owner', role='admin')
        self.client.force_authenticate(self.owner)

    def install(self, country, ids):
        return self.client.post(URL, {'country': country, 'ids': ids}, format='json')

    def test_admin_only_and_invalid_requests_do_not_create_drafts(self):
        for country, ids in [('US', []), ('us', ['x']), ('TW', ['shift-handover', 'x']),
                             ('TW', ['shift-handover'] * 2), ([], [{}]), ('US', [[]])]:
            self.assertEqual(self.install(country, ids).status_code, 400)
        for role in ('learner', 'training_admin', 'instructor'):
            self.client.force_authenticate(User.objects.create_user(role, role=role))
            self.assertEqual(self.client.get(URL, {'country': 'TW'}).status_code, 403)
            self.assertEqual(self.install('TW', ['shift-handover']).status_code, 403)
        self.assertFalse(Course.objects.exists())

    def test_install_both_packs_creates_only_linked_versioned_drafts(self):
        for country in ('TW', 'US'):
            response = self.client.get(URL, {'country': country})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Cache-Control'], 'no-store')
            items = response.data['items']
            self.assertEqual(len(items), 12)
            ids = [item['id'] for item in items]
            self.assertEqual(self.install(country, ids).data['created'], 12)
            for item in items:
                course = Course.objects.get(title=item['title'])
                self.assertEqual(course.owner, self.owner)
                self.assertFalse(course.published)
                self.assertEqual(course.current_version, 1)
                self.assertEqual(len(course.blocks), 6)
                exam = course.assessments.get()
                self.assertEqual(exam.course_id, course.pk)
                self.assertFalse(exam.published)
                self.assertEqual(exam.audience, 'course')
                self.assertEqual(course.assessment_links.get().release, 'after_completion')
                self.assertEqual(exam.style, 'standard')
                self.assertTrue(exam.shuffle_questions)
                self.assertEqual(exam.current_version, 1)
                self.assertEqual(exam.questions.count(), 5)
                for q, expected in zip(exam.questions.all(), item['questions'], strict=True):
                    self.assertEqual(q.options, expected['choices'])
                    self.assertEqual(q.explanation, expected['explanation'])
                    self.assertEqual(q.solution, [expected['answer']])
            course.title = 'Edited'
            course.save()
            self.assertEqual(self.install(country, ids).data['created'], 0)
            course.refresh_from_db()
            self.assertEqual(course.title, 'Edited')
        self.assertEqual(Exam.objects.count(), 24)
        self.assertFalse(Enrollment.objects.exists())
        self.assertFalse(OutboundEmail.objects.exists())

    def test_catalogue_links_follow_edits_and_detachments_without_reinstalling(self):
        key = 'shift-handover'
        response = self.install('TW', [key])
        course = Course.objects.get()
        exam = Exam.objects.get()
        self.assertEqual(response.data['records'][key], {
            'id': course.id, 'title': course.title, 'published': False,
            'exams': [{'id': exam.id, 'title': exam.title, 'published': False}],
        })
        course.title = 'Handover (revised)'
        course.save()
        exam.title = 'Revised quiz'
        exam.save()
        extra = Exam.objects.create(owner=self.owner, title='Second quiz', published=True)
        course.assessment_links.create(exam=extra)
        with CaptureQueriesContext(connection) as captured:
            data = self.client.get(URL, {'country': 'TW'}).data
        self.assertEqual(sum('SELECT' in q['sql'] and 'training_systemsettings' not in q['sql'] for q in captured), 1)
        self.assertEqual(data['records'][key]['title'], course.title)
        self.assertEqual([row['title'] for row in data['records'][key]['exams']], [exam.title, extra.title])
        self.assertTrue(data['records'][key]['exams'][1]['published'])
        self.assertEqual(self.client.get(URL, {'country': 'US'}).data['records'], {})
        course.assessment_links.all().delete()
        data = self.install('TW', [key]).data
        self.assertEqual(data['created'], 0)
        self.assertEqual(data['records'][key]['exams'], [])
        self.assertEqual(data['installed'], [key])

    def test_atomic_even_when_audit_fails(self):
        with patch('training.curriculum.audit', side_effect=RuntimeError('failed')), self.assertRaises(RuntimeError):
            self.install('TW', ['shift-handover'])
        self.assertFalse(Course.objects.exists())
        self.assertFalse(Exam.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action='course.created').exists())

    def test_learner_takes_a_published_quiz_with_shuffled_choices(self):
        self.install('TW', ['shift-handover'])
        course, exam = Course.objects.get(), Exam.objects.get()
        learner = User.objects.create_user('trainee')
        url = f'/api/exams/{exam.pk}/'
        course_url = f'/api/courses/{course.pk}/'
        for path in (course_url, url):
            published = self.client.patch(path, {'published': True}, format='json')
            self.assertEqual(published.status_code, 200, published.data)
        self.client.force_authenticate(learner)
        self.assertEqual(self.client.post(url + 'start/').status_code, 404)
        self.assertEqual(self.client.post(course_url + 'enroll/').status_code, 200)
        self.assertEqual(self.client.get(course_url).data['blocks'], course.blocks)
        self.assertEqual(self.client.post(url + 'start/').status_code, 404)
        self.assertEqual(self.client.post(course_url + 'complete/', {}, format='json').data['progress'], 100)
        attempt = self.client.post(url + 'start/', {}, format='json').data
        key = {q.pk: q.options[q.solution[0]] for q in exam.questions.all()}
        answers = {}
        for q in attempt['questions']:
            self.assertNotIn('solution', q)
            answers[str(q['id'])] = q['options'].index(key[q['id']])
        result = self.client.post(f"/api/attempts/{attempt['id']}/", {'answers': answers}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['score'], 100)

    def test_repeating_a_whole_pack_uses_one_lookup_and_no_writes(self):
        from .curriculum import catalogue, install
        items = catalogue('TW')
        self.assertEqual(install('TW', items, self.owner), 12)
        with CaptureQueriesContext(connection) as captured:
            self.assertEqual(install('TW', items, self.owner), 0)
        verbs = [q['sql'].split()[0] for q in captured]
        self.assertEqual(verbs.count('SELECT'), 1)
        self.assertFalse({'INSERT', 'UPDATE', 'DELETE'}.intersection(verbs))

    def test_explanation_is_frozen_only_for_permitted_graded_review(self):
        self.install('TW', ['quality-hold'])
        course, exam = Course.objects.get(), Exam.objects.get()
        course.published = exam.published = True
        course.save()
        exam.save()
        learner = User.objects.create_user('reader')
        self.client.force_authenticate(learner)
        self.client.post(f'/api/courses/{course.pk}/enroll/')
        self.assertEqual(self.client.post(f'/api/courses/{course.pk}/complete/', {}, format='json').status_code, 200)
        paper = self.client.post(f'/api/exams/{exam.pk}/start/', {}, format='json').data
        self.assertTrue(all('explanation' not in q for q in paper['questions']))
        expected = {q.pk: q.explanation for q in exam.questions.all()}
        self.assertTrue(all(expected.values()))
        exam.questions.update(explanation='later revision')
        path = f"/api/attempts/{paper['id']}/"
        result = self.client.post(path, {'answers': {}}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertEqual({q['id']: q['explanation'] for q in result.data['questions']}, expected)
        self.assertTrue(all('solution' not in q for q in result.data['questions']))
        exam.allow_response_review = False
        exam.save()
        self.assertEqual(self.client.get(path).data['questions'], [])
