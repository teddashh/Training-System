"""Compare populated API pages at three and twelve rows, including related data.

Run with manage.py test training.test_query_scaling to print the query table.
Reads use scheduled sessions and submitted attempts: expiry/completion writes are
separate state transitions, not list serialization.
"""
import csv
import io
from datetime import timedelta

from django.db import connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from ._test_helpers import APIClient
from .models import (
    Attempt,
    AttemptBudget,
    AuditEvent,
    BankQuestion,
    Course,
    CourseAssessment,
    CourseMaterial,
    CourseSession,
    CourseVersion,
    Enrollment,
    Exam,
    ExamVersion,
    GeneralInvitation,
    Invitation,
    LearningAssignment,
    OutboundEmail,
    Question,
    ReminderBatch,
    ScormPackage,
    TrainingGroup,
    TrainingGroupMembership,
    User,
)
from .services import identity_for_user


class QueryScalingTests(TestCase):
    def setUp(self):
        self.manager = User.objects.create_user(username='query-manager', role='admin')
        self.learner = User.objects.create_user(username='query-learner', role='learner')
        self.identity = identity_for_user(self.learner)
        self.clients = {}
        for role, user in [('manager', self.manager), ('learner', self.learner)]:
            client = APIClient()
            client.force_login(user)
            self.clients[role] = client
        self.now = timezone.now()
        self.courses = []
        self.exams = []

    def seed(self, start, stop):
        for index in range(start, stop):
            person = User.objects.create_user(username=f'query-person-{index}',
                display_name=f'Query person {index}', email=f'person{index}@example.com')
            identity = identity_for_user(person)
            course = Course.objects.create(title=f'Query course {index}', owner=self.manager,
                published=True, delivery_mode='scheduled', reminders=True, content_timing='outside')
            self.courses.append(course)
            session = CourseSession.objects.create(course=course, title=f'Query session {index}',
                starts_at=self.now + timedelta(hours=1), ends_at=self.now + timedelta(hours=2))
            Enrollment.objects.create(course=course, session=session, user=self.learner,
                status='approved', progress=50)
            if index == 0:
                self.session = session
            else:
                CourseSession.objects.create(course=self.courses[0], title=f'Roster session {index}',
                    starts_at=self.now + timedelta(hours=1), ends_at=self.now + timedelta(hours=2))
            Enrollment.objects.create(course=self.courses[0], session=self.session,
                user=person, status='approved', reviewed_by=self.manager)
            ScormPackage.objects.create(course=course, title='Package', version='1', launch_path='index.html')
            CourseMaterial.objects.create(course=self.courses[0], title=f'Query material {index}',
                url='https://example.com/material', created_by=self.manager)
            ReminderBatch.objects.create(session=session, kind='session_tomorrow',
                event_at=session.starts_at, scheduled_at=self.now, key=f'query-reminder-{index}')
            exam = Exam.objects.create(title=f'Query exam {index}', owner=self.manager,
                published=True, audience='all', max_attempts=100)
            self.exams.append(exam)
            CourseAssessment.objects.create(course=course, exam=exam, release='after_session')
            if index:
                CourseAssessment.objects.create(course=self.courses[0], exam=exam, release='after_session')
            question = Question.objects.create(exam=exam, description=f'Query question {index}',
                type='single', options=['A', 'B'], solution=[0])
            if index:
                Question.objects.create(exam=self.exams[0], description=f'Anchor question {index}',
                    type='single', options=['A', 'B'], solution=[0])
            snapshot = [{'id': question.pk, 'description': question.description, 'type': 'single',
                'options': ['A', 'B'], 'solution': [0], 'points': 10}]
            AttemptBudget.objects.create(exam=exam, identity=self.identity, used=1)
            Attempt.objects.create(exam=exam, identity=self.identity, number=1, status='graded',
                snapshot=snapshot, answers={str(question.pk): [0]}, pass_score=60,
                score=100, passed=True, deadline=self.now + timedelta(hours=1),
                submitted_at=self.now, graded_at=self.now)
            Attempt.objects.create(exam=self.exams[0], identity=identity, number=1, status='graded',
                snapshot=snapshot, answers={str(question.pk): [0]}, pass_score=60,
                score=100, passed=True, deadline=self.now + timedelta(hours=1),
                submitted_at=self.now, graded_at=self.now)
            LearningAssignment.objects.create(user=self.learner, course=course, created_by=self.manager)
            LearningAssignment.objects.create(user=self.learner, exam=exam, created_by=self.manager)
            group = TrainingGroup.objects.create(name=f'Query group {index}', created_by=self.manager)
            TrainingGroupMembership.objects.create(group=group, user=person, added_by=self.manager)
            if index == 0:
                self.group = group
            else:
                TrainingGroupMembership.objects.create(group=self.group, user=person, added_by=self.manager)
            general = GeneralInvitation.objects.create(exam=exam, token_hash=f'general-{index}', created_by=self.manager)
            Invitation.objects.create(exam=exam, identity=identity, general=general,
                token_hash=f'invitation-{index}', expires_at=self.now + timedelta(days=1), created_by=self.manager)
            exam.allowed_users.add(person)
            exam.allowed_groups.add(group)
            BankQuestion.objects.create(owner=self.manager, description=f'Query bank item {index}',
                type='single', options=['A', 'B'], solution=[0])
            OutboundEmail.objects.create(kind='assignment', recipient_user=person,
                to_email=person.email, status='failed', body_text='Assignment', created_by=self.manager)
            AuditEvent.objects.create(actor=person, action='course.updated', target=str(course.pk))
            CourseVersion.objects.create(course=self.courses[0], number=index + 1,
                actor=person, snapshot={}, content_hash=str(index))
            ExamVersion.objects.create(exam=self.exams[0], number=index + 1,
                actor=person, snapshot={}, content_hash=str(index))

    def measure(self, role, path, method='get', data=None):
        with CaptureQueriesContext(connection) as queries:
            response = getattr(self.clients[role], method)(path, data=data, format='json')
        self.assertEqual(response.status_code, 200, (path, response.content))
        data = (list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))[1:]
                if response['Content-Type'].startswith('text/csv') else response.data)
        return len(queries), data

    def routes(self):
        course, exam = self.courses[0].pk, self.exams[0].pk
        # Count the returned rows as well, so pagination or an empty response cannot
        # accidentally make a growing query path appear constant.
        return [
            ('manager', '/api/courses/', None, 1, 0),
            ('learner', '/api/courses/', None, 1, 0),
            ('learner', '/api/courses/mine/', None, 1, 0),
            ('manager', '/api/exams/', None, 1, 0),
            ('learner', '/api/exams/', None, 1, 0),
            ('manager', '/api/results/', None, 2, 0),
            ('learner', '/api/results/?page=1', 'results', 1, 0),
            ('manager', '/api/results/?page=1', 'results', 2, 0),
            ('learner', '/api/assignments/', None, 2, 0),
            ('manager', '/api/assignments/?report=1', None, 2, 0),
            ('manager', '/api/users/', 'results', 1, 2),
            ('manager', '/api/groups/', 'results', 1, 0),
            ('manager', f'/api/groups/{self.group.pk}/members/', 'results', 1, 0),
            ('manager', '/api/invitations/?page=1', 'results', 1, 0),
            ('manager', '/api/general-invitations/', None, 1, 0),
            ('manager', f'/api/courses/{course}/training/', 'sessions', 1, 0),
            ('manager', f'/api/courses/{course}/enrollments/?status=all', 'results', 1, 1),
            ('manager', f'/api/courses/{course}/enrollments/?status=approved', 'results', 1, 1),
            ('learner', f'/api/courses/{course}/materials/', None, 1, 0),
            ('manager', f'/api/courses/{course}/materials/', None, 1, 0),
            ('learner', f'/api/courses/{course}/sessions/', None, 1, 0),
            ('manager', f'/api/courses/{course}/sessions/', None, 1, 0),
            ('manager', f'/api/courses/{course}/sessions/{self.session.pk}/attendance/', 'results', 1, 1),
            ('manager', '/api/question-bank/', None, 1, 0),
            ('manager', '/api/results/export/', None, 2, 0),
            ('manager', '/api/assignments/export/', None, 2, 0),
            ('manager', '/api/dashboard/', 'enrollments', 2, 0),
            ('learner', '/api/dashboard/', 'enrollments', 1, 0),
            ('manager', f'/api/exams/{exam}/insights/', None, None, 0),
            ('manager', '/api/administration/', None, None, 0),
            ('manager', f'/api/exams/{exam}/monitor/', 'results', 1, 1),
            ('manager', '/api/email/', 'results', 1, 0),
            ('manager', '/api/audit/', None, 1, 0),
            ('manager', f'/api/courses/{course}/versions/', 'versions', 1, 0),
            ('manager', f'/api/exams/{exam}/versions/', 'versions', 1, 0),
        ]

    def test_populated_pages_have_constant_query_counts(self):
        measured = {}
        for start, stop in [(0, 3), (3, 12)]:
            self.seed(start, stop)
            for role, path, key, multiplier, extra in self.routes():
                with self.subTest(rows=stop, role=role, route=path):
                    count, data = self.measure(role, path)
                    measured.setdefault((role, path), []).append(count)
                    if multiplier is not None:
                        rows = data[key] if key else data
                        self.assertEqual(rows if isinstance(rows, int) else len(rows), stop * multiplier + extra)
                    elif path.endswith('/insights/'):
                        self.assertEqual(data['summary']['total'], stop + 1)
                    elif path == '/api/administration/':
                        self.assertEqual(data['courses']['total'], stop)
        for (role, path), counts in measured.items():
            with self.subTest(role=role, route=path):
                self.assertEqual(len(counts), 2)
                small, large = counts
                print(f'QUERY {role} {path}: {small} -> {large}', flush=True)
                self.assertEqual(small, large)

    def test_exam_hot_paths_have_constant_query_counts(self):
        measured = {}
        for start, stop in [(0, 3), (3, 12)]:
            self.seed(start, stop)
            exam = self.exams[0]
            if start == 0:
                question = exam.questions.first()
                attempt = Attempt.objects.create(exam=exam, identity=self.identity, number=2,
                    style='internal', run='query-run', pass_score=60,
                    snapshot=[{'id': question.pk, 'type': 'single', 'description': 'Question',
                               'options': ['A', 'B'], 'solution': [0], 'points': 10}],
                    deadline=self.now + timedelta(hours=1))
                self.clients['learner'].runs[str(attempt.pk)] = attempt.run
                standard_exam = self.exams[2]
                standard_exam.style = 'standard'
                standard_exam.save(update_fields=['style'])
                standard_attempt = Attempt.objects.create(exam=standard_exam, identity=self.identity,
                    number=2, style='standard', pass_score=60, snapshot=attempt.snapshot,
                    deadline=self.now + timedelta(hours=1))
            Attempt.objects.filter(pk=attempt.pk).update(snapshot=list(exam.questions.values(
                'id', 'type', 'description', 'options', 'solution', 'points')))
            paths = [
                ('get', '/api/auth/session/', None),
                ('post', f'/api/exams/{exam.pk}/start/', {}),
                ('post', f'/api/exams/{self.exams[1].pk}/start/', {}),
                ('post', f'/api/exams/{standard_exam.pk}/start/', {}),
                ('patch', f'/api/attempts/{attempt.pk}/', {'answers': {str(question.pk): [0]}}),
                ('post', f'/api/attempts/{attempt.pk}/heartbeat/', {}),
                ('patch', f'/api/attempts/{standard_attempt.pk}/', {'answers': {str(question.pk): [0]}}),
                ('post', f'/api/attempts/{standard_attempt.pk}/heartbeat/', {}),
            ]
            for method, path, data in paths:
                with transaction.atomic():
                    self.clients['learner'].runs[str(attempt.pk)] = attempt.run
                    count, result = self.measure('learner', path, method, data)
                    measured.setdefault((method, path), []).append(count)
                    saved = standard_attempt if str(standard_attempt.pk) in path else attempt
                    if method == 'patch':
                        saved.refresh_from_db()
                        self.assertEqual(saved.answers, data['answers'])
                        self.assertEqual(result['answers'], data['answers'])
                    elif path.endswith('/heartbeat/'):
                        saved.refresh_from_db()
                        self.assertIsNotNone(saved.last_seen_at)
                    elif path.endswith('/start/'):
                        self.assertEqual(result['status'], 'in_progress')
                    transaction.set_rollback(True)
        for (method, path), (small, large) in measured.items():
            with self.subTest(method=method, route=path):
                print(f'QUERY {method.upper()} {path}: {small} -> {large}', flush=True)
                self.assertEqual(small, large)
