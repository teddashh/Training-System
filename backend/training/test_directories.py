from django.test import TestCase

from ._test_helpers import APIClient
from .models import BankQuestion, Course, User


class DirectoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user('author', role='instructor')
        cls.other = User.objects.create_user('other', role='instructor')
        cls.admin = User.objects.create_user('admin', role='admin')
        cls.learner = User.objects.create_user('reader', role='learner')
        Course.objects.bulk_create([
            Course(owner=cls.owner, title=f'Line {i}', category='Night shift', published=True) for i in range(51)
        ])
        BankQuestion.objects.bulk_create([
            BankQuestion(owner=cls.owner, type='single', description=f'Question {i}', options=['Yes', 'No'],
                         solution=[1], tags=['機台設定', 'Test label'], topic='Control', language='zh-TW') for i in range(51)
        ])
        cls.hidden = Course.objects.create(title='Line hidden', owner=cls.other)
        BankQuestion.objects.create(owner=cls.other, type='short', description='Question hidden')
        BankQuestion.objects.create(owner=cls.owner, type='short', description='Question archived', archived=True)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_paginated_search_is_scoped_before_count_and_slice(self):
        for path, search in [('courses', 'night SHIFT'), ('question-bank', '機台')]:
            url = f'/api/{path}/'
            with self.subTest(path=path):
                lookup = self.client.get(url).data
                self.assertIsInstance(lookup, list)
                params = {'search': search, 'page_size': 25, 'archived': 'false'}
                data = self.client.get(url, {**params, 'page': 999}).data
                self.assertEqual((data['total'], data['page'], data['page_size'], len(data['results'])), (51, 3, 25, 1))
                first = self.client.get(url, {**params, 'page': 1}).data
                second = self.client.get(url, {**params, 'page': 2}).data
                ids = [r['id'] for r in first['results'] + second['results'] + data['results']]
                self.assertEqual(ids, [r['id'] for r in lookup if not r.get('archived')])
                self.assertEqual(self.client.get(url, {'page': 1, 'search': 'hidden'}).data['total'], 0)
                self.assertEqual(self.client.get(url, {'page_size': 999}).data['page_size'], 100)
                self.assertEqual(self.client.get(url, {'page': 'invalid'}).status_code, 400)

    def test_cross_page_lookups_and_metadata_filters(self):
        for term in ['CONTROL', 'Test label', 'zh-tw']:
            response = self.client.get('/api/question-bank/', {'page': 1, 'search': term})
            self.assertEqual(response.data['total'], 51)
        archived = self.client.get('/api/question-bank/', {'page': 1, 'archived': 'true'}).data
        self.assertEqual(archived['total'], 1)
        first = Course.objects.first()
        data = self.client.get('/api/courses/', {'page': 1, 'search': first.record_id}).data
        self.assertEqual([row['id'] for row in data['results']], [first.pk])
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.get('/api/question-bank/?page=1').status_code, 403)
        self.assertEqual(self.client.get('/api/courses/?page=1&search=hidden').data['total'], 0)
        self.client.force_authenticate(self.admin)
        users = self.client.get('/api/users/?page=999&page_size=2').data
        self.assertEqual((users['total'], users['page'], len(users['results'])), (4, 2, 2))
