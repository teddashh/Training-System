"""Exam styles and the a5cd2055 regression specification.

The Standard* cases below retain the old release's test bodies and helpers.
Only names, standard fixture defaults and newer payload keys are adapted.
No git command is needed to run these tests.
"""

import io
import re
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from .models import (
    Attempt,
    AttemptBudget,
    AttemptReopening,
    AttemptTimeExtension,
    AuditEvent,
    Course,
    CourseAssessment,
    CourseSession,
    Enrollment,
    Exam,
    Identity,
    Invitation,
    OutboundEmail,
    Question,
    User,
)
from .reporting import question_analysis
from .roster_import import forget_answers
from .services import (
    finalize,
    finalize_if_expired,
    hash_token,
    identity_for_user,
    next_attempt_at,
    start_attempt,
)
from .timing import NO_TIME_LIMIT


def _standard_fixtures(cls):
    """All exams made by a historical fixture exercise the standard style."""
    original = cls.setUp

    def setUp(self):
        fixture_style = patch.object(Exam._meta.get_field("style"), "_get_default", lambda: "standard")
        fixture_style.start()
        self.addCleanup(fixture_style.stop)
        original(self)

    cls.setUp = setUp
    return cls


@_standard_fixtures
@override_settings(DEBUG=True)
class StandardCourseAssessmentTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('assessment-owner', role='training_scheduler')
        self.admin = User.objects.create_user('assessment-admin', role='admin')
        self.learner = User.objects.create_user('assessment-learner')
        self.course = Course.objects.create(owner=self.owner, title='Synthetic online course', published=True)
        self.other = Course.objects.create(owner=self.admin, title='Synthetic on-site course', published=True)
        self.exam = make_exam(self.admin)
        self.exam.audience = 'people'
        self.exam.save()
        self.exam.allowed_users.add(self.admin)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def link(self, course=None, attach=True):
        return self.client.post(f'/api/courses/{(course or self.course).pk}/assessments/', {'exam': self.exam.pk, 'attach': attach}, format='json')

    def test_revoked_participation_hides_new_admission_but_keeps_owned_attempt(self):
        self.exam.courses.add(self.course)
        row = Enrollment.objects.create(user=self.learner, course=self.course, status='approved')
        attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        row.status = 'cancelled'
        row.save()
        self.client.force_authenticate(self.learner)
        self.assertIn(self.client.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json').status_code, (403, 404))
        self.assertEqual(start_attempt(self.exam.pk, identity_for_user(self.learner)).pk, attempt.pk)
        self.assertEqual(self.client.get(f'/api/attempts/{attempt.pk}/').status_code, 200)
        finalize(attempt)
        self.assertEqual(self.client.get(f'/api/attempts/{attempt.pk}/').status_code, 200)

    def test_expired_attempt_offers_result_without_charging_another_start(self):
        exam = make_exam(self.admin)
        attempt = start_attempt(exam.pk, identity_for_user(self.learner))
        Attempt.objects.filter(pk=attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        self.client.force_authenticate(self.learner)
        summary = self.client.get(f'/api/exams/{exam.pk}/').data
        self.assertIsNone(summary['active_attempt_id'])
        self.assertEqual(summary['last_result']['id'], str(attempt.pk))
        self.assertIsNone(summary['last_result']['score'])
        response = self.client.get(f'/api/attempts/{attempt.pk}/')
        self.assertEqual(response.data['status'], 'graded')
        self.assertEqual(exam.attempt_set.count(), 1)

def policy_exam(owner, **changes):
    exam = Exam.objects.create(
        owner=owner,
        title="Controlled assessment",
        published=True,
        max_attempts=4,
        allow_skip=False,
        allow_response_review=False,
        **changes,
    )
    for index in range(3):
        Question.objects.create(
            exam=exam,
            position=index,
            description=f"Private question {index + 1}",
            type="single",
            options=["Correct", "Incorrect"],
            solution=[0],
            points=10,
        )
    return exam

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardExamPolicyTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('policy-owner', role='instructor')
        self.learner = User.objects.create_user('policy-learner', role='learner')
        self.other = User.objects.create_user('other-policy-owner', role='instructor')
        self.exam = policy_exam(self.owner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)

    def start(self):
        response = self.client.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn('no-store', response['Cache-Control'])
        return (Attempt.objects.get(pk=response.data['id']), response)

    def save(self, attempt, answers, *, submit=False, revision=None, **headers):
        attempt.refresh_from_db()
        method = self.client.post if submit else self.client.patch
        return method(f'/api/attempts/{attempt.pk}/', {'answers': answers, 'answer_revision': attempt.answer_revision if revision is None else revision}, format='json', **headers)

    def complete(self, attempt):
        answers = {}
        for question in attempt.snapshot:
            answers[str(question['id'])] = 'Written response' if question['type'] == 'essay' else 0
            response = self.save(attempt, answers)
            self.assertEqual(response.status_code, 200, response.content)
        result = self.save(attempt, answers, submit=True)
        self.assertEqual(result.status_code, 200, result.content)
        return result

    def test_locked_questions_cannot_be_read_or_answered_ahead(self):
        attempt, response = self.start()
        self.assertEqual(response.data['question_count'], 3)
        self.assertEqual(len(response.data['questions']), 1)
        self.assertNotIn('Private question 2', str(response.data))
        self.assertNotIn('questions', self.client.get(f'/api/exams/{self.exam.pk}/').data)
        first, second, third = (str(q['id']) for q in attempt.snapshot)
        for answers in ({second: 0}, {first: 0, second: 0}, {first: 0, third: 0}):
            rejected = self.save(attempt, answers)
            self.assertEqual(rejected.status_code, 400)
        attempt.refresh_from_db()
        self.assertEqual(attempt.answers, {})
        self.assertEqual(attempt.answer_revision, 0)
        self.assertEqual(attempt.unlocked_question_count, 1)
        saved = self.save(attempt, {first: 0})
        self.assertEqual(len(saved.data['questions']), 2)
        self.assertNotIn('Private question 3', str(saved.data))
        resumed, response = self.start()
        self.assertEqual(resumed.pk, attempt.pk)
        self.assertEqual(len(response.data['questions']), 2)
        self.assertEqual(AttemptBudget.objects.get(exam=self.exam).used, 1)

    def test_navigation_policy_is_frozen_and_randomized_order_stays_stable(self):
        self.exam.shuffle_questions = True
        self.exam.shuffle_options = True
        self.exam.questions_per_attempt = 2
        self.exam.save()
        with patch('training.services.secrets.SystemRandom.shuffle', side_effect=lambda items: items.reverse()):
            attempt, first = self.start()
        frozen = deepcopy(attempt.snapshot)
        self.exam.allow_skip = True
        self.exam.save()
        resumed, data = self.start()
        self.assertFalse(resumed.allow_skip)
        self.assertEqual(first.data['questions'], data.data['questions'])
        self.assertEqual(len(self.save(attempt, {str(frozen[0]['id']): 0}).data['questions']), 2)
        attempt.refresh_from_db()
        self.assertEqual(attempt.snapshot, frozen)
        self.client.force_authenticate(self.other)
        new, response = self.start()
        self.assertTrue(new.allow_skip)
        self.assertEqual(len(response.data['questions']), 2)

    def test_expiry_finalizes_only_saved_answers_without_requiring_completion(self):
        attempt, _ = self.start()
        first, second, _ = (str(q['id']) for q in attempt.snapshot)
        self.save(attempt, {first: 0})
        Attempt.objects.filter(pk=attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        late = self.save(attempt, {first: 1, second: 0}, submit=True, revision=0)
        self.assertEqual(late.status_code, 200)
        self.assertEqual(late.data['status'], 'graded')
        self.assertEqual(late.data['questions'], [])
        attempt.refresh_from_db()
        self.assertEqual(attempt.answers, {first: 0})
        self.assertAlmostEqual(attempt.score, 33.33, places=2)
        next_attempt, _ = self.start()
        Attempt.objects.filter(pk=next_attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        call_command('expire_attempts', stdout=io.StringIO())
        next_attempt.refresh_from_db()
        self.assertEqual(next_attempt.status, 'graded')
        self.assertEqual(next_attempt.score, 0)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardRoundRegressionTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('audit-owner', role='instructor')
        self.learner = User.objects.create_user('audit-learner')
        self.client = APIClient()
        self.client.force_authenticate(self.learner)

    def test_expired_attempt_finalized_when_retry_denied(self):
        exam = make_exam(self.owner, limit=1)
        attempt = start_attempt(exam.pk, identity_for_user(self.learner))
        attempt.deadline = timezone.now() - timedelta(seconds=1)
        attempt.save(update_fields=['deadline'])
        response = self.client.post(f'/api/exams/{exam.pk}/start/', {}, format='json')
        self.assertEqual(response.status_code, 403)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardInvitationWorkflowTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('organizer', role='admin')
        self.member = User.objects.create_user('member', 'member@example.com', employee_id='EMP101', display_name='Member One')
        self.exam = make_exam(self.admin)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def payload(self, **changes):
        return {'exam': self.exam.pk, 'csv': 'key,verification_email\nEMP101,\nguest@example.com,\n', 'request_id': str(uuid.uuid4()), 'apply': False, **changes}

    def bulk(self, payload):
        return self.client.post('/api/invitations/bulk/', payload, format='json')

    def test_disabling_account_blocks_existing_guest_session_and_attempt(self):
        issued = self.client.post('/api/invitations/issue/', {'exam': self.exam.pk, 'key': 'EMP101'}, format='json').json()
        guest = APIClient()
        token = issued['url'].split('#')[1]
        self.assertEqual(guest.post('/api/guest/exchange/', {'token': token}).status_code, 200)
        attempt = guest.post('/api/guest/exam/', {}).json()
        User.objects.filter(pk=self.member.pk).update(is_active=False)
        self.assertEqual(guest.get('/api/guest/exam/').status_code, 403)
        self.assertEqual(guest.post('/api/guest/exam/', {}).status_code, 403)
        self.assertEqual(guest.get(f"/api/attempts/{attempt['id']}/").status_code, 403)
        self.assertEqual(guest.patch(f"/api/attempts/{attempt['id']}/", {'answers': {}, 'answer_revision': 0}, format='json').status_code, 403)
        self.assertEqual(APIClient().post('/api/guest/exchange/', {'token': token}).status_code, 403)
        history = self.client.get('/api/invitations/?page=1&status=blocked').json()
        self.assertEqual(history['count'], 1)
        self.assertEqual(AttemptBudget.objects.get().used, 1)

    def test_resume_only_status_and_idempotent_revoke_preserve_budget(self):
        data = self.payload(csv='key\nmember@example.com\n', apply=True, require_email_verification=False)
        item = self.bulk(data).json()['invitations'][0]
        inv = Invitation.objects.get(pk=item['id'])
        start_attempt(self.exam.pk, inv.identity, inv)
        page = self.client.get('/api/invitations/?page=1&status=resume_only').json()
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['results'][0]['remaining_new_attempts'], 0)
        for _ in range(2):
            self.assertEqual(self.client.post(f'/api/invitations/{inv.pk}/revoke/', {}).status_code, 200)
        self.assertEqual(AuditEvent.objects.filter(action='invitation.revoked').count(), 1)
        self.assertEqual(self.client.get('/api/invitations/?page=1&status=revoked').json()['count'], 1)
        self.assertEqual(AttemptBudget.objects.get().used, 1)

@_standard_fixtures
@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class StandardGeneralInvitationTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('general-owner', role='admin')
        self.exam = make_exam(self.owner, limit=3)
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)

    def create_link(self, **changes):
        response = self.manager.post('/api/general-invitations/', {'exam': self.exam.pk, **changes}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response['Cache-Control'], 'no-store')
        return response.json()

    def exchange(self, link, client=None):
        client = client or APIClient()
        response = client.post('/api/guest/exchange/', {'token': link['url'].split('#')[1]}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json(), {'email_required': True, 'title': self.exam.title, 'style': 'standard'})
        return client

    def send_code(self, client, email='visitor@example.com'):
        import re

        from django.core import mail
        response = client.post('/api/guest/email/request/', {'email': email}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(mail.outbox[-1].to, [email.strip().casefold()])
        return re.search('\\b\\d{6}\\b', mail.outbox[-1].body).group()

    def verify(self, client, code):
        return client.post('/api/guest/email/verify/', {'code': code}, format='json')

    def enter(self, link, email='visitor@example.com'):
        client = self.exchange(link)
        response = self.verify(client, self.send_code(client, email))
        self.assertEqual(response.status_code, 200, response.content)
        return (client, response.json())

    def test_g2_people_have_separate_budgets_and_returning_person_resumes(self):
        link = self.create_link(own_rules=True, max_attempts=2, attempt_reset_minutes=0, retry_interval_minutes=0)
        first, _ = self.enter(link)
        attempt = first.post('/api/guest/exam/', {}, format='json').json()
        second, info = self.enter(link, 'second@example.com')
        self.assertEqual(info['remaining'], 2)
        other = second.post('/api/guest/exam/', {}, format='json').json()
        self.assertNotEqual(other['id'], attempt['id'])
        returned, info = self.enter(link, 'VISITOR@example.com')
        self.assertEqual(info['active_attempt_id'], attempt['id'])
        self.assertEqual(info['remaining'], 1)
        self.assertEqual(returned.post('/api/guest/exam/', {}, format='json').json()['id'], attempt['id'])
        self.assertEqual(Invitation.objects.count(), 2)
        self.assertEqual(AttemptBudget.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action='invitation.created').count(), 2)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardMonitoringTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('monitor-owner', role='instructor')
        self.learner = User.objects.create_user('monitor-learner', 'monitor@example.com', display_name='Morgan Learner', employee_id='MON-001', department='Operations')
        self.exam = make_exam(self.owner, essay=True)
        self.attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)
        self.participant = APIClient()
        self.participant.force_authenticate(self.learner)
        self.monitor = f'/api/exams/{self.exam.pk}/monitor/'
        self.detail = f'/api/attempts/{self.attempt.pk}/'
        self.extensions = self.detail + 'extensions/'

    def grant(self, **overrides):
        return self.manager.post(self.extensions, {'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Network interruption', **overrides}, format='json')

    def test_filters_pagination_expiry_and_recent_contact_are_truthful(self):
        Attempt.objects.filter(pk=self.attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        second = start_attempt(self.exam.pk, self.attempt.identity)
        Attempt.objects.filter(pk=second.pk).update(last_seen_at=timezone.now() - timedelta(seconds=61))
        data = self.manager.get(self.monitor, {'search': 'MON-001', 'page_size': 1}).data
        self.assertEqual((data['count'], data['pages'], data['summary']['recent']), (2, 2, 0))
        self.assertEqual(data['results'][0]['id'], str(second.pk))
        self.assertFalse(data['results'][0]['recent'])
        data = self.manager.get(self.monitor, {'number': 1, 'status': 'pending_review'}).data
        self.assertEqual(data['count'], 1)
        self.assertEqual(data['summary']['in_progress'], 0)
        self.assertEqual(self.manager.get(self.monitor, {'search': 'absent'}).data['count'], 0)
        for params in [{'number': 0}, {'page_size': 101}, {'page': 'no'}, {'status': 'unknown'}]:
            self.assertEqual(self.manager.get(self.monitor, params).status_code, 400)
        Attempt.objects.filter(pk=second.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.manager.get(self.monitor, {'status': 'pending_review'}).data['count'], 2)
        self.assertEqual(AuditEvent.objects.filter(action='attempt.submitted').count(), 2)

    def test_extension_is_idempotent_audited_and_preserves_all_participant_evidence(self):
        key = str(self.attempt.snapshot[0]['id'])
        self.participant.patch(self.detail, {'answers': {key: 1}}, format='json')
        before = Attempt.objects.values().get(pk=self.attempt.pk)
        request_id = str(uuid.uuid4())
        first = self.grant(request_id=request_id)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(self.grant(request_id=request_id).status_code, 200)
        self.assertEqual(self.grant(request_id=request_id, minutes=11).status_code, 409)
        after = Attempt.objects.values().get(pk=self.attempt.pk)
        for field in before.keys() - {'deadline', 'extra_time_minutes'}:
            self.assertEqual(before[field], after[field], field)
        self.assertEqual(after['deadline'], before['deadline'] + timedelta(minutes=10))
        self.assertEqual(after['extra_time_minutes'], 10)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.assertEqual(Attempt.objects.count(), 1)
        event = AuditEvent.objects.get(action='attempt.time_extended')
        self.assertEqual(event.actor, self.owner)
        self.assertEqual(event.detail['reason'], 'Network interruption')
        self.assertEqual(event.detail['new_deadline'], after['deadline'].isoformat())
        self.assertEqual(self.manager.get(self.extensions).data['count'], 1)
        self.attempt.refresh_from_db()
        finalize(self.attempt)
        self.assertEqual(self.grant(request_id=request_id).status_code, 200)
        self.assertEqual(AttemptTimeExtension.objects.count(), 1)

    def test_extended_account_and_guest_resume_after_exam_close_without_budget_charge(self):
        closed = timezone.now() + timedelta(minutes=2)
        self.exam.ends_at = closed
        self.exam.save()
        Attempt.objects.filter(pk=self.attempt.pk).update(deadline=closed)
        invitation = Invitation.objects.create(exam=self.exam, identity=self.attempt.identity, created_by=self.owner, token_hash=hash_token('monitor-guest'), max_attempts=1, expires_at=timezone.now() + timedelta(days=1))
        guest = APIClient()
        self.assertEqual(guest.post('/api/guest/exchange/', {'token': 'monitor-guest'}).status_code, 200)
        self.assertEqual(self.grant(minutes=10).status_code, 201)
        with patch('django.utils.timezone.now', return_value=closed + timedelta(minutes=1)):
            account = self.participant.post(f'/api/exams/{self.exam.pk}/start/', {}).data
            linked = guest.post('/api/guest/exam/', {}).data
            self.assertEqual(account['id'], str(self.attempt.pk))
            self.assertEqual(linked['id'], str(self.attempt.pk))
            self.assertEqual(guest.post(self.detail + 'heartbeat/', {}).data['status'], 'in_progress')
            other = User.objects.create_user('late-monitor')
            self.participant.force_authenticate(other)
            self.assertEqual(self.participant.post(f'/api/exams/{self.exam.pk}/start/', {}).status_code, 403)
        invitation.refresh_from_db()
        self.assertEqual(invitation.used, 0)
        self.assertEqual(AttemptBudget.objects.get().used, 1)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardConcurrentMonitoringTests(TransactionTestCase):

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Row-lock verification requires PostgreSQL.')
        self.owner = User.objects.create_user('concurrent-monitor', role='instructor')
        self.exam = make_exam(self.owner)
        self.attempt = start_attempt(self.exam.pk, identity_for_user(self.owner))
        self.endpoint = f'/api/attempts/{self.attempt.pk}/'

    def request(self, suffix, payload, method='post'):
        try:
            client = APIClient()
            client.force_authenticate(User.objects.get(pk=self.owner.pk))
            return getattr(client, method)(self.endpoint + suffix, payload, format='json').status_code
        finally:
            connections.close_all()

    def test_expiry_worker_reports_and_monitor_recheck_deadline_after_lock_wait(self):
        for consumer in ('worker', 'results', 'monitor'):
            with self.subTest(consumer=consumer):
                Attempt.objects.filter(pk=self.attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1))
                waiting = Event()

                def observe(execute, sql, params, many, context, waiting=waiting):
                    if 'FOR UPDATE' in sql:
                        waiting.set()
                    return execute(sql, params, many, context)

                def expire(consumer=consumer, observe=observe):
                    try:
                        with connection.execute_wrapper(observe):
                            if consumer == 'worker':
                                out = io.StringIO()
                                call_command('expire_attempts', stdout=out)
                                return out.getvalue()
                            client = APIClient()
                            client.force_authenticate(User.objects.get(pk=self.owner.pk))
                            path = '/api/results/' if consumer == 'results' else f'/api/exams/{self.exam.pk}/monitor/'
                            return client.get(path).status_code
                    finally:
                        connections.close_all()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        row = Attempt.objects.select_for_update().get(pk=self.attempt.pk)
                        row.deadline = timezone.now() + timedelta(minutes=5)
                        row.save(update_fields=['deadline'])
                        pending = pool.submit(expire)
                        self.assertTrue(waiting.wait(timeout=5))
                    result = pending.result(timeout=10)
                self.assertEqual(result, 'Finalized 0 expired attempts.\n' if consumer == 'worker' else 200)
                self.attempt.refresh_from_db()
                self.assertEqual(self.attempt.status, 'in_progress')
        self.assertFalse(AuditEvent.objects.filter(action='attempt.submitted').exists())

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardOperationsTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('ops-admin', 'ops-admin@example.com', 'Safe-local-password-123', role='admin')
        self.instructor = User.objects.create_user('instructor', role='instructor')
        self.learner = User.objects.create_user('participant', 'participant@example.com', 'Safe-local-password-123', department='Quality')
        self.other = User.objects.create_user('other-participant', department='Quality')
        self.course = Course.objects.create(owner=self.instructor, title='Required safety', published=True, blocks=[{'type': 'text', 'text': 'Safety lesson'}])
        self.exam = make_exam(self.instructor)
        self.client = APIClient()
        self.client.force_authenticate(self.instructor)

    def assign(self, **extra):
        data = {'kind': 'course', 'target_id': self.course.pk, 'audience': 'people', 'people': [self.learner.pk], 'due_at': (timezone.now() - timedelta(days=1)).isoformat()}
        return self.client.post('/api/assignments/', {**data, **extra}, format='json')

    def test_randomized_snapshot_grades_original_correct_options_and_resumes(self):
        for index in range(4):
            Question.objects.create(exam=self.exam, type='multiple', description=f'Question {index}', options=['Safe', 'Unsafe', 'Also safe'], solution=[0, 2])
        self.exam.shuffle_questions = self.exam.shuffle_options = True
        self.exam.questions_per_attempt = 3
        self.exam.save()
        with patch('training.services.secrets.SystemRandom') as rng:
            rng.return_value.sample.return_value = [0, 1, 2]
            rng.return_value.shuffle.side_effect = lambda values: values.reverse()
            attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.assertEqual(len(attempt.snapshot), 3)
        for q in attempt.snapshot:
            original = self.exam.questions.get(pk=q['id'])
            self.assertEqual({q['options'][i] for i in q['solution']}, {original.options[i] for i in original.solution})
        resumed = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.assertEqual(attempt.snapshot, resumed.snapshot)
        attempt.answers = {str(q['id']): q['solution'] for q in attempt.snapshot}
        finalize(attempt)
        self.assertEqual(attempt.score, 100)

def numeric(**changes):
    return {
        "description": "Enter a valid calibration value",
        "type": "numeric",
        "options": [],
        "solution": ["0.3", "10"],
        "answer_tolerances": ["0.1", "0.02"],
        "points": 10,
        **changes,
    }

def ordering(**changes):
    return {
        "description": "Arrange the safety procedure",
        "type": "ordering",
        "options": ["Isolate", "Verify", "Maintain"],
        "solution": [0, 1, 2],
        "points": 10,
        **changes,
    }

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardStructuredAssessmentTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('structured-owner', role='instructor')
        self.learner = User.objects.create_user('structured-learner', role='learner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.exam = Exam.objects.create(owner=self.owner, title='Structured exam', published=True, max_attempts=5)
        self.numeric = Question.objects.create(exam=self.exam, position=0, **numeric())
        self.integer = Question.objects.create(exam=self.exam, position=1, **numeric(type='integer', solution=['42', '-42'], answer_tolerances=[]))
        self.ordering = Question.objects.create(exam=self.exam, position=2, **ordering())

    def correct_answers(self, attempt):
        return {str(q['id']): q['solution'] if q['type'] == 'ordering' else '10.02' if q['type'] == 'numeric' else '-42' for q in attempt.snapshot}

    def test_attempt_freezes_rules_and_order_with_private_answers(self):
        with patch('training.services.secrets.SystemRandom.shuffle', side_effect=lambda values: values.reverse()):
            attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        frozen = deepcopy(attempt.snapshot)
        self.assertEqual(frozen[2]['options'], ['Maintain', 'Verify', 'Isolate'])
        self.assertEqual(frozen[2]['solution'], [2, 1, 0])
        self.numeric.answer_tolerances = ['0', '0']
        self.numeric.solution = ['100', '200']
        self.numeric.save()
        self.ordering.solution = [2, 1, 0]
        self.ordering.save()
        resumed = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.assertEqual(resumed.pk, attempt.pk)
        self.assertEqual(resumed.snapshot, frozen)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.client.force_authenticate(self.learner)
        url = f'/api/attempts/{attempt.pk}/'
        visible = self.client.get(url).json()
        for question in visible['questions']:
            self.assertNotIn('solution', question)
            self.assertNotIn('answer_tolerances', question)
        submitted = self.client.post(url, {'answers': self.correct_answers(attempt), 'answer_revision': 0}, format='json')
        self.assertEqual(submitted.status_code, 200, submitted.content)
        self.assertEqual(submitted.json()['score'], 100)
        self.assertEqual(submitted.json()['status'], 'graded')
        self.client.force_authenticate(self.owner)
        review = self.client.get(f'/api/results/{attempt.pk}/review/').json()
        self.assertEqual(review['questions'][0]['answer_tolerances'], ['0.1', '0.02'])
        self.assertTrue(all(row['full_credit_rate'] == 100 for row in question_analysis(Attempt.objects.filter(pk=attempt.pk))))

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardReopeningTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('reopen-owner', role='instructor')
        self.learner = User.objects.create_user('reopen-learner', 'reopen@example.com')
        self.exam = make_exam(self.owner, essay=True)
        self.attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)
        self.participant = APIClient()
        self.participant.force_authenticate(self.learner)
        self.detail = f'/api/attempts/{self.attempt.pk}/'
        self.endpoint = self.detail + 'reopenings/'
        self.review = f'/api/results/{self.attempt.pk}/review/'
        self.choice, self.essay = [str(q['id']) for q in self.attempt.snapshot]

    def submit(self):
        self.attempt.refresh_from_db()
        response = self.participant.post(self.detail, {'answer_revision': self.attempt.answer_revision, 'answers': {self.choice: 1, self.essay: 'Original evidence'}}, format='json')
        self.assertEqual(response.status_code, 200)
        self.attempt.refresh_from_db()

    def payload(self, **changes):
        self.attempt.refresh_from_db()
        return {'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Restore interrupted assessment', 'answer_revision': self.attempt.answer_revision, 'submitted_at': self.attempt.submitted_at.isoformat() if self.attempt.submitted_at else timezone.now().isoformat(), **changes}

    def reopen(self, **changes):
        return self.manager.post(self.endpoint, self.payload(**changes), format='json')

    def test_inspection_expires_saved_answers_without_accepting_edits(self):
        Attempt.objects.filter(pk=self.attempt.pk).update(deadline=timezone.now() - timedelta(seconds=1), answers={self.choice: 1})
        result = self.manager.get(self.detail + 'inspection/')
        self.assertEqual(result.data['status'], 'pending_review')
        self.assertEqual(result.data['answers'], {self.choice: 1})
        self.assertEqual(AuditEvent.objects.filter(action='attempt.submitted').count(), 1)

    def test_only_latest_attempt_can_reopen_and_access_rules_remain_enforced(self):
        self.submit()
        for model, changes in ((self.exam, {'published': False}), (self.learner, {'is_active': False})):
            for field, value in changes.items():
                setattr(model, field, value)
            model.save()
            self.assertEqual(self.reopen().status_code, 403)
            for field in changes:
                setattr(model, field, True)
            model.save()
        newer = start_attempt(self.exam.pk, self.attempt.identity)
        self.assertEqual(self.reopen().status_code, 409)
        finalize(newer)
        self.assertEqual(self.reopen().status_code, 409)
        self.assertFalse(AttemptReopening.objects.exists())

    def test_reopened_guest_resumes_after_closing_without_consuming_limits(self):
        invitation = Invitation.objects.create(exam=self.exam, identity=self.attempt.identity, token_hash=hash_token('reopening-guest'), max_attempts=1, used=1, expires_at=timezone.now() + timedelta(days=1), created_by=self.owner)
        self.attempt.invitation = invitation
        self.attempt.save()
        self.submit()
        for changes in ({'revoked': True}, {'expires_at': timezone.now() - timedelta(seconds=1)}):
            Invitation.objects.filter(pk=invitation.pk).update(**changes)
            self.assertEqual(self.reopen().status_code, 403)
            Invitation.objects.filter(pk=invitation.pk).update(revoked=False, expires_at=timezone.now() + timedelta(days=1))
        self.exam.ends_at = timezone.now() - timedelta(minutes=1)
        self.exam.save()
        self.assertEqual(self.reopen().status_code, 201)
        resumed = start_attempt(self.exam.pk, self.attempt.identity, invitation)
        self.assertEqual(resumed.pk, self.attempt.pk)
        self.assertEqual(AttemptBudget.objects.get(exam=self.exam).used, 1)
        invitation.refresh_from_db()
        self.assertEqual(invitation.used, 1)
        guest = APIClient()
        self.assertEqual(guest.post('/api/guest/exchange/', {'token': 'reopening-guest'}, format='json').status_code, 200)
        self.assertEqual(guest.post('/api/guest/exam/', {}).data['id'], str(self.attempt.pk))
        self.assertEqual(guest.get(self.detail).status_code, 200)
        Invitation.objects.filter(pk=invitation.pk).update(revoked=True)
        self.assertEqual(guest.get(self.detail).status_code, 403)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardConcurrentReopeningTests(TransactionTestCase):

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Row-lock verification requires PostgreSQL.')
        self.owner = User.objects.create_user('concurrent-reopen', role='instructor')
        self.exam = make_exam(self.owner)
        self.attempt = start_attempt(self.exam.pk, identity_for_user(self.owner))
        finalize(self.attempt)
        self.payload = {'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Recovery', 'answer_revision': 0, 'submitted_at': self.attempt.submitted_at.isoformat()}

    def post(self, path, payload):
        try:
            client = APIClient()
            client.force_authenticate(User.objects.get(pk=self.owner.pk))
            return client.post(path, payload, format='json').status_code
        finally:
            connections.close_all()

    def reopen(self, payload=None):
        return self.post(f'/api/attempts/{self.attempt.pk}/reopenings/', payload or self.payload)

    def test_start_racing_reopening_leaves_exactly_one_active_paper(self):

        def start():
            try:
                return start_attempt(self.exam.pk, self.attempt.identity).pk
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            grant = pool.submit(self.reopen)
            started = pool.submit(start)
            status, started_id = (grant.result(timeout=10), started.result(timeout=10))
        active = Attempt.objects.get(exam=self.exam, status='in_progress')
        self.assertEqual(active.pk, started_id)
        self.assertEqual(AttemptBudget.objects.get(exam=self.exam).used, 1 if status == 201 else 2)
        self.assertEqual(status, 201 if started_id == self.attempt.pk else 409)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardReportingTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('report-owner', role='instructor')
        self.admin = User.objects.create_user('report-admin', role='admin')
        self.learner = User.objects.create_user('report-learner', display_name='Taylor', department='Quality')
        self.other = User.objects.create_user('report-other', display_name='Sofia', department='Operations')
        self.exam = make_exam(self.owner, limit=10)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def attempt(self, user=None, correct=True, exam=None):
        attempt = start_attempt((exam or self.exam).pk, identity_for_user(user or self.learner))
        attempt.answers = {str(q['id']): q['solution'] if correct else [] for q in attempt.snapshot}
        finalize(attempt)
        return attempt

    def test_date_filters_use_submission_time_and_expired_attempts_finalize_before_filtering(self):
        recent = self.attempt()
        old = self.attempt(self.other)
        Attempt.objects.filter(pk=old.pk).update(submitted_at=timezone.now() - timedelta(days=40))
        Attempt.objects.filter(pk=recent.pk).update(started_at=timezone.now() - timedelta(days=40))
        current = start_attempt(self.exam.pk, identity_for_user(self.other))
        Attempt.objects.filter(pk=current.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        response = self.client.get('/api/results/?page=1&days=7&status=graded')
        self.assertEqual(response.data['count'], 2)
        current.refresh_from_db()
        self.assertEqual(current.status, 'graded')
        self.assertNotIn(str(old.pk), str(response.data))

    def test_effective_budget_and_active_attempt_are_private_to_the_current_user(self):
        identity = identity_for_user(self.learner)
        AttemptBudget.objects.create(exam=self.exam, identity=identity, limit_override=1)
        active = start_attempt(self.exam.pk, identity)
        self.client.force_authenticate(self.learner)
        data = self.client.get(f'/api/exams/{self.exam.pk}/').data
        self.assertEqual((data['effective_attempt_limit'], data['attempts_used'], data['attempts_remaining']), (1, 1, 0))
        self.assertEqual(data['active_attempt_id'], str(active.pk))
        self.client.force_authenticate(self.other)
        data = self.client.get(f'/api/exams/{self.exam.pk}/').data
        self.assertEqual(data['effective_attempt_limit'], 10)
        self.assertIsNone(data['active_attempt_id'])
        finalize(active)
        self.client.force_authenticate(self.learner)
        self.assertIsNone(self.client.get(f'/api/exams/{self.exam.pk}/').data['active_attempt_id'])

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardRetryIntervalTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('retry-owner', role='instructor')
        self.user = User.objects.create_user('retry-user', 'retry@example.com', employee_id='RETRY-01')
        self.identity = identity_for_user(self.user)
        self.exam = make_exam(self.owner, limit=5)
        self.exam.retry_interval_minutes = 60
        self.exam.save()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def invite(self, token='retry-token', identity=None):
        return Invitation.objects.create(exam=self.exam, identity=identity or self.identity, created_by=self.owner, token_hash=hash_token(token), max_attempts=3, expires_at=timezone.now() + timedelta(days=2))

    def start_and_finish(self):
        attempt = start_attempt(self.exam.pk, self.identity)
        finalize(attempt)
        return attempt

    def test_active_account_and_guest_resume_before_retry_time_without_charging(self):
        invitation = self.invite()
        invitation.max_attempts = 1
        invitation.save()
        attempt = start_attempt(self.exam.pk, self.identity, invitation)
        for access in [None, invitation]:
            self.assertEqual(start_attempt(self.exam.pk, self.identity, access).pk, attempt.pk)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        invitation.refresh_from_db()
        self.assertEqual(invitation.used, 1)
        data = self.client.get(f'/api/exams/{self.exam.pk}/').json()
        self.assertEqual(data['active_attempt_id'], str(attempt.pk))
        self.assertEqual(data['next_attempt_at'], next_attempt_at(self.exam, attempt.started_at).isoformat())

    def test_expired_attempt_does_not_restart_retry_clock(self):
        first = start_attempt(self.exam.pk, self.identity)
        Attempt.objects.filter(pk=first.pk).update(answers={str(first.snapshot[0]['id']): 1})
        with (
            patch('training.services.timezone.now', return_value=first.started_at + timedelta(minutes=40)),
            self.assertRaises(PermissionDenied),
        ):
            start_attempt(self.exam.pk, self.identity)
        with patch('training.services.timezone.now', return_value=first.started_at + timedelta(minutes=60)):
            second = start_attempt(self.exam.pk, self.identity)
        first.refresh_from_db()
        self.assertEqual(first.score, 100)
        self.assertEqual(second.number, 2)
        self.assertEqual(AttemptBudget.objects.get().used, 2)

@_standard_fixtures
class StandardConcurrentRetryTests(TransactionTestCase):

    def test_parallel_account_and_guest_retries_share_one_start(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Row-lock concurrency verification requires PostgreSQL.')
        user = User.objects.create_user('parallel-retry', email='parallel-retry@example.com')
        identity = identity_for_user(user)
        exam = make_exam(user, limit=5)
        exam.retry_interval_minutes = 60
        exam.save()
        first = start_attempt(exam.pk, identity)
        finalize(first)
        inv = Invitation.objects.create(exam=exam, identity=identity, created_by=user, token_hash=hash_token('parallel-retry'), expires_at=timezone.now() + timedelta(days=1), max_attempts=5)

        def start(use_guest):
            try:
                try:
                    result = start_attempt(exam.pk, Identity.objects.get(pk=identity.pk), Invitation.objects.get(pk=inv.pk) if use_guest else None)
                    return str(result.pk)
                except PermissionDenied as error:
                    return error.detail['code']
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(start, [True, False, True, False])), ['retry_wait'] * 4)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        inv.refresh_from_db()
        self.assertEqual(inv.used, 0)
        Attempt.objects.filter(pk=first.pk).update(started_at=timezone.now() - timedelta(minutes=61))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(start, [True, False, True, False]))
        self.assertEqual(len(set(results)), 1)
        self.assertNotEqual(results[0], 'retry_wait')
        self.assertEqual(AttemptBudget.objects.get().used, 2)
        inv.refresh_from_db()
        second = Attempt.objects.get(pk=results[0])
        self.assertEqual(inv.used, 1 if second.invitation_id else 0)

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardConcurrentRoundSessionTests(TransactionTestCase):

    def test_simultaneous_round_renewal_creates_one_attempt(self):
        if connection.vendor != 'postgresql':
            self.skipTest('PostgreSQL row locks required')
        owner = User.objects.create_user('renew-owner', role='admin')
        identity = identity_for_user(owner)
        exam = make_exam(owner, limit=2)
        exam.attempt_reset_minutes = 1
        exam.save()
        for _ in range(2):
            finalize(start_attempt(exam.pk, identity))
        Attempt.objects.update(graded_at=timezone.now() - timedelta(minutes=2))

        def start(_):
            try:
                return str(start_attempt(exam.pk, identity).pk)
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(start, range(4)))
        self.assertEqual(len(set(results)), 1)
        budget = AttemptBudget.objects.get()
        self.assertEqual((budget.used, budget.round_number, budget.round_start_used), (3, 2, 2))

