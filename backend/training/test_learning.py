from datetime import timedelta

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
from .services import identity_for_user


class LearningRecords(TestCase):
    root = '/api/learning/'

    def setUp(self):
        self.admin = User.objects.create_user('manager', role='admin')
        self.tutor = User.objects.create_user('tutor', role='instructor')
        self.supervisor = User.objects.create_user('lead')
        self.member = User.objects.create_user('new-hire', department='Training')
        self.other = User.objects.create_user('colleague', department='Training')
        self.client = APIClient()
        self.client.force_authenticate(self.admin)
        self.records = self.root + 'profiles/'
        self.record = f'{self.records}{self.member.id}/'
        self.cohorts = self.root + 'cohorts/'
        self.levels = self.root + 'levels/'
        self.team = self.root + 'team/'

    def create(self, path, payload):
        response = self.client.post(path, payload, format='json')
        self.assertEqual(response.status_code, 201)
        return response.data

    def profile(self, revision=0, **changes):
        return self.client.patch(self.record, {'revision': revision, **changes}, format='json')

    def test_cohort_capacity_revision_and_level_lifecycle(self):
        level = self.create(self.levels, {'name': 'Foundation', 'position': 1})
        tier = f'{self.levels}{level["id"]}/'
        self.assertEqual(self.client.post(self.levels, {'name': 'foundation', 'position': 2}).status_code, 400)
        self.assertEqual(self.client.post(self.levels, {'name': 'Other', 'position': 1}).status_code, 400)
        payload = {'name': 'West', 'level': level['id'], 'supervisor': self.supervisor.pk,
                   'capacity': 1, 'members': [self.member.pk]}
        cohort = self.create(self.cohorts, payload)
        detail = f'{self.cohorts}{cohort["id"]}/'
        self.assertEqual(self.client.delete(tier, {'revision': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.get(self.root+'structure/').data['cohorts'][0]['size'], 1)
        payload['revision'] = 1
        for changes in [{'members': [self.member.pk, self.other.pk]}, {'members': [self.supervisor.pk]},
                        {'members': [0]}, {'capacity': 0}, {'level': 10001}, {'members': [True]},
                        {'capacity': 3, 'members': [self.member.pk]*2}, {'members': [], 'role': 'admin'}]:
            response = self.client.put(detail, {**payload, **changes}, format='json')
            self.assertEqual(response.status_code, 400, changes)
        self.assertEqual(self.client.get(detail).data['members'][0]['id'], self.member.id)
        self.assertEqual(self.client.put(detail, {**payload, 'capacity': 3}, format='json').status_code, 200)
        self.assertEqual(self.client.put(detail, payload, format='json').status_code, 409)
        self.assertEqual(self.client.delete(detail, {'revision': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.delete(detail, {'revision': 2}, format='json').status_code, 200)
        self.assertEqual(self.profile(level=level['id']).status_code, 200)
        self.assertEqual(self.client.delete(tier, {'revision': 1}, format='json').status_code, 409)
        self.assertEqual(self.profile(1, level=None).status_code, 200)
        self.assertEqual(self.client.delete(tier, {'revision': 1}, format='json').status_code, 200)

    def test_direct_and_cohort_access_is_nontransitive_and_revocation_is_live(self):
        level = self.create(self.levels, {'name': 'Basic', 'position': 1})
        payload = {'name': 'West', 'level': level['id'], 'capacity': 2, 'supervisor': self.supervisor.id,
                   'members': [self.member.id]}
        cohort = self.create(self.cohorts, payload)
        detail = f'{self.cohorts}{cohort["id"]}/'
        self.assertEqual(self.profile(supervisor=self.supervisor.id).status_code, 200)
        self.client.patch(f'{self.records}{self.other.id}/', {'revision': 0, 'supervisor': self.member.id}, format='json')
        self.client.force_authenticate(self.supervisor)
        self.assertEqual(self.client.get(self.team).data['total'], 1)
        self.assertEqual(self.client.get(self.record).status_code, 200)
        self.assertEqual(self.client.get(f'{self.records}{self.other.id}/').status_code, 404)
        self.assertEqual(self.client.get('/api/results/').data, [])
        self.assertEqual(self.client.get(self.root+'structure/').status_code, 403)
        self.assertEqual(self.client.get(detail).status_code, 403)
        self.assertEqual(self.profile(1, goals='No').status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.profile(1, supervisor=None).status_code, 200)
        self.client.force_authenticate(self.supervisor)
        self.assertEqual(self.client.get(self.record).status_code, 200)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.put(detail, {**payload, 'members': [], 'revision': 1}, format='json').status_code, 200)
        self.client.force_authenticate(self.supervisor)
        self.assertEqual(self.client.get(self.record).status_code, 404)
        self.assertEqual(self.client.get(self.team).data['total'], 0)

    def test_personal_fields_cannot_assign_privileges_or_supervisors(self):
        self.assertEqual(self.profile(supervisor=self.member.id).status_code, 400)
        self.other.is_active = False
        self.other.save()
        self.assertEqual(self.profile(supervisor=self.other.id).status_code, 400)
        self.client.force_authenticate(self.member)
        for changes in [{'supervisor': self.supervisor.id}, {'level': 1}, {'role': 'admin'}, {'department': 'Other'}]:
            self.assertGreaterEqual(self.profile(**changes).status_code, 400)
        self.assertEqual(self.profile(goals='Prepare', bio='Trainee').status_code, 200)
        self.assertEqual(self.profile(goals='Overwrite').status_code, 409)
        own = self.client.get(self.record).data
        self.assertEqual(own['goals'], 'Prepare')
        self.assertNotIn('email', own)
        self.assertEqual(self.client.get(self.team).data['total'], 0)
        self.client.force_authenticate(self.tutor)
        self.assertEqual(self.client.get(self.record).status_code, 404)
        self.assertEqual(self.client.post(self.levels, {'position': 1, 'name': 'New'}).status_code, 403)

    def test_records_preserve_current_visibility_without_granting_reports_or_meeting_links(self):
        now = timezone.now()
        course = Course.objects.create(owner=self.tutor, published=True, title='Plant', delivery_mode='scheduled')
        session = CourseSession.objects.create(course=course, title='Lab', starts_at=now, ends_at=now + timedelta(hours=1),
                                               meeting_url='https://example.test/private-link', time_zone='Asia/Taipei')
        Enrollment.objects.create(user=self.member, course=course, session=session, progress=80, attendance='present')
        exam = Exam.objects.create(owner=self.tutor, title='Skills test', published=True, course=course, audience='course')
        LearningAssignment.objects.create(user=self.member, course=course, created_by=self.tutor, due_at=now)
        course.grade_policy = {'visible': True, 'course_weight': 50, 'exams': [{'id': exam.pk, 'weight': 50}],
                               'ranges': [{'minimum': 0, 'label': 'Foundation'}]}
        course.save()
        identity = identity_for_user(self.member)
        attempt = Attempt.objects.create(exam=exam, identity=identity, number=1, deadline=now, score=50, pass_score=40,
                                          passed=True, status='graded', snapshot=[{'solution': 'private'}])
        self.assertEqual(self.profile(supervisor=self.supervisor.id).status_code, 200)
        path = f'{self.root}records/{self.member.id}/'
        self.client.force_authenticate(self.tutor)
        tutor = f'{self.records}{self.tutor.id}/'
        self.client.patch(tutor, {'revision': 0, 'bio': 'Hello', 'expertise': 'Safety', 'goals': 'Hidden'}, format='json')
        teaching = self.client.get(f'{self.root}records/{self.tutor.id}/')
        self.assertEqual(teaching.data['calendar'][0]['kind'], 'teaching')
        self.assertEqual(self.client.get(path).status_code, 404)
        self.client.force_authenticate(self.member)
        own = self.client.get(path).data
        self.assertEqual(own['courses'][0]['instructor']['expertise'], 'Safety')
        self.assertNotIn('goals', own['courses'][0]['instructor'])
        self.client.force_authenticate(self.supervisor)
        report = self.client.get(path)
        self.assertEqual(report.data['courses'][0]['score'], 65)
        self.assertEqual(report.data['courses'][0]['attendance'], 'present')
        self.assertEqual(report.data['exams'][0]['score'], 50)
        self.assertEqual({event['kind'] for event in report.data['calendar']}, {'session', 'due'})
        self.assertNotIn('private', str(report.data))
        self.assertNotIn('instructor', report.data['courses'][0])
        self.assertEqual(self.client.get('/api/results/').data, [])
        self.assertEqual(self.client.get(f'/api/courses/{course.id}/grades/').status_code, 403)
        self.assertNotIn('meeting_url', str(report.data))
        self.assertIn('no-store', report['Cache-Control'])
        course.grade_policy['visible'] = False
        course.save()
        self.assertIsNone(self.client.get(path).data['courses'][0]['score'])
        attempt.status = 'submitted'
        attempt.save()
        self.assertEqual(self.client.get(path).data['exams'], [])
        session.cancelled = True
        session.save()
        self.assertEqual([event['kind'] for event in self.client.get(path).data['calendar']], ['due'])
        course.published = False
        course.save()
        self.assertEqual(self.client.get(path).data['courses'], [])
        self.assertEqual(self.client.get(path).data['calendar'], [])
        self.member.is_active = False
        self.member.save()
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(self.team).data['total'], 0)

    def test_own_and_elevated_views_use_current_authorization_and_bounded_queries(self):
        path = f'{self.root}records/{self.member.id}/'
        self.profile(supervisor=self.tutor.pk)
        self.client.force_authenticate(self.tutor)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.tutor.learner_view = True
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(self.team).data['total'], 0)
        self.client.force_authenticate(self.member)
        for index in range(17):
            course = Course.objects.create(owner=self.tutor, title=f'Safety {index}', published=True)
            Enrollment.objects.create(course=course, user=self.member)
        with CaptureQueriesContext(connection) as queries:
            data = self.client.get(path).data
        self.assertEqual(len(data['courses']), 17)
        self.assertLessEqual(len(queries), 13)

    def test_first_transcript_after_session_end_refreshes_credit_and_exam_together(self):
        ended = timezone.now() - timedelta(minutes=1)
        path = f'{self.root}records/{self.member.pk}/'
        for index in range(17):
            course = Course.objects.create(owner=self.tutor, title=f'Workshop {index}', published=True,
                                           delivery_mode='scheduled', venue='onsite')
            session = CourseSession.objects.create(course=course, title='Lab', starts_at=ended - timedelta(hours=1),
                                                   ends_at=ended)
            Enrollment.objects.create(course=course, user=self.member, session=session, progress_known=False)
            exam = Exam.objects.create(owner=self.tutor, title=f'Check {index}', published=True, audience='course',
                                       starts_at=ended)
            CourseAssessment.objects.create(course=course, exam=exam, release='required')
        self.client.force_authenticate(self.member)
        with CaptureQueriesContext(connection) as queries:
            first = self.client.get(path)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.data['courses']), 17)
        self.assertEqual({(row['progress'], row['completed_at'], row['qualification'])
                          for row in first.data['courses']}, {(100, ended, 'exam')})
        self.assertEqual(sum(event['kind'] == 'exam' for event in first.data['calendar']), 17)
        self.assertLessEqual(len(queries), 13)
        with CaptureQueriesContext(connection) as repeat:
            self.assertEqual(self.client.get(path).data, first.data)
        self.assertFalse(any(q['sql'].startswith('UPDATE') for q in repeat))

    def test_supervisor_refresh_only_touches_eligible_visible_seats_after_authorization(self):
        now = timezone.now()
        path = f'{self.root}records/{self.member.pk}/'
        self.profile(supervisor=self.supervisor.pk)
        for case in ('eligible', 'absent', 'cancelled', 'pending', 'removed', 'running', 'online', 'draft', 'future'):
            course = Course.objects.create(owner=self.tutor, title=case, delivery_mode='scheduled',
                                           venue='online' if case == 'online' else 'onsite', published=case != 'draft',
                                           release_at=now + timedelta(days=1) if case == 'future' else None)
            session = CourseSession.objects.create(course=course, title='Workshop', starts_at=now - timedelta(hours=1),
                                                   ends_at=now + timedelta(minutes=1) if case == 'running' else now,
                                                   cancelled=case == 'cancelled')
            seat = Enrollment.objects.create(course=course, session=session, user=self.member,
                                             attendance='absent' if case == 'absent' else '',
                                             status=case if case in ('pending', 'removed') else 'approved')
            if case == 'eligible':
                eligible = seat
                Enrollment.objects.create(course=course, session=session, user=self.other)
                unrelated = Course.objects.create(owner=self.tutor, title='mismatch', delivery_mode='scheduled',
                                                  venue='onsite', published=True)
                Enrollment.objects.create(course=unrelated, session=session, user=self.member)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertFalse(Enrollment.objects.filter(completed_at__isnull=False).exists())
        self.client.force_authenticate(self.supervisor)
        data = self.client.get(path).data
        self.assertEqual({row['title']: row['progress'] for row in data['courses']},
                         {'eligible': 100, 'absent': 0, 'cancelled': 0, 'running': 0, 'online': 0, 'mismatch': 0})
        self.assertEqual(list(Enrollment.objects.filter(completed_at__isnull=False).values_list('pk', 'completed_at')),
                         [(eligible.pk, now)])

    def test_calendar_follows_current_teaching_assignment_and_role(self):
        from .models import TeachingAssignment
        now = timezone.now()
        course = Course.objects.create(owner=self.admin, title='Shift', published=True, delivery_mode='scheduled')
        session = CourseSession.objects.create(course=course, title='Late', starts_at=now, ends_at=now + timedelta(hours=2))
        path = f'{self.root}records/{self.tutor.pk}/'
        self.client.force_authenticate(self.tutor)
        self.assertEqual(self.client.get(path).data['calendar'], [])
        assignment = TeachingAssignment.objects.create(course=course, user=self.tutor, role='assistant')
        result = self.client.get(path).data
        self.assertEqual([(item['kind'], item['detail']) for item in result['calendar']], [('teaching', 'Late')])
        self.assertEqual(result['courses'], [])
        session.cancelled = True
        session.save()
        self.assertEqual(self.client.get(path).data['calendar'], [])
        session.cancelled = False
        session.save()
        self.tutor.role = 'learner'
        self.tutor.save()
        self.assertEqual(self.client.get(path).data['calendar'], [])
        self.tutor.role = 'instructor'
        self.tutor.save()
        assignment.delete()
        self.assertEqual(self.client.get(path).data['calendar'], [])
