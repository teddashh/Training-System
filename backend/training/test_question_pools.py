"""Named pools draw independently and contribute frozen, per-question points."""
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from ._test_helpers import APIClient, start_attempt
from .duplication import duplicate_exam
from .models import AttemptBudget, Exam, ExamPreview, User
from .services import finalize, identity_for_user, public_attempt, question_snapshot


@override_settings(DEBUG=True)
class QuestionPoolTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('author', role='instructor')
        self.learner = User.objects.create_user('participant')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.pools = [{'name':'Safety', 'count':1, 'points':20}, {'name':'維修', 'count':2, 'points':30}]
        self.questions = [
            {'position': index, 'type':'single', 'description':f'Task {index}', 'options':['OK', 'Other'],
             'solution':[0], 'points':10, 'pool':name}
            for index, name in enumerate(['', 'Safety', '維修', '', 'Safety', '維修', '維修'])
        ]
        self.data = {'title':'Skills test', 'style':'standard', 'published':True, 'allow_skip':True,
                     'questions':self.questions, 'question_pools':self.pools}
        result = self.client.post('/api/exams/', self.data, format='json')
        self.assertEqual(result.status_code, 201, result.data)
        self.exam = Exam.objects.get(pk=result.data['id'])
        self.url = f'/api/exams/{self.exam.pk}/'

    def test_count_scope_and_preview_match_frozen_paper_without_charging(self):
        self.assertEqual(self.client.get(self.url).data['question_count'], 5)
        self.assertEqual(self.client.get(self.url).data['question_pools'], self.pools)
        result = self.client.post(self.url+'previews/', {'mode':'learner'}, format='json')
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data['question_count'], 5)
        self.assertEqual(sum(q['points'] for q in ExamPreview.objects.get().snapshot), 100)
        self.assertFalse(AttemptBudget.objects.exists())
        self.client.force_authenticate(self.learner)
        public = self.client.get(self.url).data
        self.assertEqual(public['question_count'], 5)
        self.assertNotIn('question_pools', public)
        self.assertNotIn('questions', public)

    def test_original_order_preserved_and_resumes_use_the_frozen_weights(self):
        identity = identity_for_user(self.learner)
        with patch('training.services.secrets.SystemRandom') as rng:
            rng.return_value.sample.side_effect = lambda positions, size: list(positions)[-size:]
            attempt = start_attempt(self.exam.pk, identity)
        self.assertEqual([q['description'] for q in attempt.snapshot], ['Task 0', 'Task 3', 'Task 4', 'Task 5', 'Task 6'])
        self.assertEqual([q['points'] for q in attempt.snapshot], [10, 10, 20, 30, 30])
        self.assertTrue(all('pool' not in q and 'solution' not in q for q in public_attempt(attempt)['questions']))
        result = self.client.patch(self.url, {'question_pools':[dict(p, points=1) for p in self.pools]}, format='json')
        self.assertEqual(result.status_code, 200)
        resumed = start_attempt(self.exam.pk, identity)
        self.assertEqual(resumed.pk, attempt.pk)
        self.assertEqual(resumed.snapshot, attempt.snapshot)
        resumed.answers = {str(q['id']):0 for q in resumed.snapshot if q['points'] == 30}
        finalize(resumed)
        self.assertEqual(resumed.score, 60)
        self.assertTrue(resumed.exam_version.snapshot['question_pools'])
        self.assertEqual(resumed.exam_version.snapshot['questions'][1]['pool'], 'Safety')

    def test_copies_and_shuffled_options_keep_correct_keys(self):
        self.exam.shuffle_questions = self.exam.shuffle_options = True
        self.exam.save()
        copied = duplicate_exam(self.exam, self.owner)
        self.assertEqual(copied.question_pools, self.pools)
        with patch('training.services.secrets.SystemRandom') as rng:
            rng.return_value.sample.side_effect = lambda positions, size: list(positions)[:size]
            rng.return_value.shuffle.side_effect = lambda values: values.reverse()
            snapshot = question_snapshot(copied)
        self.assertEqual([q['description'] for q in snapshot], ['Task 5','Task 3','Task 2','Task 1','Task 0'])
        self.assertTrue(all(q['options'][q['solution'][0]] == 'OK' for q in snapshot))

    def test_conflicts_duplicate_names_empty_or_oversized_groups_and_bad_weights_are_rejected(self):
        a, b = self.pools
        for fields in [
            {'questions_per_attempt':2}, {'question_pools':[]}, {'question_pools':[a]},
            {'question_pools':[a,b,dict(a, name='SAFETY')]}, {'question_pools':[a,b,dict(a,name='Unused')]},
            {'question_pools':[a,dict(b, count=4)]}, {'question_pools':[a,dict(b,points=0)]},
            {'question_pools':[a,dict(b, points=True)]}, {'question_pools':[a,dict(b,count=0)]},
            {'questions':[dict(q, pool='Missing') for q in self.questions]},
        ]:
            self.assertEqual(self.client.patch(self.url, fields, format='json').status_code, 400, fields)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.question_pools, self.pools)
        self.assertEqual(self.exam.questions.count(), 7)
        reset = self.client.patch(self.url, {'questions_per_attempt':2, 'question_pools':[],
            'questions':[dict(q, pool='') for q in self.questions]}, format='json')
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(reset.data['question_count'], 2)
        self.exam.refresh_from_db()
        self.assertEqual(len(question_snapshot(self.exam)), 2)

    def test_invalid_persisted_configuration_does_not_consume_budget(self):
        Exam.objects.filter(pk=self.exam.pk).update(question_pools=[dict(self.pools[0], count=20)])
        with self.assertRaises(ValidationError):
            start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.assertFalse(AttemptBudget.objects.exists())