class TrainingFixture:
    def setUp(self):
        cache.clear()
        forget_answers()
        self.owner = User.objects.create_user('roster-organizer', role='training_scheduler')
        self.other = User.objects.create_user('other-organizer', role='training_scheduler')
        self.user = self.person('alex', display_name='Alex Rivera', employee_id='E100', department='Practice')
        self.now = timezone.now()
        self.course = Course.objects.create(owner=self.owner, title='Synthetic safety training', published=True,
                                            delivery_mode='scheduled', venue='onsite')
        self.session = self.make_session()
        self.second = self.make_session(title='Afternoon', starts_at=self.now + timedelta(days=3),
                                        ends_at=self.now + timedelta(days=3, hours=1))
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.root = f'/api/courses/{self.course.pk}/'

    def person(self, name, **extra):
        return User.objects.create_user(name, email=f'{name}@example.com', **extra)

    def make_session(self, **extra):
        return CourseSession.objects.create(**{'course': self.course, 'title': 'Morning',
            'starts_at': self.now + timedelta(days=2), 'ends_at': self.now + timedelta(days=2, hours=1),
            'location': 'Building C, Room 12', **extra})

    def roster(self, **extra):
        return self.client.post(self.root + 'roster/', {'session': self.session.pk, 'people': [self.user.pk], **extra}, format='json')

    def seat(self, person=None, **extra):
        return Enrollment.objects.create(**{'course': self.course, 'session': self.session, 'user': person or self.user,
            'status': 'approved', 'requested_at': self.now - timedelta(days=1), **extra})

    def quiz(self, *, allow_before_session_end=False, **extra):
        exam = make_exam(self.owner)
        for field, value in {'audience': 'course', **extra}.items():
            setattr(exam, field, value)
        exam.save()
        CourseAssessment.objects.create(course=self.course, exam=exam, release='after_session',
                                        allow_before_session_end=allow_before_session_end)
        return exam

    def training_payload(self, **extra):
        return {'request_id': str(uuid.uuid4()), 'title': 'Forklift refresher', 'sessions': [
            {'title': '', 'starts_at': self.session.starts_at.isoformat(), 'ends_at': self.session.ends_at.isoformat(),
             'location': 'Building C, Room 12'},
            {'title': '', 'starts_at': self.second.starts_at.isoformat(), 'ends_at': self.second.ends_at.isoformat(),
             'location': 'Building C, Room 12', 'capacity': 30}], **extra}

    def ended(self, hours=1):
        self.session.starts_at = self.now - timedelta(hours=hours + 1)
        self.session.ends_at = self.now - timedelta(hours=hours)
        self.session.save()

