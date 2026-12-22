"""Course-level registration windows, private access and prerequisite evidence."""
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    Attempt,
    Course,
    CourseAssessment,
    CourseSession,
    Enrollment,
    Exam,
    LearningAssignment,
    User,
)
from .roster_import import apply_roster
from .services import identity_for_user


class AdmissionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('organizer', role='instructor')
        self.learner = User.objects.create_user('participant')
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)
        self.start = timezone.now()
        self.end = self.start + timedelta(days=1)
        self.course = Course.objects.create(owner=self.owner, title='Next stage', published=True,
                                            blocks=[{'type': 'text', 'text': 'Protected'}])
        self.url = f'/api/courses/{self.course.pk}/'
        self.first = Course.objects.create(owner=self.owner, title='First stage', published=True)

    def configure(self, **data):
        return self.manager.patch(self.url, data, format='json')

    def blocked(self, reason):
        detail = self.client.get(self.url).data
        self.assertEqual(detail['enrollment_block'], reason)
        self.assertFalse(detail['can_learn'])
        self.assertEqual(detail['blocks'], [])
        for path in ['content/', 'complete/', 'enroll/']:
            self.assertEqual(self.client.post(self.url + path).status_code, 403, path)

    def test_course_window_inclusive_start_exclusive_end_and_prior_admission(self):
        self.assertEqual(self.configure(enrollment_opens_at=self.start, enrollment_closes_at=self.end).status_code, 200)
        self.assertEqual(self.configure(enrollment_opens_at=self.end).status_code, 400)
        with patch('django.utils.timezone.now', return_value=self.start-timedelta(seconds=1)):
            self.blocked('early')
        with patch('django.utils.timezone.now', return_value=self.end):
            self.blocked('closed')
        with patch('django.utils.timezone.now', return_value=self.start):
            self.assertEqual(self.client.post(self.url + 'enroll/').status_code, 200)
        with patch('django.utils.timezone.now', return_value=self.end):
            self.assertEqual(self.client.post(self.url + 'enroll/').status_code, 200)
            self.assertEqual(self.client.post(self.url + 'complete/').status_code, 200)
        self.assertEqual(self.course.versions.get().snapshot['schema'], 2)

    def test_prerequisite_requires_completion_and_all_published_passes(self):
        exams = [Exam.objects.create(owner=self.owner, title=str(i), published=True) for i in range(2)]
        for exam in exams:
            CourseAssessment.objects.create(course=self.first, exam=exam)
        self.assertEqual(self.configure(prerequisite=self.first.pk, require_exam_pass=True).status_code, 200)
        self.blocked('prerequisite')
        row = Enrollment.objects.create(user=self.learner, course=self.first, progress=100, completed_at=self.start)
        self.blocked('passes')
        identity = identity_for_user(self.learner)
        for exam in exams:
            Attempt.objects.create(exam=exam, identity=identity, status='graded', passed=True, pass_score=80,
                                   deadline=self.end, number=1)
            if exam == exams[0]:
                self.blocked('passes')
        row.status = 'removed'
        row.save()
        self.blocked('prerequisite')
        row.status = 'approved'
        row.save()
        self.assertEqual(self.client.post(self.url+'enroll/').status_code, 200)
        self.assertTrue(self.client.get(self.url).data['can_learn'])

    def test_prerequisite_validation_and_protection(self):
        self.assertEqual(self.configure(prerequisite=self.course.pk).status_code, 400)
        self.assertEqual(self.configure(require_exam_pass=True).status_code, 400)
        self.assertEqual(self.configure(prerequisite=self.first.pk).status_code, 200)
        first_url = f'/api/courses/{self.first.pk}/'
        self.assertEqual(self.manager.patch(first_url, {'prerequisite': self.course.pk}, format='json').status_code, 400)
        self.assertEqual(self.manager.delete(first_url, {'confirm_title': self.first.title}, format='json').status_code, 400)
        self.assertEqual(self.configure(prerequisite=None).status_code, 200)

    def test_hidden_course_registration_grant_expires_and_rotates(self):
        self.assertEqual(self.configure(hidden=True).status_code, 200)
        self.assertNotIn(self.course.id, {row['id'] for row in self.client.get('/api/courses/').data})
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(self.client.post(self.url+'enroll/').status_code, 404)
        issue = self.url + 'registration-link/'
        key = self.manager.post(issue).data['url'].split('#')[1]
        self.assertEqual(self.client.post('/api/registration/lookup/', {'key': key}, format='json').status_code, 200)
        self.assertNotIn(key, str(dict(self.client.session)))
        self.assertFalse(self.client.get(self.url).data['can_learn'])
        with patch('django.utils.timezone.now', return_value=self.end):
            self.assertEqual(self.client.post(self.url+'enroll/').status_code, 404)
        new_key = self.manager.post(issue, {'rotate': True}, format='json').data['url'].split('#')[1]
        self.assertEqual(self.client.post(self.url+'enroll/').status_code, 404)
        self.client.post('/api/registration/lookup/', {'key': new_key}, format='json')
        self.assertEqual(self.client.post(self.url+'enroll/').status_code, 200)
        self.manager.post(issue, {'rotate': True}, format='json')
        self.assertEqual(self.client.get(self.url).data['blocks'], self.course.blocks)

    def test_assignment_is_visible_but_does_not_override_prerequisite(self):
        self.configure(hidden=True, prerequisite=self.first.pk)
        LearningAssignment.objects.create(course=self.course, user=self.learner, created_by=self.owner)
        self.blocked('prerequisite')

    def test_roster_and_pending_approval_check_completion(self):
        self.configure(delivery_mode='scheduled', prerequisite=self.first.pk)
        self.course.refresh_from_db()
        session = CourseSession.objects.create(course=self.course, starts_at=self.end, ends_at=self.end+timedelta(days=1))
        entries = [{'person': self.learner, 'input': 'participant', 'outcome': None}]
        for dry_run in (True, False):
            result = apply_roster(self.owner, self.course, session, entries, dry_run=dry_run)
            self.assertEqual(result['counts'], {'prerequisite': 1})
        row = Enrollment.objects.create(course=self.course, user=self.learner, status='pending', session=session)
        url = self.url+f'enrollments/{row.pk}/review/'
        body = {'revision': 0, 'decision': 'approved', 'note': ''}
        self.assertEqual(self.manager.post(url, body, format='json').status_code, 400)
        Enrollment.objects.create(user=self.learner, course=self.first, progress=100, completed_at=self.start)
        self.assertEqual(self.manager.post(url, body, format='json').status_code, 200)

    def test_list_queries_stay_flat_for_gated_courses(self):
        self.configure(prerequisite=self.first.pk)
        def list_queries():
            with CaptureQueriesContext(connection) as log:
                data = self.client.get('/api/courses/').data
            return len(log), sum(row['enrollment_block'] == 'prerequisite' for row in data)
        before, _ = list_queries()
        for i in range(12):
            Course.objects.create(owner=self.owner, title=str(i), published=True, prerequisite=self.first)
        self.assertEqual(list_queries(), (before, 13))
