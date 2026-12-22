from django.test import TestCase

from ._test_helpers import APIClient
from .models import Attempt, BankQuestion, User

URL = '/api/question-bank/'


class BankWorkflowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user('bank-author', role='instructor')
        self.client.force_authenticate(self.owner)
        self.data = {'type': 'single', 'description': 'Pick a station', 'options': ['A', 'B'],
                     'solution': [1], 'points': 8, 'topic': 'Assembly', 'language': 'zh-TW',
                     'tags': [' LINE 2 ', 'Line 2', '機台'], 'explanation': 'B is the calibrated station.'}

    def test_metadata_persists_and_tests_never_consume_an_attempt(self):
        res = self.client.post(URL, self.data, format='json')
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['tags'], ['LINE 2', '機台'])
        self.assertEqual(res.data['topic'], 'Assembly')
        self.assertEqual(res.data['language'], 'zh-TW')
        path = f"{URL}{res.data['id']}/"
        for answer, expected in [(0, 0), (1, 8)]:
            trial = self.client.post(path + 'check/', {'answer': answer}, format='json')
            self.assertEqual(trial.status_code, 200, trial.data)
            self.assertEqual(trial.data, {'points': expected, 'maximum': 8})
        self.assertFalse(Attempt.objects.exists())
        self.assertEqual(self.client.post(path+'check/', {'answer': 2}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(path, {'archived': True}, format='json').data['tags'], ['LINE 2', '機台'])
        for role in ('learner', 'instructor'):
            self.client.force_authenticate(User.objects.create_user(role, role=role))
            self.assertIn(self.client.post(path+'check/', {'answer': 1}, format='json').status_code, (403, 404))

    def test_invalid_labels_rejected_without_writes(self):
        for values in [{'tags': 'bad'}, {'tags':['']}, {'tags': ['a,b']}, {'tags':['x']*21},
                       {'tags': ['x'*65]}, {'language':'invalid'}, {'topic':'x'*101}]:
            response = self.client.post(URL, {**self.data, **values}, format='json')
            self.assertEqual(response.status_code, 400, values)
        self.assertFalse(BankQuestion.objects.exists())
