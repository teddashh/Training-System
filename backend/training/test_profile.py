from django.test import TestCase
from rest_framework.test import APIClient

from .access import access_for
from .models import AuditEvent, User
from .tests import make_exam


class LearnerViewTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('switch-admin', role='admin', is_staff=True)
        self.exam = make_exam(self.admin)
        self.client = APIClient()
        self.client.force_login(self.admin)
        self.path = '/api/auth/learner-view/'

    def switch(self, active):
        return self.client.post(self.path, {'active': active}, format='json')

    def test_switch_limits_actual_apis_without_changing_role_or_other_sessions(self):
        other = APIClient()
        other.force_login(self.admin)
        original = self.client.get('/api/auth/session/').data['user']
        self.assertTrue(original['can_switch_view'])
        self.assertFalse(original['learner_view'])
        self.assertTrue(self.switch(True).data['user']['learner_view'])
        effective = self.client.get('/api/auth/session/').data['user']
        self.assertEqual(effective['id'],self.admin.pk)
        self.assertEqual(effective['access'],access_for(User(role='learner')))
        self.assertFalse(effective['is_staff'])
        self.assertEqual(self.client.get('/api/settings/').status_code,403)
        self.assertEqual(self.client.post('/api/exams/',{'title':'No'}).status_code,403)
        self.assertNotIn('questions',self.client.get(f'/api/exams/{self.exam.pk}/').data)
        self.assertEqual(other.get('/api/settings/').status_code,200)
        self.assertTrue(self.switch(True).data['user']['learner_view'])
        self.assertEqual(self.switch(False).data['user']['access'],original['access'])
        self.assertEqual(self.client.get('/api/settings/').status_code,200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role,'admin')
        self.assertTrue(self.admin.is_staff)
        self.assertEqual(AuditEvent.objects.filter(action='user.learner_view').count(),2)

    def test_invalid_inputs_csrf_and_revoked_staff_access_never_grant_rights(self):
        strict = APIClient(enforce_csrf_checks=True)
        strict.force_login(self.admin)
        self.assertEqual(strict.post(self.path,{'active':True},format='json').status_code,403)
        self.assertEqual(self.switch('false').status_code,400)
        self.assertEqual(self.client.post(self.path,{'active':False,'role':'admin'},format='json').status_code,400)
        self.assertEqual(self.switch(True).status_code,200)
        User.objects.filter(pk=self.admin.pk).update(role='learner')
        self.assertEqual(self.switch(False).status_code,403)
        self.assertEqual(self.client.get('/api/settings/').status_code,403)
        self.assertFalse(self.client.get('/api/auth/session/').data['user']['can_switch_view'])
        self.client.logout()
        self.assertEqual(self.switch(True).status_code,403)