@_standard_fixtures
@override_settings(DEBUG=True, EMAIL_NOTIFICATIONS_ENABLED=True)
class StandardSimpleTrainingTests(TrainingFixture, TestCase):

    def test_gated_admission_and_effective_start_everywhere(self):
        self.seat()
        exam = self.quiz()
        self.client.force_authenticate(self.user)
        for data in (self.client.get(f'/api/exams/{exam.pk}/').data, self.client.get('/api/exams/').data[0], self.client.get(self.root).data['assessments'][0], self.client.get(f'/api/exams/{exam.pk}/budget/').data):
            self.assertEqual(timezone.datetime.fromisoformat(str(data['starts_at']).replace('Z', '+00:00')), self.session.ends_at)
        with self.assertRaises(PermissionDenied):
            start_attempt(exam.pk, identity_for_user(self.user))
        with patch('django.utils.timezone.now', return_value=self.session.ends_at):
            attempt = start_attempt(exam.pk, identity_for_user(self.user))
        self.session.cancelled = True
        self.session.save()
        with patch('django.utils.timezone.now', return_value=self.session.ends_at + timedelta(seconds=1)):
            self.assertEqual(start_attempt(exam.pk, identity_for_user(self.user)).pk, attempt.pk)
        Attempt.objects.filter(pk=attempt.pk).update(status='graded', passed=False)
        with self.assertRaises(PermissionDenied):
            start_attempt(exam.pk, identity_for_user(self.user))

