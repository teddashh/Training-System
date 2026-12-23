"""Use synthetic verdicts only. Never execute submitted text on this host."""
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from . import judge
from .models import Attempt, Course, Enrollment, Exam, ProgramJob, Question, User
from .programs import enqueue, run_one
from .services import (
    finalize,
    identity_for_user,
    public_attempt,
    record_answers,
    start_attempt,
)

SPEC = {
    'language': 'python', 'starter_code': '# draft',
    'tests': [
        {'kind': 'stdin', 'stdin': 'private-example', 'expected': 'secret-answer', 'weight': 2},
        {'kind': 'assertion', 'harness': 'hidden-check', 'weight': 1},
    ],
}
VERDICT = {'passed': False, 'earned': 2, 'possible': 3,
           'cases': [{'status': 'passed', 'weight': 2}, {'status': 'wrong_answer', 'weight': 1}]}


class ProgramFixture(TestCase):
    def setUp(self):
        available = patch('training.judge.available_languages', return_value=['python'])
        self.languages = available.start()
        self.addCleanup(available.stop)
        worker = patch('training.judge.evaluate', return_value=VERDICT)
        self.evaluate = worker.start()
        self.addCleanup(worker.stop)
        self.instructor = User.objects.create_user('lab-author', role='instructor')
        self.learner = User.objects.create_user('lab-participant')
        self.identity = identity_for_user(self.learner)
        self.exam = Exam.objects.create(title='Lab', published=True, owner=self.instructor, style='standard')
        self.question = Question.objects.create(exam=self.exam, description='Read the prompt', type='code',
                                                solution=[SPEC], points=2.5)
        self.key = str(self.question.pk)
        self.answers = {self.key: 'first submission'}

    def begin(self):
        attempt = start_attempt(self.exam.pk, self.identity)
        record_answers(attempt, self.answers)
        return attempt


