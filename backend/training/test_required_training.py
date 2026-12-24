"""Contract tests for creating a dedicated mandatory training pair."""
from django.test import TestCase

from ._test_helpers import APIClient
from .curriculum import catalogue
from .models import Course, CourseAssessment, Enrollment, Exam, GeneralInvitation, User


class RequiredTrainingTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.author = User.objects.create_user('author', role='admin')
        self.client.force_authenticate(self.author)
        self.course = Course.objects.create(owner=self.author, title='Workshop', published=True)
        self.other = Course.objects.create(owner=self.author, title='Different course')
        self.path = f'/api/courses/{self.course.pk}/assessments/'
        self.data = {
            'title': 'Final', 'audience': 'course', 'style': 'standard', 'published': False,
            'courses': [self.course.pk], 'required_training': True,
            'questions': [{'type': 'single', 'description': 'Which?', 'options': ['A', 'B'],
                           'solution': [0], 'points': 100, 'position': 0}],
        }

    def create(self, **changes):
        return self.client.post('/api/exams/', {**self.data, **changes}, format='json')

    def test_required_import_is_atomic_and_exclusive(self):
        for changes in ({'release_after_completion': True}, {'published': True}, {'questions': []},
                        {'audience': 'all'}, {'courses': [self.course.pk, self.other.pk]}):
            self.assertEqual(self.create(**changes).status_code, 400)
        self.assertFalse(Exam.objects.exists())
        self.assertEqual(self.create().status_code, 201)
        link = CourseAssessment.objects.get()
        self.assertEqual(link.release, 'required')
        self.assertFalse(link.exam.published)
        path = f'/api/exams/{link.exam_id}/'
        for changes in ({'courses': []}, {'course': self.other.pk}, {'audience': 'all'}, {'required_training': False}):
            self.assertEqual(self.client.patch(path, changes, format='json').status_code, 400)
        self.assertEqual(self.client.patch(path, {'published': True}, format='json').status_code, 200)
        for url, title in ((path, 'Final'), (f'/api/courses/{self.course.pk}/', self.course.title)):
            self.assertEqual(self.client.delete(url, {'confirm_title': title}, format='json').status_code, 400)
        for action in ({'release': 'immediate'}, {'attach': False}):
            result = self.client.post(self.path, {'exam': link.exam_id, **action}, format='json')
            self.assertEqual(result.status_code, 400)
        self.assertEqual(self.client.post(f'/api/courses/{self.other.pk}/assessments/',
                                          {'exam': link.exam_id}, format='json').status_code, 400)

    def test_make_a_draft_required_then_remove_before_publication(self):
        exam = self.create(required_training=False).data['id']
        for mode in ('required', 'after_completion', 'required'):
            result = self.client.patch(self.path, {'exam': exam, 'release': mode}, format='json')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data['linked'][0]['release'], mode)
        url = f'/api/courses/{self.course.pk}/'
        self.assertEqual(self.client.patch(url, {'delivery_mode': 'scheduled'}, format='json').status_code, 400)
        self.client.patch(f'/api/exams/{exam}/', {'published': True}, format='json')
        self.assertEqual(self.client.patch(self.path, {'exam': exam, 'release': 'immediate'}, format='json').status_code, 400)
        user = User.objects.create_user('learner')
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get(url).data['assessments'], [])
        Enrollment.objects.create(user=user, course=self.course, status='approved')
        locked = self.client.get(url).data['assessments'][0]
        self.assertFalse(locked['available_to_me'])
        self.assertEqual(locked['release'], 'required')
        self.assertNotIn('questions', locked)

    def test_prior_invitation_locks_draft_even_after_unpublishing(self):
        exam = self.create(required_training=False).data['id']
        GeneralInvitation.objects.create(exam_id=exam, created_by=self.author, token_hash='a' * 64)
        self.assertTrue(self.client.get(self.path).data['linked'][0]['requirement_locked'])
        change = self.client.patch(self.path, {'exam': exam, 'release': 'required'}, format='json')
        self.assertEqual(change.status_code, 400)
        self.assertEqual(CourseAssessment.objects.get().release, 'immediate')

    def test_regional_opt_in_is_draft_only_and_idempotent(self):
        for country in ('TW', 'US'):
            data = {'country': country, 'ids': [catalogue(country)[0]['id']], 'required_training': True}
            for enabled in (True, False):
                data['required_training'] = enabled
                self.assertEqual(self.client.post('/api/settings/curriculum/', data, format='json').status_code, 200)
        self.assertEqual(CourseAssessment.objects.filter(release='required', course__published=False,
                                                         exam__published=False).count(), 2)
