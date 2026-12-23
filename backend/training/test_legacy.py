"""Contract checks for legacy mobile endpoints. Native enrollment and roles still govern."""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied
from rest_framework.test import APIClient

from .models import (
    Attempt,
    AttemptBudget,
    BankQuestion,
    Course,
    Enrollment,
    Exam,
    Question,
    User,
)


class LegacyAuthoring(TestCase):
    def setUp(self):
        self.author = User.objects.create_user("facilitator", role="instructor")
        self.other = User.objects.create_user("colleague", role="instructor")
        self.learner = User.objects.create_user("participant")
        self.client = APIClient()
        self.client.force_authenticate(self.author)
        self.course = Course.objects.create(owner=self.author, title="Toolbox", published=True, requires_approval=True, blocks=[
            {"type": "text", "text": "For members only"}])
        self.questions = '/api/questions/'
        self.quizzes = '/api/quizzes/'
        self.papers = '/api/questionpapers/'

    def create(self, path, payload):
        response = self.client.post(path, payload, format='json')
        self.assertEqual(response.status_code, 201, getattr(response, 'data', None))
        return response.data

    def test_course_summaries_follow_enrollment_and_content_timing(self):
        self.client.force_authenticate(self.learner)
        path = f'/api/course/{self.course.pk}/'
        self.assertEqual(self.client.get('/api/get_courses/').data, [])
        self.assertNotIn('For members only', str(self.client.get(path).data))
        self.course.hidden = True
        self.course.save()
        self.assertEqual(self.client.get(path).status_code, 404)
        Enrollment.objects.create(user=self.learner, course=self.course)
        data = self.client.get('/api/get_courses/').data
        self.assertEqual(data[0]['name'], 'Toolbox')
        self.assertIn('For members only', str(data[0]['learning_module']))
        self.assertNotIn('registration_key', str(data))
        self.course.published = False
        self.course.save()
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get('/api/get_courses/').data, [])

    def test_owned_questions_support_test_cases_and_leave_native_copies_unchanged(self):
        payload = {'user': self.author.pk, 'description': 'Pick one', 'summary': 'Choice', 'type': 'mcq',
                   'points': 2, 'test_cases': [{'options': 'A', 'correct': True}, {'options': 'B', 'correct': False}]}
        first = self.create(self.questions, payload)
        self.assertEqual(first['type'], 'mcq')
        self.assertEqual(first['summary'], 'Choice')
        path = f'{self.questions}{first["id"]}/'
        self.assertEqual(self.client.get(path).data['test_cases'][0]['options'], 'A')
        self.assertEqual(self.client.get(self.questions+'?search=Pick').data[0]['user'], self.author.pk)
        self.assertEqual(self.client.get(self.questions+'?search=missing').data, [])
        response = self.client.put(path, {**payload, 'description': 'Changed'}, format='json')
        self.assertEqual(response.data['description'], 'Changed')
        self.assertEqual(BankQuestion.objects.get(pk=first['id']).solution, [0])
        for kind in ['code', 'upload']:
            self.assertEqual(self.client.post(self.questions, {**payload, 'type': kind}, format='json').status_code, 422)
        self.assertEqual(self.client.post(self.questions, {**payload, 'user': self.other.pk}, format='json').status_code, 403)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(self.questions).data, [])
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.delete(path).status_code, 404)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertEqual(self.client.get(path).status_code, 404)
        self.assertTrue(BankQuestion.objects.get(pk=first['id']).archived)

    def test_quiz_and_paper_lifecycle_reuses_native_versions_draws_and_confirmations(self):
        keys = [self.create(self.questions, {'description': title, 'type': 'string', 'solution': ['ok'], 'points': 2})['id']
                for title in ('One', 'Two', 'Three')]
        quiz = self.create(self.quizzes, {'description': 'Daily practice', 'creator': self.author.pk,
                                         'duration': 13, 'time_between_attempts': 0.5, 'course': self.course.pk})
        key = quiz['id']
        item = f'{self.quizzes}{key}/'
        paper = f'{self.papers}{key}/'
        self.assertEqual(self.client.get(item).data['duration'], 13)
        self.assertFalse(quiz['active'])
        self.assertEqual(Exam.objects.get(pk=key).retry_interval_minutes, 30)
        self.assertEqual(self.client.get(paper).status_code, 404)
        data = {'quiz': key, 'fixed_questions': keys[:1],
                'random_questions': [{'name': 'Set A', 'questions': keys[1:], 'num_questions': 1, 'marks': 3}]}
        saved = self.create(self.papers, data)
        self.assertEqual(saved['total_marks'], 5)
        self.assertEqual(saved['fixed_questions'], keys[:1])
        self.assertEqual(len(saved['random_questions']), 1)
        self.assertEqual(self.client.post(self.papers, data, format='json').status_code, 409)
        self.assertEqual(self.client.get(self.papers+'?quiz='+str(key)).data[0]['id'], key)
        self.assertEqual(self.client.put(paper, {**data, 'random_questions': saved['random_questions']}, format='json').status_code, 200)
        self.assertEqual(self.client.put(item, {'description': 'Morning', 'active': True}, format='json').status_code, 200)
        exam = Exam.objects.get(pk=key)
        self.assertTrue(exam.published)
        self.assertEqual(exam.questions.count(), 3)
        self.assertEqual(exam.paper_size(), 2)
        self.assertTrue(exam.versions.count() >= 3)
        self.client.force_authenticate(self.other)
        for path in [item, paper]:
            self.assertEqual(self.client.get(path).status_code, 404)
        self.client.force_authenticate(self.learner)
        for path in [self.questions, self.quizzes, self.papers]:
            self.assertEqual(self.client.get(path).status_code, 403)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.delete(paper).status_code, 400)
        confirmation = {'confirm_title': 'Morning'}
        self.assertEqual(self.client.delete(paper, confirmation, format='json').status_code, 204)
        self.assertFalse(Question.objects.filter(exam=exam).exists())
        self.assertFalse(self.client.get(item).data['active'])
        self.assertEqual(self.client.delete(item, confirmation, format='json').status_code, 204)
        self.assertFalse(Exam.objects.filter(pk=key).exists())

    def test_roundtrip_text_grading_preserves_native_modes_marks_and_literal_symbols(self):
        row = self.create(self.questions, {
            'description': 'A &amp; B', 'summary': 'PPE', 'type': 'string', 'points': 0.5,
            'solution': ['First', 'Second', 'Third'], 'answer_matching': ['normalized', 'exact', 'lower'],
        })
        path = f'{self.questions}{row["id"]}/'
        updated = self.client.put(path, row, format='json')
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data, row)
        current = BankQuestion.objects.get(pk=row['id'])
        self.assertEqual(current.answer_matching, ['normalized', 'exact', 'lower'])
        self.assertEqual(current.description, 'A & B')
        self.assertEqual(current.points, 0.5)
        row['test_cases'][0]['string_check'] = 'unsupported'
        self.assertEqual(self.client.put(path, row, format='json').status_code, 400)
        self.assertEqual(BankQuestion.objects.get(pk=current.pk).answer_matching, current.answer_matching)

    def test_unsupported_evaluators_and_uploads_are_rejected_before_saving(self):
        data = {'type': 'string', 'description': 'Check', 'solution': ['blue']}
        for extra in ({'code': 'text only'}, {'test_cases': [{'test_case_type': 'codetestcase'}]}):
            response = self.client.post(self.questions, {**data, **extra}, format='json')
            self.assertEqual(response.status_code, 422)
        upload = SimpleUploadedFile('answer.txt', b'fixture', content_type='text/plain')
        self.assertEqual(self.client.post(self.questions, {**data, 'file': upload}).status_code, 422)
        self.assertEqual(self.client.post(self.questions, {'summary': 'Incomplete'}).status_code, 400)
        self.assertFalse(BankQuestion.objects.exists())

    def test_paper_rejects_foreign_sources_and_nonowners(self):
        item = BankQuestion.objects.create(owner=self.other, description='Private', type='short', solution=['ok'])
        quiz = self.create(self.quizzes, {'description':'New'})
        data = {'quiz': quiz['id'], 'fixed_questions': [item.pk]}
        self.assertEqual(self.client.post(self.papers, data, format='json').status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.post(self.papers, data, format='json').status_code, 404)
        self.assertFalse(Question.objects.filter(exam_id=quiz['id']).exists())


