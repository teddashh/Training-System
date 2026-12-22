from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from ._test_helpers import APIClient
from .models import Attempt, AttemptBudget, BankQuestion, Exam, Question, User


class PracticeTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user('author', role='instructor')
        self.student = User.objects.create_user('participant')
        self.client.force_authenticate(self.owner)
        self.exam = Exam.objects.create(owner=self.owner, title='Line changeover', published=True)
        Question.objects.create(exam=self.exam, description='Official only', type='single',
                                options=['A', 'B'], solution=[0])
        self.question = BankQuestion.objects.create(owner=self.owner, description='Sign off', type='single',
            options=['Line lead', 'Customer'], solution=[0], points=10, explanation='Ask the shift lead.')
        self.path = f'/api/exams/{self.exam.id}/'
        self.practice = self.path + 'practice/'

    def enable(self):
        res = self.client.patch(self.path, {'practice_ids':[self.question.pk]}, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data['practice_items'], [{'id':self.question.pk, 'description':'Sign off'}])
        self.client.force_authenticate(self.student)

    def check(self, data, answer):
        return self.client.post(self.practice, {'revision':data['revision'], 'question':self.question.pk,
                                'answer':answer, 'seconds':8}, format='json')

    def test_private_retry_and_resume_dont_touch_the_official_paper_or_budget(self):
        self.enable()
        self.question.solution = [1]
        self.question.save()
        exam = self.client.get(self.path).data
        self.assertEqual(exam['practice_count'], 1)
        self.assertNotIn('practice_items', exam)
        opened = self.client.get(self.practice)
        self.assertEqual(opened.status_code, 200)
        self.assertNotIn('solution', opened.data['questions'][0])
        self.assertNotIn('explanation', opened.data['questions'][0])
        self.assertNotIn('Official only', str(opened.data))
        first = self.check(opened.data, 1)
        self.assertEqual(first.status_code, 200, first.data)
        key = str(self.question.pk)
        self.assertEqual(first.data['results'][key]['points'], 0)
        self.assertEqual(first.data['results'][key]['explanation'], 'Ask the shift lead.')
        self.assertEqual(first.data['results'][key]['solution'], [0])
        self.assertEqual(self.check(opened.data, 0).status_code, 409)
        second = self.check(first.data, 0)
        self.assertEqual(second.data['results'][key]['points'], 10)
        self.assertEqual(second.data['results'][key]['tries'], 2)
        self.assertEqual(second.data['results'][key]['seconds'], 16)
        self.assertEqual(self.client.get(self.practice).data, second.data)
        self.client.force_authenticate(User.objects.create_user('other'))
        self.assertEqual(self.client.get(self.practice).data['results'], {})
        self.assertFalse(Attempt.objects.exists())
        self.assertFalse(AttemptBudget.objects.exists())

    def test_rechecks_release_access_and_stale_questions_for_every_write(self):
        self.enable()
        state = self.client.get(self.practice).data
        self.assertEqual(self.check(state, 9).status_code, 400)
        for changes in [{'published':False}, {'audience':'invitation'},
                        {'ends_at':timezone.now()-timedelta(minutes=1)},
                        {'starts_at':timezone.now()+timedelta(minutes=1)}]:
            Exam.objects.filter(pk=self.exam.pk).update(**changes)
            self.assertIn(self.client.get(self.practice).status_code, [403,404])
            self.assertIn(self.check(state, 1).status_code, [403,404])
            self.exam.refresh_from_db()
            Exam.objects.filter(pk=self.exam.pk).update(published=True, audience='all', starts_at=None, ends_at=None)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.patch(self.path, {'practice_ids':[]}, format='json').status_code, 200)
        self.client.force_authenticate(self.student)
        self.assertIn(self.check(state, 1).status_code, [403,404])

    def test_author_must_own_selected_active_questions(self):
        for ids in [[self.question.pk]*2, [False], [-1]]:
            self.assertEqual(self.client.patch(self.path, {'practice_ids':ids}, format='json').status_code,400)
        self.question.owner = User.objects.create_user('second', role='instructor')
        self.question.save()
        self.assertEqual(self.client.patch(self.path, {'practice_ids':[self.question.pk]}, format='json').status_code,400)
