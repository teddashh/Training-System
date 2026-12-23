from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from ._test_helpers import APIClient
from .models import AuditEvent, Course, CourseSession, Enrollment, User


class TeachingTeamTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user('owner', role='instructor')
        self.teacher = User.objects.create_user('teacher', display_name='Chen', role='instructor')
        self.assistant = User.objects.create_user('assistant', role='training_scheduler')
        self.learner = User.objects.create_user('learner', role='learner')
        self.course = Course.objects.create(owner=self.owner, title='Training', delivery_mode='scheduled')
        self.other = Course.objects.create(owner=self.owner, title='Other')
        self.url = f'/api/courses/{self.course.pk}/'
        self.roles = self.url + 'teaching-team/'
        self.client.force_authenticate(self.owner)
        self.revision = 0

    def change(self, action, status=200, **values):
        res = self.client.post(self.roles, {'revision': self.revision, 'action': action, **values}, format='json')
        self.assertEqual(res.status_code, status, res.content[:200])
        if status == 200:
            self.revision = res.data['revision']
            return res.data
        return None

    def test_owner_scoped_directory_and_revocation(self):
        rows = self.client.get(self.url + 'teaching-options/', {'search': 'Chen'}).data['results']
        self.assertEqual([row['id'] for row in rows], [self.teacher.pk])
        self.assertEqual(set(rows[0]), {'id', 'display_name', 'username', 'department'})
        for user in [self.owner, self.learner]:
            self.change('assign', 400, user=user.pk, role='instructor')
        self.change('assign', 400, user=self.teacher.pk, role='admin')
        self.change('assign', user=self.teacher.pk, role='instructor')
        self.client.force_authenticate(self.teacher)
        self.assertEqual(len(self.client.get('/api/courses/teaching/').data), 1)
        for path in ['teaching-team/', 'teaching-options/', 'grades/', 'training/', 'enrollments/', 'source/']:
            self.assertIn(self.client.get(self.url + path).status_code, [403, 404], path)
        self.assertNotIn(self.course.pk, [c['id'] for c in self.client.get('/api/courses/').data])
        self.change('assign', 403, user=self.assistant.pk, role='assistant')
        self.assertIn(self.client.patch(self.url, {'published': True}, format='json').status_code, [403, 404])
        self.client.force_authenticate(self.owner)
        self.change('remove', user=self.teacher.pk)
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.get('/api/courses/teaching/').data, [])
        self.assertFalse(Course.objects.get(pk=self.course.pk).published)

    def test_subject_allocation_is_many_to_many_and_plans_have_write_boundaries(self):
        topic = self.change('subject', title='Equipment')['subjects'][0]['id']
        self.change('subject', 400, title=' EQUIPMENT ')
        second = self.change('subject', title='Tools')['subjects'][-1]['id']
        self.change('assign', user=self.teacher.pk, role='instructor', subjects=[topic])
        self.change('assign', user=self.assistant.pk, role='assistant', subjects=[topic, second])
        self.change('delete_subject', 400, subject=topic)
        self.client.force_authenticate(self.teacher)
        self.change('plan', 403, subject=second, plan='Denied')
        self.change('plan', subject=topic, plan='Internal preparation')
        self.client.force_authenticate(self.assistant)
        data = self.client.get('/api/courses/teaching/').data[0]
        self.assertEqual(len(data['subjects']), 2)
        self.assertEqual(data['subjects'][0]['plan'], 'Internal preparation')
        self.assertNotIn('members', data)
        self.change('plan', 403, subject=topic, plan='Denied')
        self.client.force_authenticate(self.owner)
        self.change('subject', 409, revision=0, title='Lost edit')
        self.change('assign', user=self.assistant.pk, role='instructor', subjects=[topic])
        self.change('delete_subject', subject=second)
        self.change('subject', subject=topic, title='Setup')
        other = f'/api/courses/{self.other.pk}/teaching-team/'
        response = self.client.post(other, {'revision': 0, 'action': 'assign', 'user': self.teacher.pk,
                                            'role': 'assistant', 'subjects': [topic]}, format='json')
        self.assertEqual(response.status_code, 400)
        team = self.client.get(self.roles).data
        self.assertEqual((len(team['members']), len(team['subjects'])), (2, 1))
        self.assertEqual(team['subjects'][0]['plan'], 'Internal preparation')
        events = AuditEvent.objects.filter(action__startswith='course.teaching_')
        self.assertTrue(events.exists())
        self.assertNotIn('Internal preparation', str(list(events.values_list('detail', flat=True))))

    def test_roll_call_only_is_scoped_to_assigned_courses_and_current_role(self):
        self.course.published = True
        self.course.save()
        now = timezone.now()
        session = CourseSession.objects.create(course=self.course, starts_at=now - timedelta(hours=1),
                                               ends_at=now + timedelta(hours=1), title='Class')
        enrollment = Enrollment.objects.create(course=self.course, session=session, user=self.learner, status='approved')
        own = Enrollment.objects.create(course=self.course, session=session, user=self.assistant, status='approved')
        path = self.url + f'sessions/{session.id}/'
        url = path + 'attendance/'
        self.change('assign', user=self.assistant.pk, role='assistant')
        self.client.force_authenticate(self.assistant)
        self.assertEqual(self.client.get('/api/courses/teaching/').data[0]['sessions'][0]['id'], session.id)
        for response in [self.client.get(url), self.client.post(url, {'attendance': 'present', 'enrollment': enrollment.id}, format='json')]:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.data['results'][0]), {'person', 'id', 'attendance', 'effective_attendance'})
        self.assertEqual(self.client.post(url, {'attendance': 'present', 'enrollment': own.id}, format='json').status_code, 404)
        self.assertEqual(self.client.post(url, {'attendance': 'present', 'all_present': True}, format='json').status_code, 403)
        self.assertEqual(self.client.get(path + 'export/?kind=attendance').status_code, 403)
        enrollment.refresh_from_db()
        self.assertEqual(enrollment.attendance_marked_by_id, self.assistant.id)
        self.assertIsNone(enrollment.completed_at)
        session.cancelled = True
        session.save()
        self.assertEqual(self.client.get(url).status_code, 403)
        session.cancelled = False
        session.save()
        self.assistant.role = 'learner'
        self.assistant.save()
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get('/api/courses/teaching/').status_code, 403)
        self.assistant.role = 'instructor'
        self.assistant.save()
        self.client.force_authenticate(self.owner)
        self.change('remove', user=self.assistant.pk)
        self.client.force_authenticate(self.assistant)
        self.assertEqual(self.client.get(url).status_code, 403)