class LegacyAttempts(TestCase):
    def setUp(self):
        self.author = User.objects.create_user('teacher', role='instructor')
        self.peer = User.objects.create_user('peer', role='instructor')
        self.learner = User.objects.create_user('student')
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.course = Course.objects.create(owner=self.author, title='Practice', published=True)
        self.row = Enrollment.objects.create(course=self.course, user=self.learner)
        self.exam = Exam.objects.create(owner=self.author, title='Weekly', published=True, audience='course',
                                        max_attempts=1, style='standard', allow_skip=False, allow_response_review=False)
        self.exam.courses.add(self.course)
        self.one = Question.objects.create(exam=self.exam, type='single', options=['A', 'B'],
                                           description='Pick', solution=[1], points=1, position=0)
        self.two = Question.objects.create(exam=self.exam, type='integer', description='How many?',
                                           solution=['42'], points=1.5, position=1)
        self.launch = f'/api/start_quiz/{self.course.pk}/{self.exam.pk}/'
        self.papers = '/api/answerpapers/'
        self.data = {'course': self.course.pk, 'question_paper': self.exam.pk, 'attempt_number': 1}

    def start(self):
        response = self.client.get(self.launch)
        self.assertEqual(response.status_code, 201, getattr(response, 'data', None))
        self.assertGreater(response.data['time_left'], 0)
        paper = response.data['answerpaper']
        self.save = f'/api/validate/{paper["id"]}/{self.one.pk}/'
        self.second = f'/api/validate/{paper["id"]}/{self.two.pk}/'
        self.quit = f'/api/quit/{paper["id"]}/'
        return paper

    def send(self, url, data=None):
        return self.client.post(url, data or {}, format='json')

    def test_one_frozen_paper_with_serial_navigation_and_no_live_correctness_or_solution(self):
        row = self.start()
        self.assertEqual(len(row['questions']), 1)
        self.assertEqual(row['questions'][0]['test_cases'][1], {'id': 2, 'options': 'B'})
        self.assertNotIn('solution', str(row))
        self.assertNotIn('correct', str(row))
        self.assertEqual(self.client.get(self.launch).status_code, 200)
        self.assertEqual(self.send(self.second, {'answer': ['42']}).status_code, 404)
        self.assertEqual(self.send(self.quit).status_code, 400)
        self.one.delete()  # A frozen paper survives a later author edit.
        self.assertEqual(self.send(self.save, {'answer': [0]}).status_code, 400)
        saved = self.send(self.save, {'answer': ['2'], 'answer_revision': 0})
        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertIsNone(saved.data['success'])
        self.assertEqual(len(saved.data['answerpaper']['questions']), 2)
        poll = f'/api/validate/{saved.data["uid"]}/'
        self.assertEqual(self.client.get(poll).data['status'], 'saved')
        self.assertEqual(self.send(self.save, {'answer': 1, 'answer_revision': 0}).status_code, 409)
        self.assertEqual(self.send(self.second, {'answer': ['42']}).status_code, 200)
        result = self.send(self.quit, {'answer_revision': 2}).data
        self.assertEqual(result['marks_obtained'], 2.5)
        self.assertEqual(result['percent'], 100)
        self.assertEqual(result['questions'], [])
        self.assertEqual(result['answers'], [])
        self.assertEqual(self.client.get(poll).data['status'], 'withheld')
        self.assertEqual(self.client.get(self.quit).data, result)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.assertEqual(self.client.get(self.launch).status_code, 403)
        self.assertEqual(self.send(self.papers, self.data).status_code, 403)

    def test_link_membership_and_native_limits_also_guard_direct_answerpaper_creation(self):
        self.row.delete()
        self.assertEqual(self.client.get(self.launch).status_code, 404)
        self.assertEqual(self.send(self.papers, self.data).status_code, 404)
        Enrollment.objects.create(course=self.course, user=self.learner)
        other = Course.objects.create(owner=self.author, title='Other', published=True)
        Enrollment.objects.create(course=other, user=self.learner)
        self.assertEqual(self.send(self.papers, {**self.data, 'course': other.pk}).status_code, 404)
        self.assertEqual(self.send(self.papers, {**self.data, 'attempt_number': 9}).status_code, 400)
        self.assertFalse(Attempt.objects.exists())
        created = self.send(self.papers, self.data)
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.data['id'], self.client.get(self.launch).data['answerpaper']['id'])
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.assertEqual(self.client.get(self.papers).status_code, 403)
        self.client.force_authenticate(self.peer)
        self.assertEqual(self.client.get(self.papers).data, [])
        self.client.force_authenticate(self.author)
        rows = self.client.get(self.papers+'?question_paper='+str(self.exam.pk)).data
        self.assertEqual(rows[0]['user'], self.learner.pk)
        self.assertNotIn('run', rows[0])
        self.assertNotIn('questions', rows[0])
        self.assertEqual(self.client.get(self.papers+'?course='+str(other.pk)).data, [])
        self.author.role = 'training_scheduler'
        self.author.save()
        self.assertEqual(self.client.get(self.papers).status_code, 403)

    def test_access_checks_apply_to_save_poll_and_quit_and_other_users_are_rejected(self):
        self.start()
        saved = self.send(self.save, {'answer': [1]})
        poll = f'/api/validate/{saved.data["uid"]}/'
        for who in (self.learner, self.peer):
            self.client.force_authenticate(who)
            with patch('training.views.accessible_attempt', side_effect=PermissionDenied):
                denied = 403 if who == self.learner else 404
                self.assertEqual(self.send(self.save, {'answer': [2]}).status_code, denied)
                self.assertEqual(self.client.get(poll).status_code, denied)
                self.assertEqual(self.client.get(self.quit).status_code, denied)
        self.assertEqual(Attempt.objects.get().answers, {str(self.one.pk): [0]})

    def test_unsafe_get_aliases_require_csrf_and_head_is_read_only(self):
        protected = APIClient(enforce_csrf_checks=True)
        protected.force_login(self.learner)
        self.assertEqual(protected.get(self.launch).status_code, 403)
        self.assertEqual(protected.head(self.launch).status_code, 405)
        self.assertFalse(Attempt.objects.exists())
        self.start()
        self.assertEqual(protected.get(self.quit).status_code, 403)
        self.assertEqual(Attempt.objects.get().status, 'in_progress')

    def test_internal_runs_cannot_be_swapped_and_polling_respects_live_review(self):
        self.exam.style = 'internal'
        self.exam.allow_skip = True
        self.exam.save()
        paper = self.start()
        self.assertEqual(self.send(self.save, {'answer': [1]}).status_code, 409)
        self.client.credentials(HTTP_X_ATTEMPT_RUN=paper['run'])
        saved = self.send(self.save, {'answer': [1]})
        poll = f'/api/validate/{saved.data["uid"]}/'
        self.client.credentials(HTTP_X_ATTEMPT_RUN='old')
        self.assertEqual(self.send(self.quit).status_code, 409)
        self.assertTrue(self.client.get(poll).data['left'])
        self.assertEqual(AttemptBudget.objects.get().used, 0)
        self.client.credentials(HTTP_X_ATTEMPT_RUN=paper['run'])
        self.assertEqual(self.send(self.quit).status_code, 200)
        self.assertEqual(AttemptBudget.objects.get().used, 1)
        self.exam.allow_response_review = True
        self.exam.save()
        result = self.client.get(poll).data
        self.assertEqual(result['status'], 'done')
        self.assertIs(result['success'], False)

    def test_no_execution_or_out_of_snapshot_answers(self):
        self.start()
        for key in ['code', 'upload']:
            self.assertEqual(self.send(self.save, {'answer': 'example', 'type': key}).status_code, 422)
        self.assertEqual(self.send(self.save, {'answer': [1, 2]}).status_code, 400)
        self.assertEqual(self.send(self.save, {'answer': [99]}).status_code, 400)
        self.assertEqual(self.send(self.save, {}).status_code, 400)
        self.assertEqual(Attempt.objects.get().answers, {})

    def test_expiration_finalizes_saved_answers_and_does_not_accept_late_changes(self):
        self.exam.allow_skip = True
        self.exam.save()
        self.start()
        Attempt.objects.update(deadline=timezone.now())
        self.assertEqual(self.send(self.save, {'answer': [2]}).status_code, 409)
        self.assertEqual(Attempt.objects.get().answers, {})
        self.assertEqual(Attempt.objects.get().status, 'graded')