class ProgramQueueTests(ProgramFixture):
    def test_admin_recovers_only_current_submissions_without_exposing_source(self):
        attempt = self.begin()
        finalize(attempt)
        job = ProgramJob.objects.get()
        ProgramJob.objects.update(status='failed', tries=3)
        client = APIClient()
        endpoint = '/api/grading/jobs/'
        body = {'job': str(job.pk), 'revision': job.updated_at.isoformat()}
        for user in (self.instructor, self.learner):
            client.force_authenticate(user)
            self.assertEqual(client.get(endpoint).status_code, 403)
            self.assertEqual(client.post(endpoint, body, format='json').status_code, 403)
        client.force_authenticate(User.objects.create_user('ops', role='admin'))
        response = client.get(endpoint)
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        data = response.json()
        self.assertEqual(data['counts'], {'failed': 1, 'queued': 0, 'running': 0})
        self.assertEqual(data['items'][0]['job'], str(job.pk))
        for text in ('first submission', 'private-example', 'secret-answer', self.learner.username):
            self.assertNotIn(text, str(data))
        self.assertEqual(client.post(endpoint, {**body, 'revision': timezone.now().isoformat()}, format='json').status_code, 409)
        self.languages.return_value = []
        self.assertEqual(client.post(endpoint, body, format='json').status_code, 400)
        self.languages.return_value = ['python']
        self.assertEqual(client.post(endpoint, body, format='json').status_code, 202)
        self.assertEqual(client.post(endpoint, body, format='json').status_code, 409)
        self.assertEqual(client.get(endpoint).json()['counts']['queued'], 1)
        self.assertTrue(run_one())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        self.assertEqual(client.get(endpoint).json()['items'], [])

    def test_recovery_does_not_replace_a_human_grade_or_a_changed_response(self):
        attempt = self.begin()
        finalize(attempt)
        job = ProgramJob.objects.get()
        ProgramJob.objects.update(status='failed')
        client = APIClient()
        client.force_authenticate(User.objects.create_user('ops', role='admin'))
        body = {'job': str(job.pk), 'revision': job.updated_at.isoformat()}
        for changes in ({'manual_grades': {self.key: {'points': 1}}},
                        {'manual_grades': {}, 'answers': {self.key: 'replacement'}}):
            Attempt.objects.filter(pk=attempt.pk).update(**changes)
            self.assertEqual(client.post('/api/grading/jobs/', body, format='json').status_code, 409)
        self.assertEqual(ProgramJob.objects.get().status, 'failed')

    def test_disabled_and_blank_submission_never_runs(self):
        self.languages.return_value = []
        with self.assertRaises(ValidationError):
            start_attempt(self.exam.pk, self.identity)
        self.assertFalse(Attempt.objects.exists())
        self.languages.return_value = ['python']
        attempt = start_attempt(self.exam.pk, self.identity)
        finalize(attempt)
        self.assertEqual((attempt.status, attempt.score), ('graded', 0))
        self.assertFalse(ProgramJob.objects.exists())
        self.evaluate.assert_not_called()

    def test_submission_without_preview_queues_exact_frozen_source_and_awards_partial_points(self):
        attempt = self.begin()
        self.question.delete()
        finalize(attempt)
        self.assertEqual(attempt.status, 'pending_review')
        self.assertTrue(public_attempt(attempt)['programs_pending'])
        self.evaluate.assert_not_called()
        call_command('grade_programs', limit=1, stdout=StringIO())
        self.evaluate.assert_called_once_with(attempt.snapshot[0]['solution'][0], 'first submission')
        attempt.refresh_from_db()
        self.assertEqual((attempt.status, attempt.score), ('graded', 66.8))
        self.assertFalse(public_attempt(attempt)['programs_pending'])
        self.assertFalse(run_one())
        self.assertEqual(attempt.grading_revision, 1)

    def test_run_is_idempotent_and_finalization_reuses_an_exact_result(self):
        attempt = self.begin()
        job = enqueue(attempt, attempt.snapshot[0], self.answers[self.key])
        self.assertEqual(enqueue(attempt, attempt.snapshot[0], self.answers[self.key]).pk, job.pk)
        self.assertTrue(run_one())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'in_progress')
        self.assertEqual(attempt.manual_grades, {})
        self.assertEqual(public_attempt(attempt)['code_results'][self.key]['result'], VERDICT)
        finalize(attempt)
        self.assertEqual((attempt.status, attempt.score), ('graded', 66.8))
        self.assertEqual(self.evaluate.call_count, 1)

    def test_a_late_worker_cannot_replace_an_edited_answer(self):
        attempt = self.begin()
        old = enqueue(attempt, attempt.snapshot[0], self.answers[self.key])

        def submit_replacement(*args):
            record_answers(attempt, {self.key: 'revised answer'}, submitting=True)
            finalize(attempt)
            return VERDICT

        self.evaluate.side_effect = submit_replacement
        run_one()
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'pending_review')
        self.assertEqual(attempt.manual_grades, {})
        self.assertFalse(ProgramJob.objects.filter(pk=old.pk).exists())
        self.evaluate.side_effect = None
        run_one()
        self.assertEqual(self.evaluate.call_args.args[1], 'revised answer')
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')

    def test_bounded_retries_and_manual_recovery_do_not_report_outages_as_zero(self):
        attempt = self.begin()
        finalize(attempt)
        self.evaluate.side_effect = judge.JudgeUnavailable('infrastructure failure')
        for expected in (1, 2, 3):
            ProgramJob.objects.update(available_at=timezone.now() - timedelta(minutes=1))
            self.assertTrue(run_one())
            self.assertEqual(ProgramJob.objects.get().tries, expected)
            self.assertFalse(run_one())
        job = ProgramJob.objects.get()
        self.assertEqual(job.status, 'failed')
        self.assertNotIn('infrastructure', str(job.result))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'pending_review')
        self.assertIsNone(public_attempt(attempt)['score'])
        self.evaluate.side_effect = None
        call_command('grade_programs', retry_failed=True, limit=1, stdout=StringIO())
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, 'graded')
        ProgramJob.objects.update(updated_at=timezone.now() - timedelta(days=10))
        call_command('grade_programs', limit=1, stdout=StringIO())
        self.assertFalse(ProgramJob.objects.exists())
        self.assertEqual(public_attempt(attempt)['code_results'][self.key]['result'], VERDICT)

    def test_lease_updates_never_rewrite_foreign_keys_or_resend_source_text(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        attempt = self.begin()
        finalize(attempt)
        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(run_one())
        writes = [query['sql'] for query in queries if query['sql'].startswith('UPDATE "training_programjob"')]
        self.assertEqual(len(writes), 2)
        for sql in writes:
            self.assertNotIn('attempt_id', sql)
            self.assertNotIn('bank_source', sql)
            self.assertNotIn('signature', sql)

    def test_a_superseded_lease_cannot_overwrite_its_successor(self):
        attempt = self.begin()
        finalize(attempt)
        full = {**VERDICT, 'passed': True, 'earned': 3,
                'cases': [{'status': 'passed', 'weight': 2}, {'status': 'passed', 'weight': 1}]}

        def stall(*args):
            ProgramJob.objects.update(available_at=timezone.now() - timedelta(seconds=1))
            self.evaluate.side_effect = None
            self.evaluate.return_value = full
            self.assertTrue(run_one())
            return VERDICT

        self.evaluate.side_effect = stall
        run_one()
        attempt.refresh_from_db()
        self.assertEqual(ProgramJob.objects.get().result, full)
        self.assertEqual((attempt.score, attempt.grading_revision), (100, 1))


class ProgramAttemptTests(ProgramFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.run = {'answer': self.answers[self.key], 'answer_revision': 1}

    def test_attempt_runs_bind_to_saved_revision_owner_and_native_security(self):
        attempt = self.begin()
        path = f'/api/attempts/{attempt.pk}/'
        code = f'{path}code/{self.key}/'
        start = self.client.get(path).data
        self.assertNotIn('secret-answer', str(start))
        self.assertNotIn('hidden-check', str(start))
        self.assertEqual(start['questions'][0]['program']['starter_code'], '# draft')
        self.assertIn('python', self.client.get('/api/auth/session/').data['options']['programming_languages'])
        for mismatch in ({'answer_revision': 0}, {'answer': 'different'}, {'answer_revision': True}):
            self.assertEqual(self.client.post(code, {**self.run, **mismatch}, format='json').status_code, 409)
        with patch('training.views.accessible_attempt', side_effect=ValidationError):
            self.assertEqual(self.client.post(code, self.run, format='json').status_code, 400)
        self.assertFalse(ProgramJob.objects.exists())
        reply = self.client.post(code, self.run, format='json')
        self.assertEqual(reply.status_code, 202, reply.data)
        self.assertEqual(reply.data['answer_revision'], 1)
        self.assertEqual(reply.data['status'], 'queued')
        poll = code + '?id=' + reply.data['id']
        self.client.force_authenticate(self.instructor)
        self.assertIn(self.client.get(poll).status_code, (403, 404))
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.get(code+'?id=broken').status_code, 404)
        self.assertEqual(self.client.get(poll).data['status'], 'queued')
        run_one()
        self.assertEqual(self.client.get(poll).data['result'], VERDICT)
        self.client.patch(path, {'answers': {self.key: 'revision two'}}, format='json')
        self.assertEqual(self.client.get(poll).status_code, 404)
        self.assertEqual(self.client.get(path).data['code_results'], {})
        self.assertEqual(self.client.post(path, {}, format='json').data['status'], 'pending_review')
        run_one()
        self.exam.allow_response_review = False
        self.exam.save()
        result = self.client.get(path).data
        self.assertEqual((result['status'], result['score']), ('graded', 66.8))
        self.assertEqual(result['code_results'], {})
        self.assertNotIn('hidden-check', str(result))

    def test_internal_runs_and_hidden_questions_require_current_access(self):
        self.exam.style = 'internal'
        self.exam.allow_skip = False
        self.exam.save()
        second = Question.objects.create(exam=self.exam, description='Next', type='code', position=1, solution=[SPEC])
        attempt = start_attempt(self.exam.pk, self.identity)
        hidden = f'/api/attempts/{attempt.pk}/code/{second.pk}/'
        self.assertEqual(self.client.post(hidden, self.run, format='json').status_code, 409)
        self.client.credentials(HTTP_X_ATTEMPT_RUN=attempt.run)
        self.assertEqual(self.client.post(hidden, self.run, format='json').status_code, 404)
        self.assertFalse(ProgramJob.objects.exists())

    def test_preview_grades_independently_and_never_exposes_fixtures(self):
        self.client.force_authenticate(self.instructor)
        response = self.client.post(f'/api/exams/{self.exam.pk}/previews/', {'mode': 'learner'}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        path = f'/api/previews/{response.data["id"]}/'
        self.client.patch(path, {'answers': self.answers, 'answer_revision': 0}, format='json')
        url = f'{path}code/{self.key}/'
        job = self.client.post(url, self.run, format='json')
        self.assertEqual(job.status_code, 202)
        self.assertEqual(self.client.post(path, {'answer_revision': 1}, format='json').data['status'], 'pending_review')
        run_one()
        result = self.client.get(path+'review/').data
        self.assertEqual(result['score'], 66.8)
        self.assertNotIn('secret-answer', str(result))
        self.assertFalse(Attempt.objects.exists())


class ProgramPracticeTests(ProgramFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.instructor)
        self.bank = '/api/question-bank/'
        self.data = {'type': 'code', 'solution': [SPEC], 'points': 2.5, 'description': 'Practice in the lab'}

    def create(self):
        response = self.client.post(self.bank, self.data, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def test_authoring_requires_configured_language_and_private_valid_bounded_cases(self):
        self.languages.return_value = []
        self.assertEqual(self.client.post(self.bank, self.data, format='json').status_code, 400)
        self.languages.return_value = ['python']
        for change in ({'language': 'java'}, {'tests': []}, {'url': 'bad'}):
            bad = {**self.data, 'solution': [{**SPEC, **change}]}
            self.assertEqual(self.client.post(self.bank, bad, format='json').status_code, 400)
        self.create()

    def test_bank_checks_are_private_to_the_requester_and_the_transient_source_is_erased(self):
        url = f'{self.bank}{self.create()}/check/'
        result = self.client.post(url, {'answer': 'bank response'}, format='json')
        self.assertEqual(result.status_code, 202)
        self.assertIsNone(result.data['points'])
        poll = url + '?id=' + result.data['code']['id']
        self.assertTrue(run_one())
        self.assertEqual(ProgramJob.objects.get().bank_source, '')
        self.assertEqual(self.client.get(poll).data['points'], 1.67)
        self.client.force_authenticate(User.objects.create_user('another', role='exam_admin'))
        self.assertEqual(self.client.get(poll).status_code, 404)
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.get(poll).status_code, 403)
        self.assertFalse(Attempt.objects.exists())

    def test_archived_bank_check_does_not_leave_a_queued_record(self):
        key = self.create()
        url = f'{self.bank}{key}/'
        self.client.patch(url, {'archived': True}, format='json')
        self.assertEqual(self.client.post(url+'check/', {'answer': 'draft'}, format='json').status_code, 404)
        self.assertFalse(ProgramJob.objects.exists())

    def test_practice_resumes_without_tests_and_does_not_create_participant_records(self):
        key = self.create()
        exam = f'/api/exams/{self.exam.pk}/'
        self.assertEqual(self.client.patch(exam, {'practice_ids': [key]}, format='json').status_code, 200)
        self.client.force_authenticate(self.learner)
        url = exam + 'practice/'
        started = self.client.get(url).data
        self.assertNotIn('private-example', str(started))
        self.assertEqual(started['questions'][0]['program']['language'], 'python')
        answer = {'question': key, 'answer': 'lab text', 'revision': started['revision']}
        sent = self.client.post(url, answer, format='json')
        self.assertEqual(sent.status_code, 200)
        self.assertEqual(sent.data['results'][str(key)]['code']['status'], 'queued')
        self.assertNotIn('secret-answer', str(sent.data))
        self.assertEqual(self.client.post(url, answer, format='json').status_code, 409)
        self.assertTrue(run_one())
        done = self.client.get(url).data['results'][str(key)]
        self.assertEqual(done['points'], 1.67)
        self.assertEqual(done['solution'], [])
        self.assertNotIn('hidden-check', str(done))
        self.assertEqual(done['code']['result'], VERDICT)
        self.assertFalse(Attempt.objects.exists())


class ProgramLegacyTests(ProgramFixture):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.instructor)
        self.course = Course.objects.create(owner=self.instructor, title='Lab', published=True)
        Enrollment.objects.create(user=self.learner, course=self.course)
        self.exam.courses.add(self.course)

    def test_stdio_assertions_and_explicit_harness_are_validated_without_dispatch(self):
        data = {'description': 'Lab', 'type': 'code', 'language': 'python', 'snippet': '# draft',
                'test_cases': [
                    {'test_case_type': 'stdiobasedtestcase', 'expected_input': 'private', 'expected_output': 'secret'},
                    {'test_case_type': 'standardtestcase', 'test_case': 'assertion text', 'weight': 2.0},
                    {'test_case_type': 'hooktestcase', 'hook_code': 'prefix {{submission}} suffix', 'expected_output': 'secret'},
                ]}
        uri = '/api/questions/'
        created = self.client.post(uri, data, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual([c['kind'] for c in created.data['solution'][0]['tests']], ['stdin', 'assertion', 'custom'])
        path = f'{uri}{created.data["id"]}/'
        self.assertEqual(self.client.put(path, created.data, format='json').status_code, 200)
        for case in ({'test_case_type': 'hooktestcase', 'hook_code': 'unknown scoring routine'},
                     {'test_case_type': 'standardtestcase', 'test_case': 'text', 'test_case_args': 'unsupported'}):
            result = self.client.post(uri, {**data, 'test_cases': [case]}, format='json')
            self.assertEqual(result.status_code, 422)
        self.languages.return_value = []
        self.assertEqual(self.client.post(uri, data, format='json').status_code, 422)
        self.evaluate.assert_not_called()

    def test_historical_validation_and_poll_use_native_grading_and_review_gate(self):
        self.client.force_authenticate(self.learner)
        response = self.client.get(f'/api/start_quiz/{self.course.pk}/{self.exam.pk}/')
        self.assertEqual(response.status_code, 201, response.data)
        paper = response.data['answerpaper']
        self.assertEqual(paper['questions'][0]['snippet'], '# draft')
        self.assertEqual(paper['questions'][0]['test_cases'], [])
        self.assertNotIn('secret-answer', str(response.data))
        save = f'/api/validate/{paper["id"]}/{self.key}/'
        sent = self.client.post(save, {'answer': 'first'}, format='json')
        self.assertEqual(sent.data['status'], 'queued')
        old = f'/api/validate/{sent.data["uid"]}/'
        sent = self.client.post(save, {'answer': ['replacement']}, format='json')
        self.assertEqual(self.client.get(old).status_code, 404)
        poll = f'/api/validate/{sent.data["uid"]}/'
        self.assertEqual(self.client.get(poll).data['status'], 'queued')
        run_one()
        result = self.client.get(poll).data
        self.assertEqual(result['status'], 'done')
        self.assertFalse(result['success'])
        self.assertNotIn('hidden-check', str(result))
        self.assertEqual(self.evaluate.call_args.args[1], 'replacement')
        self.exam.allow_response_review = False
        self.exam.save()
        finished = self.client.post(f'/api/quit/{paper["id"]}/', {}, format='json')
        self.assertEqual(finished.data['marks_obtained'], 1.67)
        self.assertEqual(self.client.get(poll).data['status'], 'withheld')

    def test_native_edits_retire_legacy_poll_handles_before_another_worker_runs(self):
        self.client.force_authenticate(self.learner)
        paper = self.client.get(f'/api/start_quiz/{self.course.pk}/{self.exam.pk}/').data['answerpaper']
        save = f'/api/validate/{paper["id"]}/{self.key}/'
        sent = self.client.post(save, {'answer': 'first'}, format='json')
        poll = f'/api/validate/{sent.data["uid"]}/'
        attempt = Attempt.objects.get()
        url = f'/api/attempts/{attempt.pk}/'
        self.client.patch(url, {'answers': {self.key: 'changed'}}, format='json')
        self.assertFalse(ProgramJob.objects.exists())
        self.client.post(url+f'code/{self.key}/', {'answer': 'changed', 'answer_revision': 2}, format='json')
        self.assertTrue(run_one())
        self.assertEqual(self.client.get(poll).status_code, 404)


class JudgeLoopbackTests(TestCase):
    def test_real_worker_polls_local_service_and_never_stores_output(self):
        import json
        import secrets
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread

        jobs = []

        class SyntheticJudge(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, payload):
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                jobs.append((body['language_id'], body['enable_network']))
                self.reply({'token': str(len(jobs))})

            def do_GET(self):
                self.reply({'status_id': 3 if len(jobs) == 1 else 4, 'stdout': 'sensitive-output'})

        server = ThreadingHTTPServer(('127.0.0.1', 0), SyntheticJudge)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_port}'
        with self.settings(JUDGE_URL=url, JUDGE_ALLOW_LOOPBACK=True, JUDGE_TOKEN=secrets.token_urlsafe(),
                           JUDGE_LANGUAGE_IDS={'python': 17}):
            learner = User.objects.create_user('local-learner')
            owner = User.objects.create_user('local-facilitator', role='instructor')
            exam = Exam.objects.create(title='Local lab', owner=owner, published=True, style='standard')
            q = Question.objects.create(exam=exam, type='code', solution=[SPEC], points=1)
            attempt = start_attempt(exam.pk, identity_for_user(learner))
            record_answers(attempt, {str(q.pk): 'synthetic text only'}, submitting=True)
            finalize(attempt)
            self.assertEqual(jobs, [])
            call_command('grade_programs', limit=1, stdout=StringIO())
            attempt.refresh_from_db()
            self.assertEqual((attempt.status, attempt.score), ('graded', 67))
            self.assertEqual(jobs, [(17, False), (17, False)])
            self.assertNotIn('sensitive-output', str(ProgramJob.objects.get().result))
            self.assertNotIn('private-example', str(public_attempt(attempt)))


@skipUnlessDBFeature('has_select_for_update_skip_locked')
class ProgramConcurrencyTests(TransactionTestCase):
    def test_locked_job_does_not_block_another_worker_or_allow_a_second_claim(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from django.db import connections, transaction

        author = User.objects.create_user('queue-author', role='instructor')
        exam = Exam.objects.create(title='Concurrency', published=True, owner=author, style='standard')
        question = Question.objects.create(exam=exam, description='Example', type='code', solution=[SPEC], points=3)
        with patch('training.judge.available_languages', return_value=['python']):
            for index in range(2):
                user = User.objects.create_user('participant-' + str(index))
                attempt = start_attempt(exam.pk, identity_for_user(user))
                record_answers(attempt, {str(question.pk): 'case ' + str(index)})
                finalize(attempt)
        first, second = ProgramJob.objects.order_by('available_at', 'pk')
        contacted = Event()
        release = Event()

        def evaluate(spec, source):
            if source == 'case 1':
                contacted.set()
                self.assertTrue(release.wait(15))
            return VERDICT

        def worker():
            try:
                return run_one()
            finally:
                connections.close_all()

        with patch('training.judge.evaluate', side_effect=evaluate) as remote, ThreadPoolExecutor(2) as pool:
            try:
                with transaction.atomic():
                    ProgramJob.objects.select_for_update().get(pk=first.pk)
                    active = pool.submit(worker)
                    self.assertTrue(contacted.wait(10))
                    leased = ProgramJob.objects.select_for_update(nowait=True).get(pk=second.pk)
                    self.assertEqual((leased.status, leased.tries), ('running', 1))
                self.assertTrue(pool.submit(worker).result(timeout=10))
                self.assertFalse(pool.submit(worker).result(timeout=10))
            finally:
                release.set()
            self.assertTrue(active.result(timeout=10))
            self.assertEqual(remote.call_count, 2)
        self.assertEqual(ProgramJob.objects.filter(status='done', tries=1).count(), 2)
        self.assertEqual(Attempt.objects.filter(status='graded').count(), 2)