@_standard_fixtures
@override_settings(DEBUG=True, EMAIL_NOTIFICATIONS_ENABLED=True)
class StandardSimpleTrainingRoundTwoTests(TrainingFixture, TestCase):
    """Round 2: checking people before a course exists, rosters per session, pasted lists,
    the public seat hint, absent people, short mails, the sign-in sheet and the catalogue guard."""

    def check(self, *rosters, **extra):
        return self.client.post('/api/trainings/check-people/', {'rosters': list(rosters), **extra}, format='json')

    def writes(self):
        return (User.objects.count(), Enrollment.objects.count(), AuditEvent.objects.count(), OutboundEmail.objects.count(), Course.objects.count())

    def test_absent_person_gets_no_after_session_access_until_corrected(self):
        row = self.seat()
        exam = self.quiz()
        self.ended()
        self.client.force_authenticate(self.user)

        def access():
            from .services import in_exam_audience
            listed = [item['id'] for item in self.client.get('/api/exams/').data]
            rows = self.client.get(self.root).data['assessments']
            budget = self.client.get(f'/api/exams/{exam.pk}/budget/').data
            detail = self.client.get(f'/api/exams/{exam.pk}/')
            return (in_exam_audience(exam, self.user), exam.pk in listed, bool(rows and rows[0]['available_to_me']), bool(budget.get('available_to_me')), detail.status_code == 200)
        self.assertEqual(access(), (True,) * 5)
        row.attendance = 'absent'
        row.save()
        self.assertEqual(access(), (False,) * 5)
        with self.assertRaises(PermissionDenied):
            start_attempt(exam.pk, identity_for_user(self.user))
        row.attendance = 'present'
        row.save()
        self.assertEqual(access(), (True,) * 5)
        attempt = start_attempt(exam.pk, identity_for_user(self.user))
        row.attendance = 'absent'
        row.save()
        self.assertEqual(start_attempt(exam.pk, identity_for_user(self.user)).pk, attempt.pk)

