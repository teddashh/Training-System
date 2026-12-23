import csv
import io
import uuid

from django.test import TestCase
from rest_framework.test import APIClient

from .models import AuditEvent, Course, User


class TrainingCostTests(TestCase):
    path = '/api/dashboard/costs/'

    def setUp(self):
        self.admin = User.objects.create_user('spend-admin', role='admin')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.course = Course.objects.create(title='=Example', owner=self.admin)

    def record(self, **overrides):
        data = {'key': str(uuid.uuid4()), 'course': self.course.pk, 'date': '2026-10-14', 'currency': 'USD',
                    'amount': '123.45', 'kind': 'expense', 'description': 'Instructor'}
        return self.client.post(self.path, {**data, **overrides}, format='json')

    def test_exact_monthly_totals_are_independent_by_period_and_currency(self):
        key = str(uuid.uuid4())
        item = self.record(key=key)
        self.assertEqual(item.status_code, 201)
        self.assertEqual(self.record(key=key).status_code, 200)
        self.assertEqual(self.record(key=key, amount='12.34').status_code, 409)
        for args in [{'kind': 'income', 'amount': '17.60'}, {'amount': '0.01'},
                     {'currency': 'TWD', 'amount': '6750'}, {'date': '2025-12-31'}]:
            self.assertEqual(self.record(**args).status_code, 201)
        query = '?year=2026&currency=USD'
        report = self.client.get(self.path + query)
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.data['months'], [{'month': 10, 'expense': 12346, 'income': 1760}])
        self.assertEqual(report.data['total'], 3)
        self.assertEqual(self.client.get(self.path + '?year=2026&currency=TWD').data['months'][0]['expense'], 675000)
        rows = self.client.get(self.path + query + '&export=csv')
        self.assertIn('attachment', rows['Content-Disposition'])
        records = list(csv.reader(io.StringIO(rows.content.decode('utf-8-sig'))))
        self.assertEqual(len(records), 4)
        self.assertIn("'=Example", records[1])
        self.assertIn('123.45', records[-1])
        self.assertEqual(self.client.delete(self.path + str(item.data['id']) + '/').status_code, 204)
        self.assertEqual(self.client.delete(self.path + str(item.data['id']) + '/').status_code, 404)
        self.assertEqual(self.client.get(self.path + query).data['months'][0]['expense'], 1)
        self.assertEqual(self.record(key=key).status_code, 409)
        self.assertEqual(AuditEvent.objects.filter(action='cost.recorded').count(), 5)
        self.assertEqual(AuditEvent.objects.filter(action='cost.voided').count(), 1)

    def test_only_system_admin_can_view_export_or_change_costs(self):
        item = self.record()
        self.assertEqual(item.status_code, 201)
        for role in ('training_admin', 'instructor', 'learner'):
            self.client.force_authenticate(User.objects.create_user('spend-' + role, role=role))
            self.assertEqual(self.client.get(self.path + '?year=2026&currency=USD&export=csv').status_code, 403)
            self.assertEqual(self.record().status_code, 403)
            self.assertEqual(self.client.delete(self.path + str(item.data['id']) + '/').status_code, 403)

    def test_reject_invalid_filters_and_amounts(self):
        for query in ('year=0&currency=USD', 'currency=EUR&year=2026', 'year=2026&currency=USD&page=0'):
            self.assertEqual(self.client.get(self.path + '?' + query).status_code, 400)
        for fields in ({'amount': '0'}, {'amount': '12.345'}, {'amount': '1e3'}, {'course': 0},
                       {'kind': 'invalid'}, {'description': ' '}, {'date': '2026-02-29'}):
            self.assertEqual(self.record(**fields).status_code, 400)