def text_question(**changes):
    return {
        "description": "Enter the release phrase with the required capitalization and spacing",
        "type": "short",
        "options": [],
        "solution": ["Release  Ready\nChecked", "Approved"],
        "answer_matching": ["exact", "lower"],
        "points": 10,
        **changes,
    }

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardTextAssessmentTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('text-owner', role='instructor')
        self.learner = User.objects.create_user('text-learner', role='learner')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.exam = Exam.objects.create(owner=self.owner, title='Text rules', published=True, max_attempts=5)
        self.question = Question.objects.create(exam=self.exam, **text_question())

    def test_account_autosave_resume_and_grading_use_private_frozen_rules(self):
        self.client.force_authenticate(self.learner)
        started = self.client.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(started.status_code, 200, started.content)
        attempt = Attempt.objects.get(pk=started.data['id'])
        frozen = deepcopy(attempt.snapshot)
        for key in ('solution', 'answer_tolerances', 'answer_matching'):
            self.assertNotIn(key, started.data['questions'][0])
        self.question.answer_matching = ['lower', 'exact']
        self.question.save()
        url = f'/api/attempts/{attempt.pk}/'
        answer = {str(self.question.pk): 'Release  Ready\r\nChecked\r\n'}
        saved = self.client.patch(url, {'answers': answer, 'answer_revision': 0}, format='json')
        self.assertEqual(saved.status_code, 200)
        resumed = self.client.post(f'/api/exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(resumed.data['id'], str(attempt.pk))
        self.assertEqual(resumed.data['answers'], answer)
        result = self.client.post(url, {'answers': {str(self.question.pk): 'APPROVED'}, 'answer_revision': 1}, format='json')
        self.assertEqual(result.data['score'], 100)
        self.assertEqual(result.data['questions'], [])
        self.assertEqual(result.data['answers'], {})
        attempt.refresh_from_db()
        self.assertEqual(attempt.snapshot, frozen)
        self.client.force_authenticate(self.owner)
        review = self.client.get(f'/api/results/{attempt.pk}/review/')
        self.assertEqual(review.data['questions'][0]['answer_matching'], ['exact', 'lower'])
        self.assertEqual(question_analysis(Attempt.objects.filter(pk=attempt.pk))[0]['full_credit_rate'], 100)

class DeadlineCheckingClient(APIClient):
    def request(self, **kwargs):
        response = super().request(**kwargs)
        # The sentinel as a date (9998-12-31 in a zone west of UTC); other runs of 9s are ids or fractions.
        if re.search(rb"999[89]-\d\d-\d\d", response.content):
            raise AssertionError("The storage sentinel reached a response body.")
        return response

@_standard_fixtures
@override_settings(DEBUG=True)
class StandardUntimedExamTests(TestCase):

    def setUp(self):
        self.owner = User.objects.create_user('untimed-owner', role='instructor')
        self.learner = User.objects.create_user('untimed-learner', 'untimed@example.com')
        self.identity = identity_for_user(self.learner)
        self.exam = make_exam(self.owner)
        self.exam.duration_minutes = 0
        self.exam.save()
        self.manager = DeadlineCheckingClient()
        self.manager.force_authenticate(self.owner)
        self.participant = DeadlineCheckingClient()
        self.participant.force_authenticate(self.learner)
        self.exam_url = f'/api/exams/{self.exam.pk}/'

    def start(self, client=None):
        response = (client or self.participant).post(self.exam_url + 'start/', {})
        self.assertEqual(response.status_code, 200, response.content)
        return (Attempt.objects.get(pk=response.data['id']), response)

    def detail_url(self, attempt):
        return f'/api/attempts/{attempt.pk}/'

    def set_closing_time(self, value):
        response = self.manager.patch(self.exam_url, {'ends_at': value.isoformat() if value else None}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        return response

    def assert_deadline_payloads(self, attempt, deadline):
        detail = self.detail_url(attempt)
        self.assertEqual(self.participant.get(detail).data['deadline'], deadline)
        self.assertEqual(self.participant.post(detail + 'heartbeat/', {}).data['deadline'], deadline)
        rows = self.manager.get(self.exam_url + 'monitor/').data['results']
        row = next(row for row in rows if row['id'] == str(attempt.pk))
        self.assertEqual(row['deadline'], deadline)

    def assert_no_attempt_updates(self, queries):
        writes = [query['sql'] for query in queries if query['sql'].upper().startswith('UPDATE "TRAINING_ATTEMPT" ')]
        self.assertEqual(writes, [])

    def submit(self, attempt, *, correct=False, client=None):
        attempt.refresh_from_db()
        response = (client or self.participant).post(self.detail_url(attempt), {'answers': {str(attempt.snapshot[0]['id']): int(correct)}, 'answer_revision': attempt.answer_revision}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        self.assertEqual(attempt.score, 100 if correct else 0)
        self.assertIs(attempt.passed, correct)
        return response

    def test_closing_time_set_later_updates_payloads_and_expires_saved_answers(self):
        attempt, _ = self.start()
        answers = {str(attempt.snapshot[0]['id']): 1}
        saved = self.participant.patch(self.detail_url(attempt), {'answers': answers}, format='json')
        self.assertEqual(saved.status_code, 200, saved.content)
        closing = timezone.now() + timedelta(minutes=12)
        self.set_closing_time(closing)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)
        self.assert_deadline_payloads(attempt, closing)
        listing = self.participant.get('/api/exams/').data
        row = next(row for row in listing if row['id'] == self.exam.pk)
        self.assertEqual(row['active_attempt_id'], str(attempt.pk))
        self.assertEqual(timezone.datetime.fromisoformat(row['ends_at']), closing)
        before = Attempt.objects.values().get(pk=attempt.pk)
        with CaptureQueriesContext(connection) as queries:
            self.set_closing_time(closing)
        self.assert_no_attempt_updates(queries)
        self.assertEqual(Attempt.objects.values().get(pk=attempt.pk), before)
        with patch('django.utils.timezone.now', return_value=closing):
            output = io.StringIO()
            call_command('expire_attempts', stdout=output)
        self.assertIn('Finalized 1 expired attempts.', output.getvalue())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        self.assertEqual(attempt.answers, answers)
        self.assertEqual(attempt.score, 100)
        self.assertTrue(attempt.passed)
        self.assertEqual(attempt.submitted_at, closing)
        listing = self.participant.get('/api/exams/').data
        row = next(row for row in listing if row['id'] == self.exam.pk)
        self.assertIsNone(row['active_attempt_id'])

    def test_past_closing_time_expires_open_attempt_and_refuses_new_start(self):
        attempt, _ = self.start()
        closing = timezone.now() - timedelta(minutes=1)
        self.set_closing_time(closing)
        attempt.refresh_from_db()
        self.assertEqual(attempt.deadline, closing)
        self.assertEqual(attempt.status, 'in_progress')
        call_command('expire_attempts', stdout=io.StringIO())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        response = self.participant.post(self.exam_url + 'start/', {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['detail'], 'This exam is not open yet or has already closed.')

    def test_thirty_days_later_expiry_and_read_paths_keep_it_open_then_submit_grades(self):
        attempt, _ = self.start()
        later = attempt.started_at + timedelta(days=30)
        with patch('django.utils.timezone.now', return_value=later):
            call_command('expire_attempts', stdout=io.StringIO())
            attempt.refresh_from_db()
            finalize_if_expired(attempt)
            detail = self.detail_url(attempt)
            self.assertEqual(self.participant.get(detail).data['status'], 'in_progress')
            self.assertEqual(self.participant.post(detail + 'heartbeat/', {}).data['status'], 'in_progress')
            monitor = self.manager.get(self.exam_url + 'monitor/').data
            self.assertEqual(monitor['summary']['in_progress'], 1)
            self.assertIsNone(monitor['results'][0]['deadline'])
            self.assertEqual(self.manager.get('/api/results/', {'page': 1}).data['summary']['in_progress'], 1)
            self.assertEqual(self.manager.get('/api/results/export/').status_code, 200)
            self.assertEqual(self.manager.get(detail + 'inspection/').data['status'], 'in_progress')
            self.assertEqual(self.participant.get(self.exam_url).data['active_attempt_id'], str(attempt.pk))
            self.assertEqual(self.participant.get('/api/exams/').status_code, 200)
            attempt.refresh_from_db()
            self.assertEqual(attempt.status, 'in_progress')
            self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
            self.assertEqual(self.start()[0].pk, attempt.pk)
            saved = self.participant.patch(detail, {'answers': {str(attempt.snapshot[0]['id']): 1}}, format='json')
            self.assertEqual(saved.status_code, 200)
            self.assertEqual(saved.data['status'], 'in_progress')
            attempt.refresh_from_db()
            self.assertEqual(attempt.answers, {str(attempt.snapshot[0]['id']): 1})
            self.assertEqual(AuditEvent.objects.filter(action='attempt.submitted').count(), 0)
            self.submit(attempt, correct=True)

    def test_resume_retake_has_passed_and_max_attempts_are_unchanged(self):
        first, _ = self.start()
        self.assertEqual(self.start()[0].pk, first.pk)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.submit(first, correct=True)
        review = self.manager.get(f'/api/results/{first.pk}/review/')
        self.assertEqual(review.status_code, 200)
        self.assertIsNone(review.data['deadline'])
        before = self.participant.get(self.exam_url).data
        self.assertTrue(before['has_passed'])
        self.assertEqual(before['attempts_remaining'], 1)
        second, _ = self.start()
        self.assertNotEqual(second.pk, first.pk)
        self.assertEqual(second.number, 2)
        during = self.participant.get(self.exam_url).data
        self.assertTrue(during['has_passed'])
        self.assertEqual(during['active_attempt_id'], str(second.pk))
        self.submit(second)
        response = self.participant.post(self.exam_url + 'start/', {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['detail'], 'No attempts remain for this exam.')
        after = self.participant.get(self.exam_url).data
        self.assertTrue(after['has_passed'])
        self.assertEqual(after['attempts_remaining'], 0)
        self.assertEqual(Attempt.objects.count(), 2)

    def test_invitation_limit_and_guest_resume_are_unchanged(self):
        invitation = Invitation.objects.create(exam=self.exam, identity=self.identity, created_by=self.owner, token_hash=hash_token('untimed-test-invitation'), max_attempts=1, expires_at=timezone.now() + timedelta(days=2))
        guest = DeadlineCheckingClient()
        self.assertEqual(guest.post('/api/guest/exchange/', {'token': 'untimed-test-invitation'}).status_code, 200)
        response = guest.post('/api/guest/exam/', {})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['deadline'])
        attempt = Attempt.objects.get(pk=response.data['id'])
        self.assertEqual(attempt.deadline, NO_TIME_LIMIT)
        self.assertEqual(guest.post('/api/guest/exam/', {}).data['id'], str(attempt.pk))
        self.assertEqual(self.start()[0].pk, attempt.pk)
        self.assertEqual(guest.get('/api/guest/exam/').data['active_attempt_id'], str(attempt.pk))
        invitation.refresh_from_db()
        self.assertEqual(invitation.used, 1)
        self.submit(attempt, client=guest)
        response = guest.post('/api/guest/exam/', {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['detail'], 'This invitation has no remaining attempts.')
        self.assertEqual(AttemptBudget.objects.get().used, 1)

    def test_thirty_minute_exam_still_expires_and_timed_extension_still_works(self):
        self.exam.duration_minutes = 30
        self.exam.save()
        now = timezone.now()
        with patch('django.utils.timezone.now', return_value=now):
            attempt, response = self.start()
        self.assertEqual(attempt.deadline, now + timedelta(minutes=30))
        self.assertEqual(response.data['deadline'], attempt.deadline)
        with patch('django.utils.timezone.now', return_value=attempt.deadline):
            call_command('expire_attempts', stdout=io.StringIO())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        second, _ = self.start()
        original = second.deadline
        response = self.manager.post(self.detail_url(second) + 'extensions/', {'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Interruption'}, format='json')
        self.assertEqual(response.status_code, 201)
        second.refresh_from_db()
        self.assertEqual(second.deadline, original + timedelta(minutes=10))

def make_exam(owner, limit=2, essay=False):
    exam = Exam.objects.create(
        title="Independent assessment", owner=owner, published=True, max_attempts=limit
    )
    Question.objects.create(
        exam=exam,
        description="Select the safe option",
        options=["unsafe", "safe"],
        solution=[1],
        points=60,
    )
    if essay:
        Question.objects.create(
            exam=exam, type="essay", description="Explain", points=40
        )
    return exam

def package_zip(extra=None, multi=False):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(
            "imsmanifest.xml",
            '<manifest xmlns:adlcp="http://www.adlnet.org/xsd/adlcp_rootv1p2"><metadata><schemaversion>1.2</schemaversion></metadata><organizations><organization><title>Test</title></organization></organizations><resources><resource identifier="R" adlcp:scormtype="sco" href="index.html"/>'
            + (
                '<resource identifier="R2" adlcp:scormtype="sco" href="index.html"/>'
                if multi
                else ""
            )
            + "</resources></manifest>",
        )
        z.writestr("index.html", "<html><body>Course</body></html>")
        if extra:
            for name, content in extra.items():
                z.writestr(name, content)
    data.seek(0)
    return data

@_standard_fixtures
@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class StandardEnterpriseTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_user('admin', 'admin@example.com', 'strong-test-password', role='admin')
        self.user = User.objects.create_user('learner', 'learner@example.com', 'strong-test-password', employee_id='E001')
        self.other = User.objects.create_user('other', 'other@example.com', 'strong-test-password')
        self.identity = identity_for_user(self.user)
        self.exam = make_exam(self.admin)
        self.client = APIClient()

    def login(self, user=None):
        self.client.force_authenticate(user or self.user)

    def invite(self, token='secret-link', limit=2):
        return Invitation.objects.create(exam=self.exam, identity=self.identity, token_hash=hash_token(token), max_attempts=limit, expires_at=timezone.now() + timedelta(days=1), created_by=self.admin)

    def test_independent_exam_and_resume_do_not_double_charge(self):
        first = start_attempt(self.exam.pk, self.identity)
        second = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(first.id, second.id)
        self.assertIsNone(self.exam.course_id)
        self.assertEqual(AttemptBudget.objects.get(exam=self.exam, identity=self.identity).used, 1)

@_standard_fixtures
class StandardConcurrentBudgetTests(TransactionTestCase):

    def test_parallel_starts_consume_only_one_slot(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Row-lock concurrency verification requires PostgreSQL (CI and Compose).')
        user = User.objects.create_user('race', email='race@example.com')
        identity = identity_for_user(user)
        exam = make_exam(user, limit=1)

        def run(_):
            try:
                return start_attempt(exam.id, Identity.objects.get(pk=identity.id)).id
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=5) as pool:
            ids = list(pool.map(run, range(5)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(AttemptBudget.objects.get().used, 1)

@_standard_fixtures
@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class StandardExamAccessTests(TestCase):

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.admin = User.objects.create_user('organizer', role='admin')
        self.employee = User.objects.create_user('staff', 'staff@example.com', employment='employee', department='Engineering')
        self.contractor = User.objects.create_user('partner', 'partner@example.com', employment='contractor', department='Operations')
        self.exam = make_exam(self.admin)
        self.identity = identity_for_user(self.employee)
        self.client = APIClient()

    def invitation(self, token='verified-link'):
        return Invitation.objects.create(exam=self.exam, identity=self.identity, token_hash=hash_token(token), max_attempts=1, expires_at=timezone.now() + timedelta(days=1), created_by=self.admin, require_email_verification=True, verification_email=self.employee.email)

    def exchange(self, client=None, token='verified-link'):
        return (client or self.client).post('/api/guest/exchange/', {'token': token}, format='json')

    def send_code(self, client=None):
        import re
        response = (client or self.client).post('/api/guest/email/request/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        return re.search('\\b\\d{6}\\b', mail.outbox[-1].body).group()

    def verify(self, code, client=None):
        return (client or self.client).post('/api/guest/email/verify/', {'code': code}, format='json')

    def test_existing_attempt_survives_audience_change_but_new_start_is_rejected(self):
        attempt = start_attempt(self.exam.id, self.identity)
        self.exam.audience = 'invitation'
        self.exam.save()
        self.assertEqual(start_attempt(self.exam.id, self.identity).id, attempt.id)
        self.client.force_authenticate(self.employee)
        self.assertEqual(self.client.get(f'/api/attempts/{attempt.id}/').status_code, 200)
        finalize(attempt)
        with self.assertRaises(PermissionDenied):
            start_attempt(self.exam.id, self.identity)
        self.assertEqual(AttemptBudget.objects.get().used, 1)

    def test_verified_link_grants_audience_access_and_consumes_budget_only_on_start(self):
        from .models import GuestEmailChallenge
        self.exam.audience = 'invitation'
        self.exam.save()
        self.invitation()
        response = self.exchange()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['verification_required'])
        self.assertEqual(response.json()['email_hint'], 's***@example.com')
        self.assertNotIn(self.employee.email, str(response.json()))
        self.assertEqual(self.client.post('/api/guest/exam/', {}).status_code, 404)
        self.assertTrue(self.client.get('/api/guest/exam/').json()['verification_required'])
        code = self.send_code()
        self.assertNotIn(code, GuestEmailChallenge.objects.get().digest)
        self.assertEqual(mail.outbox[-1].to, [self.employee.email])
        self.assertEqual(self.verify(code).status_code, 200)
        self.assertFalse(GuestEmailChallenge.objects.exists())
        self.assertFalse(Attempt.objects.exists())
        self.assertFalse(AttemptBudget.objects.exists())
        response = self.client.post('/api/guest/exam/', {})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.assertEqual(Invitation.objects.get().used, 1)
        self.assertEqual(self.client.post('/api/guest/exam/', {}).json()['id'], response.json()['id'])
        self.assertEqual(self.verify(code).status_code, 404)

@override_settings(DEBUG=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class ExamStyleContractTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('style-owner', role='admin')
        self.learner = User.objects.create_user('style-learner', 'style@example.com')
        self.identity = identity_for_user(self.learner)
        self.exam = make_exam(self.owner, limit=3)
        self.manager = APIClient()
        self.manager.force_authenticate(self.owner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.start_url = f'/api/exams/{self.exam.pk}/start/'
        self.exam_url = f'/api/exams/{self.exam.pk}/'
        self.invitation = Invitation.objects.create(
            exam=self.exam, identity=self.identity, created_by=self.owner,
            token_hash=hash_token('style-test-only'), max_attempts=3,
            expires_at=timezone.now() + timedelta(days=1),
        )

    def style(self, value):
        self.exam.style = value
        self.exam.save(update_fields=['style'])

    def attempt(self, *, guest=False):
        row = start_attempt(self.exam.pk, self.identity, self.invitation if guest else None)
        self.url = f'/api/attempts/{row.pk}/'
        return row

    def guest(self, invitation=None):
        client = APIClient()
        session = client.session
        session['guest_invitation'] = str((invitation or self.invitation).pk)
        session.save()
        return client

    def counters(self):
        self.invitation.refresh_from_db()
        return (AttemptBudget.objects.get(exam=self.exam, identity=self.identity).used,
                self.invitation.used)

    def test_model_database_and_api_defaults_and_bad_styles(self):
        self.assertEqual(self.exam.style, 'internal')
        row = self.attempt()
        self.assertEqual(row.style, 'internal')
        for model in (Exam, Attempt):
            field = model._meta.get_field('style')
            self.assertEqual((field.max_length, field.default, field.db_default), (16, 'internal', 'internal'))
            self.assertEqual(list(field.choices), [('internal', 'Internal training exam'), ('standard', 'Standard exam')])
        created = self.manager.post('/api/exams/', {'title': 'Default style'}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['style'], 'internal')
        for bad in ('wrong', '', None, 5):
            with self.subTest(style=bad):
                for response in (
                    self.manager.post('/api/exams/', {'title': 'Bad style', 'style': bad}, format='json'),
                    self.manager.patch(self.exam_url, {'style': bad}, format='json'),
                ):
                    self.assertEqual(response.status_code, 400, response.data)
                    self.assertIn('style', response.data)
        row.refresh_from_db()
        self.assertEqual(row.style, 'internal')

    def test_style_update_is_audited_without_changing_current_sitting(self):
        row = self.attempt()
        response = self.manager.patch(self.exam_url, {'style': 'standard'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        event = AuditEvent.objects.get(action='exam.updated', target=str(self.exam.pk))
        self.assertEqual(event.detail, {'style': 'standard', 'old_style': 'internal'})
        row.refresh_from_db()
        self.assertEqual(row.style, 'internal')
        self.assertEqual(self.client.get(self.url).data,
                         {'id': str(row.pk), 'exam_id': self.exam.pk, 'title': self.exam.title,
                          'status': 'in_progress', 'left': True})

    def test_api_copy_and_export_import_preserve_style_with_legacy_default(self):
        import json
        import tempfile

        from .management.commands.import_exam_bundle import EXAM_FIELDS
        self.style('standard')
        exported = self.manager.get(self.exam_url).data
        settings = {name: exported[name] for name in EXAM_FIELDS}
        settings['title'] = 'Copied standard exam'
        copied = self.manager.post('/api/exams/', {**settings, 'questions': exported['questions']}, format='json')
        self.assertEqual(copied.status_code, 201, copied.data)
        self.assertEqual(copied.data['style'], 'standard')
        for value in ('standard', 'internal', None):
            with self.subTest(style=value):
                settings['title'] = f'Imported style {value}'
                if value is None:
                    settings.pop('style', None)
                else:
                    settings['style'] = value
                bundle = {'format': 'exam-bundle/1', 'exam': settings, 'questions': exported['questions']}
                with tempfile.NamedTemporaryFile(mode='w+', suffix='.json') as source:
                    json.dump(bundle, source)
                    source.flush()
                    call_command('import_exam_bundle', source.name, owner=self.owner.username, stdout=io.StringIO())
                imported = Exam.objects.get(title=settings['title'])
                self.assertEqual(imported.style, value or 'internal')
                self.assertFalse(imported.published)

    def test_personal_invitation_last_use_charges_resumes_and_refuses_after_submission(self):
        self.style('standard')
        self.invitation.max_attempts = 1
        self.invitation.save()
        guest = self.guest()
        first = guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual((first.data['style'], first.data['run']), ('standard', ''))
        self.assertEqual(self.counters(), (1, 1))
        row = Attempt.objects.get(pk=first.data['id'])
        before = Attempt.objects.values().get(pk=row.pk)
        second = guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(second.data['id'], first.data['id'])
        self.assertEqual(Attempt.objects.values().get(pk=row.pk), before)
        self.assertEqual(self.counters(), (1, 1))
        self.assertEqual(guest.post(f'/api/attempts/{row.pk}/', {}, format='json').status_code, 200)
        self.assertEqual(self.counters(), (1, 1))
        refused = guest.post('/api/guest/exam/', {}, format='json')
        self.assertEqual(refused.status_code, 403, refused.data)
        self.assertIn('invitation', str(refused.data).lower())
        self.assertEqual(self.counters(), (1, 1))

    def test_internal_to_standard_resets_and_charges_same_row_ignoring_its_wait(self):
        self.exam.retry_interval_minutes = 60
        self.exam.duration_minutes = 10
        self.exam.save()
        row = self.attempt(guest=True)
        Attempt.objects.filter(pk=row.pk).update(
            answers={str(row.snapshot[0]['id']): 1}, unlocked_question_count=2,
            extra_time_minutes=7, last_saved_at=timezone.now(),
        )
        row.refresh_from_db()
        old_revision, old_run, old_number = row.answer_revision, row.run, row.number
        self.style('standard')
        self.exam.pass_score = 90
        self.exam.allow_skip = False
        self.exam.save()
        self.exam.questions.update(description='A different paper')
        response = self.guest().post('/api/guest/exam/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        row.refresh_from_db()
        self.assertEqual((str(row.pk), row.number), (response.data['id'], old_number))
        self.assertEqual((row.style, row.run, row.answers, row.unlocked_question_count), ('standard', '', {}, 1))
        self.assertNotEqual(old_run, row.run)
        self.assertEqual(row.answer_revision, old_revision + 1)
        self.assertEqual((row.pass_score, row.allow_skip), (90, False))
        self.assertIsNone(row.last_saved_at)
        self.assertEqual(row.started_at, row.last_seen_at)
        self.assertEqual(row.deadline, row.started_at + timedelta(minutes=17))
        self.assertEqual(row.snapshot[0]['description'], 'A different paper')
        self.assertEqual(self.counters(), (1, 1))
        event = AuditEvent.objects.get(action='attempt.restarted', target=str(row.pk))
        self.assertEqual(event.detail['style'], 'standard')
        self.assertEqual(event.detail['discarded_answers'], 1)
        self.assertEqual(self.guest().post('/api/guest/exam/', {}).data['id'], str(row.pk))
        self.assertEqual(self.counters(), (1, 1))

    def test_refused_conversion_is_unchanged_when_lowered_budget_is_exhausted(self):
        row = self.attempt(guest=True)
        AttemptBudget.objects.filter(exam=self.exam, identity=self.identity).update(used=1)
        self.exam.max_attempts = 1
        self.exam.style = 'standard'
        self.exam.save()
        before = Attempt.objects.values().get(pk=row.pk)
        audit_count = AuditEvent.objects.count()
        response = self.guest().post('/api/guest/exam/', {}, format='json')
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(Attempt.objects.values().get(pk=row.pk), before)
        self.assertEqual(self.counters(), (1, 0))
        self.assertEqual(AuditEvent.objects.count(), audit_count)

    def test_conversion_rechecks_access_opening_invitation_round_and_prior_wait(self):
        row = self.attempt(guest=True)
        self.style('standard')
        budget = AttemptBudget.objects.get(exam=self.exam, identity=self.identity)
        earlier = Attempt.objects.create(
            exam=self.exam, identity=self.identity, number=2, style='internal',
            status='graded', pass_score=70, deadline=timezone.now(), passed=False,
            graded_at=timezone.now(),
        )
        for reason in ('opening', 'closing', 'published', 'invitation', 'audience', 'round', 'waiting'):
            with self.subTest(reason=reason):
                self.exam.starts_at = self.exam.ends_at = None
                self.exam.published = True
                self.exam.audience = 'all'
                self.exam.max_attempts = 3
                self.exam.attempt_reset_minutes = self.exam.retry_interval_minutes = 0
                self.invitation.revoked = False
                budget.used = 0
                guest = True
                now = timezone.now()
                if reason == 'opening': self.exam.starts_at = now + timedelta(hours=1)
                if reason == 'closing': self.exam.ends_at = now - timedelta(seconds=1)
                if reason == 'published': self.exam.published = False
                if reason == 'invitation': self.invitation.revoked = True
                if reason == 'audience':
                    self.exam.audience = 'people'
                    guest = False
                if reason == 'round':
                    self.exam.max_attempts = 1
                    self.exam.attempt_reset_minutes = 60
                    budget.used = 1
                if reason == 'waiting': self.exam.retry_interval_minutes = 60
                budget.save()
                self.invitation.save()
                self.exam.save()
                before = Attempt.objects.values().get(pk=row.pk)
                response = (self.guest().post('/api/guest/exam/', {}) if guest else self.client.post(self.start_url, {}))
                self.assertEqual(response.status_code, 404 if reason == 'audience' else 403, response.data)
                self.assertEqual(Attempt.objects.values().get(pk=row.pk), before)
                if reason in ('round', 'waiting'):
                    self.assertEqual(response.data['code'], 'round_wait' if reason == 'round' else 'retry_wait')
        earlier.delete()

    def test_standard_survives_style_change_and_next_sitting_is_internal(self):
        self.style('standard')
        row = self.attempt(guest=True)
        row.answers = {str(row.snapshot[0]['id']): 1}
        row.save()
        before = Attempt.objects.values().get(pk=row.pk)
        self.style('internal')
        response = self.guest().post('/api/guest/exam/', {})
        self.assertEqual((response.data['id'], response.data['style'], response.data['run']), (str(row.pk), 'standard', ''))
        self.assertEqual(Attempt.objects.values().get(pk=row.pk), before)
        self.assertEqual(self.client.get(self.url).data['answers'], row.answers)
        self.assertEqual(self.counters(), (1, 1))
        # A notice after the deadline must submit the saved standard paper even
        # when the organizer has switched the exam back to internal.
        Attempt.objects.filter(pk=row.pk).update(deadline=timezone.now() - timedelta(hours=1))
        response = self.client.post(self.start_url, {})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotEqual(response.data['id'], str(row.pk))
        self.assertEqual((response.data['style'], len(response.data['run'])), ('internal', 32))
        row.refresh_from_db()
        self.assertEqual((row.status, row.score), ('graded', 100))
        self.assertEqual(self.counters(), (1, 1))
        self.assertEqual(self.client.post(f"/api/attempts/{response.data['id']}/", {},
                         HTTP_X_ATTEMPT_RUN=response.data['run']).status_code, 200)
        self.assertEqual(self.counters(), (2, 1))

    def test_expired_standard_start_finalizes_then_starts_standard_and_charges_once_each(self):
        self.style('standard')
        row = self.attempt(guest=True)
        Attempt.objects.filter(pk=row.pk).update(deadline=timezone.now() - timedelta(hours=1))
        response = self.guest().post('/api/guest/exam/', {})
        self.assertEqual(response.status_code, 200, response.data)
        row.refresh_from_db()
        self.assertEqual(row.status, 'graded')
        self.assertNotEqual(response.data['id'], str(row.pk))
        self.assertEqual(self.counters(), (2, 2))

    def test_standard_get_patch_submit_and_heartbeat_ignore_runs_and_do_not_recharge(self):
        self.style('standard')
        row = self.attempt(guest=True)
        key = str(row.snapshot[0]['id'])
        for header in ({}, {'HTTP_X_ATTEMPT_RUN': 'wrong'}):
            data = self.client.get(self.url, **header).data
            self.assertEqual(data['style'], 'standard')
            self.assertIn('questions', data)
            self.assertNotIn('left', data)
            self.assertNotIn('run', data)
        saved = self.client.patch(self.url, {'answers': {key: 1}}, format='json', HTTP_X_ATTEMPT_RUN='ignored')
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(saved.data['answers'], {key: 1})
        heartbeat = self.client.post(self.url + 'heartbeat/', {}, HTTP_X_ATTEMPT_RUN='ignored')
        self.assertEqual(heartbeat.data['style'], 'standard')
        finished = self.client.post(self.url, {}, format='json')
        self.assertEqual((finished.status_code, finished.data['style'], finished.data['score']), (200, 'standard', 100))
        finalize(row)  # Stale finalizers also leave the counters alone.
        self.assertEqual(self.counters(), (1, 1))

    def test_every_standard_player_endpoint_submits_saved_answers_after_any_lateness(self):
        self.style('standard')
        self.exam.max_attempts = 10
        self.exam.save()
        for method, suffix in (('get', ''), ('patch', ''), ('post', ''), ('post', 'heartbeat/')):
            with self.subTest(method=method, suffix=suffix):
                row = self.attempt()
                key = str(row.snapshot[0]['id'])
                Attempt.objects.filter(pk=row.pk).update(answers={key: 1}, deadline=timezone.now() - timedelta(days=2))
                response = getattr(self.client, method)(self.url + suffix, {'answers': {key: 0}}, format='json')
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['style'], 'standard')
                row.refresh_from_db()
                self.assertEqual((row.status, row.answers, row.score), ('graded', {key: 1}, 100))
        self.assertEqual(self.counters(), (4, 0))

    def test_internal_minimal_left_stays_exact_and_start_payload_has_style_and_run(self):
        response = self.client.post(self.start_url, {})
        self.assertEqual((response.data['style'], len(response.data['run'])), ('internal', 32))
        row = Attempt.objects.get(pk=response.data['id'])
        url = f'/api/attempts/{row.pk}/'
        self.assertEqual(self.client.get(url).data,
                         {'id': str(row.pk), 'exam_id': self.exam.pk, 'title': self.exam.title,
                          'status': 'in_progress', 'left': True})
        self.assertEqual(self.client.get(url, HTTP_X_ATTEMPT_RUN=row.run).data['style'], 'internal')
        self.assertEqual(self.client.post(url + 'heartbeat/', {}, HTTP_X_ATTEMPT_RUN=row.run).data['style'], 'internal')
        self.assertEqual(self.guest().post('/api/guest/exam/', {}).data['style'], 'internal')
        self.assertEqual(self.counters(), (0, 0))

    def test_standard_expiry_consumers_leave_internal_runs_untouched(self):
        for consumer in ('monitor', 'report', 'inspection', 'worker', 'scheduler'):
            with self.subTest(consumer=consumer):
                exam = make_exam(self.owner, limit=10)
                exam.duration_minutes = 0
                exam.style = 'standard'
                exam.save()
                standard = start_attempt(exam.pk, self.identity)
                exam.style = 'internal'
                exam.save()
                internal = start_attempt(exam.pk, identity_for_user(User.objects.create_user('other-'+consumer)))
                closing = timezone.now() + timedelta(minutes=1)
                exam.ends_at = closing
                exam.save()
                for row in (standard, internal):
                    row.refresh_from_db()
                    self.assertEqual(row.deadline, closing)
                with patch('django.utils.timezone.now', return_value=closing + timedelta(hours=2)):
                    if consumer == 'monitor': self.manager.get(f'/api/exams/{exam.pk}/monitor/')
                    if consumer == 'report': self.manager.get(f'/api/results/?exam={exam.pk}&status=graded')
                    if consumer == 'inspection': self.manager.get(f'/api/attempts/{standard.pk}/inspection/')
                    if consumer == 'worker': call_command('expire_attempts', stdout=io.StringIO())
                    if consumer == 'scheduler':
                        from .management.commands.run_scheduler import scheduler_tick
                        with patch('training.management.commands.run_scheduler.scheduled_sync'), patch('training.management.commands.run_scheduler.deliver_queued'), patch('training.management.commands.run_scheduler.produce_reminders'), patch('training.management.commands.run_scheduler.complete_ended_sessions'):
                            scheduler_tick()
                standard.refresh_from_db()
                internal.refresh_from_db()
                self.assertEqual(standard.status, 'graded')
                self.assertEqual(internal.status, 'in_progress')
                self.assertEqual(AttemptBudget.objects.get(exam=exam, identity=self.identity).used, 1)

    def test_exam_assessment_guest_and_attempt_summaries_always_include_style(self):
        from .models import GeneralInvitation
        self.style('standard')
        row = self.attempt(guest=True)
        self.assertEqual(self.client.get(self.exam_url).data['style'], 'standard')
        listing = self.client.get('/api/exams/').data
        self.assertEqual(next(e for e in listing if e['id'] == self.exam.pk)['style'], 'standard')
        course = Course.objects.create(title='Style assessment course', owner=self.owner, published=True)
        self.exam.courses.add(course)
        course_data = self.client.get(f'/api/courses/{course.pk}/').data
        self.assertEqual(course_data['assessments'][0]['style'], 'standard')
        available = self.manager.get(f'/api/courses/{course.pk}/assessments/').data
        self.assertEqual(available['linked'][0]['style'], 'standard')
        guest = self.guest()
        self.assertEqual(guest.get('/api/guest/exam/').data['style'], 'standard')
        self.invitation.require_email_verification = True
        self.invitation.verification_email = self.learner.email
        self.invitation.save()
        pending = APIClient()
        session = pending.session
        session['guest_pending_invitation'] = str(self.invitation.pk)
        session.save()
        self.assertEqual(pending.get('/api/guest/exam/').data['style'], 'standard')
        session = guest.session
        session['guest_verified_invitation'] = str(self.invitation.pk)
        session.save()
        self.assertEqual(guest.get('/api/guest/exam/').data['style'], 'standard')
        general = GeneralInvitation.objects.create(exam=self.exam, created_by=self.owner,
                  expires_at=timezone.now() + timedelta(days=1), max_attempts=1)
        pending = APIClient()
        session = pending.session
        session['guest_pending_general'] = str(general.pk)
        session.save()
        self.assertEqual(pending.get('/api/guest/exam/').data['style'], 'standard')
        self.assertEqual(self.manager.get(f'/api/exams/{self.exam.pk}/monitor/').data['results'][0]['style'], 'standard')
        self.assertEqual(self.manager.get(self.url+'inspection/').data['style'], 'standard')
        finalize(row)
        self.assertEqual(self.client.get(self.exam_url).data['last_result']['style'], 'standard')
        self.assertEqual(guest.get('/api/guest/exam/').data['last_result']['style'], 'standard')
        self.assertEqual(self.manager.get('/api/results/').data[0]['style'], 'standard')

    def test_running_standard_counts_for_rounds_invitation_sql_wait_and_reminders(self):
        from .reminders import quiz_eligible
        self.style('standard')
        self.exam.max_attempts = 1
        self.exam.retry_interval_minutes = 60
        self.exam.attempt_reset_minutes = 60
        self.exam.save()
        row = self.attempt(guest=True)
        data = self.client.get(self.exam_url).data
        self.assertEqual((data['attempts_used'], data['attempts_remaining'], data['round_attempts_used']), (1, 0, 1))
        self.assertTrue(data['round_awaiting_grading'])
        self.assertEqual(data['active_attempt_id'], str(row.pk))
        self.assertEqual(data['next_attempt_at'], (row.started_at + timedelta(minutes=60)).isoformat())
        guest_data = self.guest().get('/api/guest/exam/').data
        self.assertEqual((guest_data['remaining'], guest_data['active_attempt_id']), (0, str(row.pk)))
        invitation = self.manager.get('/api/invitations/?page=1&status=resume_only').data['results'][0]
        self.assertEqual((invitation['used'], invitation['can_resume'], invitation['remaining_new_attempts']), (1, True, 0))
        duty = SimpleNamespace(user=self.learner, attendance='present')
        self.assertFalse(quiz_eligible(duty, self.exam, 'quiz_ready', timezone.now()))
        self.style('internal')
        self.assertFalse(quiz_eligible(duty, self.exam, 'quiz_ready', timezone.now()))

    def test_reopened_standard_retains_style_answers_and_never_charges_again(self):
        self.style('standard')
        row = self.attempt(guest=True)
        row.answers = {str(row.snapshot[0]['id']): 1}
        finalize(row)
        self.style('internal')
        response = self.manager.post(self.url+'reopenings/', {
            'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Restore sitting',
            'answer_revision': row.answer_revision, 'submitted_at': row.submitted_at.isoformat(),
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        row.refresh_from_db()
        self.assertEqual(row.style, 'standard')
        resumed = self.guest().post('/api/guest/exam/', {})
        self.assertEqual((resumed.data['style'], resumed.data['run'], resumed.data['answers']), ('standard', '', row.answers))
        result = self.guest().post(self.url, {'answer_revision': row.answer_revision}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(self.counters(), (1, 1))

    def test_reverse_0033_refunds_only_unsubmitted_standard_with_both_floors_and_rotates_run(self):
        import importlib

        from django.apps import apps
        reverse = importlib.import_module('training.migrations.0033_exam_style').refund_standard_starts
        cases = [
            ('standard', 'in_progress', 0, 4, 2, 2),
            ('standard', 'in_progress', 0, 2, 2, 0),
            ('internal', 'in_progress', 0, 4, 2, 2),
            ('standard', 'graded', 0, 4, 2, 2),
            ('standard', 'in_progress', 1, 4, 2, 2),
        ]
        rows = []
        for index, (style, status, reopened, used, floor, invite_used) in enumerate(cases):
            identity = identity_for_user(User.objects.create_user('reverse-style-'+str(index)))
            invitation = Invitation.objects.create(exam=self.exam, identity=identity, created_by=self.owner,
                token_hash=hash_token('reverse-style-'+str(index)), max_attempts=10, used=invite_used,
                expires_at=timezone.now()+timedelta(days=1))
            budget = AttemptBudget.objects.create(exam=self.exam, identity=identity, used=used, round_start_used=floor)
            row = Attempt.objects.create(exam=self.exam, identity=identity, invitation=invitation,
                number=1, pass_score=70, deadline=timezone.now(), style=style,
                status=status, reopen_count=reopened, run='a'*32)
            rows.append((row, budget, invitation))
        reverse(apps, SimpleNamespace(connection=connection))
        for index, (row, budget, invitation) in enumerate(rows):
            row.refresh_from_db(); budget.refresh_from_db(); invitation.refresh_from_db()
            if index < 2:
                self.assertEqual(budget.used, 3 if index == 0 else 2)
                self.assertEqual(invitation.used, 1 if index == 0 else 0)
                self.assertRegex(row.run, r'^[0-9a-f]{32}$')
                self.assertNotEqual(row.run, 'a'*32)
            else:
                self.assertEqual((budget.used, invitation.used, row.run), (4, 2, 'a'*32))

    def test_yaksh_question_import_uses_selected_style_and_defaults_to_internal(self):
        import json
        import tempfile
        records = [{'type': 'mcq', 'description': 'Imported question', 'points': 1,
                    'testcase': [{'options': 'No', 'correct': False}, {'options': 'Yes', 'correct': True}]}]
        with tempfile.NamedTemporaryFile(mode='w+', suffix='.json') as source:
            json.dump(records, source)
            source.flush()
            for style in (None, 'standard'):
                options = {'title': f'Yaksh style {style}', 'owner': self.owner.username, 'stdout': io.StringIO()}
                if style:
                    options['style'] = style
                call_command('import_yaksh', source.name, **options)
                self.assertEqual(Exam.objects.get(title=options['title']).style, style or 'internal')

    @override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
    def test_demo_stays_internal_and_counters_equal_charged_submissions(self):
        from django.db.models import Count
        with patch.dict('os.environ', {'DEMO_PASSWORD': 'synthetic-style-demo-password'}):
            call_command('seed_demo', stdout=io.StringIO())
        demo_exams = Exam.objects.filter(owner__username='demo.admin')
        self.assertEqual(demo_exams.count(), 4)
        self.assertFalse(demo_exams.exclude(style='internal').exists())
        demo_attempts = Attempt.objects.filter(exam__in=demo_exams)
        self.assertTrue(demo_attempts.exists())
        self.assertFalse(demo_attempts.exclude(style='internal').exists())
        self.assertFalse(demo_attempts.filter(status='in_progress').exists())
        for counts in demo_attempts.values('exam_id', 'identity_id').annotate(charged=Count('pk')):
            self.assertEqual(AttemptBudget.objects.get(
                exam_id=counts['exam_id'], identity_id=counts['identity_id']).used, counts['charged'])

    def test_untimed_conversion_keeps_sentinel_despite_extra_minutes(self):
        self.exam.duration_minutes = 0
        self.exam.save()
        row = self.attempt()
        Attempt.objects.filter(pk=row.pk).update(extra_time_minutes=7)
        self.style('standard')
        response = self.client.post(self.start_url, {})
        self.assertEqual(response.status_code, 200, response.data)
        row.refresh_from_db()
        self.assertEqual((row.style, row.deadline), ('standard', NO_TIME_LIMIT))
        self.assertIsNone(response.data['deadline'])
        self.assertEqual(self.counters(), (1, 0))

    def test_reopened_internal_keeps_style_after_exam_changes_to_standard(self):
        row = self.attempt(guest=True)
        finalize(row)
        self.style('standard')
        reopened = self.manager.post(self.url+'reopenings/', {
            'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Restore original sitting',
            'answer_revision': row.answer_revision, 'submitted_at': row.submitted_at.isoformat(),
        }, format='json')
        self.assertEqual(reopened.status_code, 201, reopened.data)
        row.refresh_from_db()
        response = self.guest().post('/api/guest/exam/', {})
        self.assertEqual((response.data['style'], response.data['run']), ('internal', ''))
        self.assertEqual(row.style, 'internal')
        self.assertEqual(self.counters(), (1, 1))
        Attempt.objects.filter(pk=row.pk).update(deadline=timezone.now()-timedelta(hours=1))
        self.assertEqual(self.client.get(self.url).data['status'], 'graded')
        self.assertEqual(self.counters(), (1, 1))
