"""Participant reviews follow site options without exposing the answer key."""
import json
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from ._test_helpers import APIClient, set_options
from .models import Attempt, Exam, Invitation, Question, User
from .services import (
    apply_manual_grades,
    finalize,
    hash_token,
    identity_for_user,
    public_attempt,
    resolve_identity,
    start_attempt,
)


@override_settings(DEBUG=True)
class QuestionResultsTests(TestCase):
    def setUp(self):
        set_options(review_all_questions=False)
        self.owner = User.objects.create_user('feedback-owner', role='admin')
        self.user = User.objects.create_user('feedback-learner')
        self.exam = Exam.objects.create(
            owner=self.owner, title='Feedback assessment', published=True,
            allow_response_review=True, shuffle_questions=False, shuffle_options=False,
        )
        definitions = [
            ('single', 'ZQ-CORRECT-ONLY-7731', ['ZQ-CORRECT-OPTION-7731', 'Other'], [0]),
            ('short', 'Incorrect question', [], ['secret answer']),
            ('multiple', 'Partly correct question', ['First', 'Second', 'Third'], [0, 1]),
            ('essay', 'Written question', [], []),
        ]
        self.questions = [
            Question.objects.create(
                exam=self.exam, position=index, type=kind, description=text,
                options=options, solution=solution, points=10,
                grading_guide='private guide' if kind == 'essay' else '',
            )
            for index, (kind, text, options, solution) in enumerate(definitions)
        ]
        self.correct, self.incorrect, self.partial, self.written = [str(q.pk) for q in self.questions]
        self.attempt = start_attempt(self.exam.pk, identity_for_user(self.user))
        self.attempt.answers = {
            self.correct: 0, self.incorrect: 'my incorrect answer',
            self.partial: [0], self.written: 'My written response',
        }
        # Multiple choice is all-or-nothing automatically. The existing shared
        # points function also accepts manual credit, which supplies partial here.
        self.attempt.manual_grades = {
            self.correct: {'points': 10, 'feedback': 'ZQ-HIDDEN-FEEDBACK-7731'},
            self.incorrect: {'points': 0, 'feedback': 'Review this response.'},
            self.partial: {'points': 5, 'feedback': 'Select all applicable options.'},
        }
        self.attempt.save()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = f'/api/attempts/{self.attempt.pk}/'

    def assert_filtered(self, result, expected):
        keys = list(expected)
        self.assertTrue(result['review_available'])
        self.assertEqual(result['question_count'], 4)
        self.assertEqual([str(q['id']) for q in result['questions']], keys)
        self.assertEqual([q['position'] for q in result['questions']], list(expected.values()))
        self.assertEqual(set(result['question_results']), set(keys))
        self.assertEqual(result['answers'], {key: self.attempt.answers[key] for key in keys})
        self.assertEqual(result['manual_grades'], {
            key: value for key, value in self.attempt.manual_grades.items() if key in keys
        })
        serialized = json.dumps(result, default=str)
        for hidden in ('ZQ-CORRECT-ONLY-7731', 'ZQ-CORRECT-OPTION-7731',
                       'ZQ-HIDDEN-FEEDBACK-7731', 'secret answer', 'private guide'):
            self.assertNotIn(hidden, serialized)
        for question in result['questions']:
            self.assertFalse({'solution', 'grading_guide', 'answer_tolerances', 'answer_matching'} & question.keys())
        self.assertNotIn('"solution"', serialized)
        for field in ('answers', 'manual_grades', 'question_results'):
            self.assertNotIn(self.correct, result[field])

    def test_account_and_invitation_results_only_list_incorrect_and_partial(self):
        finalize(self.attempt)
        for guest in (False, True):
            with self.subTest(guest=guest):
                if guest:
                    self.client.force_authenticate(None)
                    Invitation.objects.create(
                        exam=self.exam, identity=resolve_identity('feedback-guest@example.test'), created_by=self.owner,
                        token_hash=hash_token('feedback'), expires_at=timezone.now() + timedelta(days=1),
                    )
                    exchanged = self.client.post('/api/guest/exchange/', {'token': 'feedback'}, format='json')
                    self.assertEqual(exchanged.status_code, 200)
                    started = self.client.post('/api/guest/exam/', {}, format='json')
                    self.assertEqual(started.status_code, 200)
                    attempt = Attempt.objects.get(pk=started.data['id'])
                    self.assertIsNone(attempt.identity.user_id)
                    attempt.answers = self.attempt.answers
                    attempt.manual_grades = self.attempt.manual_grades
                    finalize(attempt)
                    url = f'/api/attempts/{attempt.pk}/'
                else:
                    url = self.url
                result = self.client.get(url).json()
                self.assert_filtered(result, {self.incorrect: 2, self.partial: 3})
                self.assertEqual(result['question_results'], {self.incorrect: 'incorrect', self.partial: 'partial'})
                self.assertNotIn(self.written, result['question_results'])
                self.assertNotIn('Written question', json.dumps(result))

    def test_written_response_pending_partial_then_full_credit(self):
        finalize(self.attempt)
        self.assert_filtered(self.client.get(self.url).json(), {self.incorrect: 2, self.partial: 3})
        apply_manual_grades(self.attempt, {self.written: {'points': 5, 'feedback': 'Needs more detail.'}})
        result = self.client.get(self.url).json()
        self.assert_filtered(result, {self.incorrect: 2, self.partial: 3, self.written: 4})
        self.assertEqual(result['question_results'][self.written], 'partial')
        self.assertEqual(result['manual_grades'][self.written]['feedback'], 'Needs more detail.')
        apply_manual_grades(self.attempt, {self.written: {'points': 10, 'feedback': 'ZQ-FULL-WRITTEN-7731'}})
        result = self.client.get(self.url).json()
        self.assert_filtered(result, {self.incorrect: 2, self.partial: 3})
        self.assertNotIn('ZQ-FULL-WRITTEN-7731', json.dumps(result))
        self.assertNotIn('My written response', json.dumps(result))

    def test_active_attempt_unchanged_and_review_off_hides_all_lists(self):
        active = self.client.get(self.url, HTTP_X_ATTEMPT_RUN=self.attempt.run).json()
        self.assertEqual(len(active['questions']), 4)
        self.assertTrue(all('position' not in q for q in active['questions']))
        self.assertEqual(active['answers'], self.attempt.answers)
        self.assertEqual(active['manual_grades'], self.attempt.manual_grades)
        self.assertEqual(active['question_results'], {})
        finalize(self.attempt)
        self.exam.allow_response_review = False
        self.exam.save()
        hidden = self.client.get(self.url).json()
        self.assertFalse(hidden['review_available'])
        for field, empty in (('questions', []), ('answers', {}), ('question_results', {}), ('manual_grades', {})):
            self.assertEqual(hidden[field], empty)
        self.assertEqual(hidden['question_count'], 4)

    def test_shuffled_positions_follow_attempt_order(self):
        self.exam.shuffle_questions = True
        self.exam.save()
        other = User.objects.create_user('shuffled-feedback-learner')
        with patch('training.services.secrets.SystemRandom.shuffle', side_effect=lambda items: items.reverse()):
            shuffled = start_attempt(self.exam.pk, identity_for_user(other))
        self.assertEqual([str(q['id']) for q in shuffled.snapshot], [self.written, self.partial, self.incorrect, self.correct])
        shuffled.answers = self.attempt.answers
        shuffled.manual_grades = self.attempt.manual_grades
        finalize(shuffled)
        self.assert_filtered(public_attempt(shuffled), {self.partial: 2, self.incorrect: 3})

    def test_manager_grading_retains_full_paper_answers_results_and_grades(self):
        finalize(self.attempt)
        for review_all in (False, True):
            set_options(review_all_questions=review_all)
            for allow_review in (True, False):
                with self.subTest(review_all=review_all, allow_review=allow_review):
                    self.exam.allow_response_review = allow_review
                    self.exam.save()
                    self.client.force_authenticate(self.owner)
                    response = self.client.get(f'/api/results/{self.attempt.pk}/review/')
                    self.assertEqual(response.status_code, 200)
                    result = response.json()
                    self.assertEqual(result['questions'], self.attempt.snapshot)
                    self.assertEqual(result['answers'], self.attempt.answers)
                    self.assertEqual(result['manual_grades'], self.attempt.manual_grades)
                    self.assertEqual(result['question_results'], {
                        self.correct: 'correct', self.incorrect: 'incorrect',
                        self.partial: 'partial', self.written: 'pending',
                    })

    def test_all_correct_leaves_review_available_with_empty_lists(self):
        self.attempt.answers.update({self.incorrect: 'secret answer', self.partial: [0, 1]})
        self.attempt.manual_grades = {self.written: {'points': 10, 'feedback': 'Complete'}}
        finalize(self.attempt)
        self.assert_filtered(self.client.get(self.url).json(), {})

    def test_complete_review_includes_correct_partial_incorrect_and_pending_responses(self):
        set_options(review_all_questions=True)
        finalize(self.attempt)
        for guest in (False, True):
            with self.subTest(guest=guest):
                if guest:
                    self.client.force_authenticate(None)
                    invitation = Invitation.objects.create(
                        exam=self.exam, identity=self.attempt.identity, created_by=self.owner,
                        token_hash=hash_token('complete-feedback'),
                        expires_at=timezone.now() + timedelta(days=1),
                    )
                    session = self.client.session
                    session['guest_invitation'] = str(invitation.pk)
                    session.save()
                response = self.client.get(self.url)
                self.assertEqual(response.status_code, 200)
                result = response.json()
                self.assertTrue(result['review_available'])
                self.assertEqual(result['question_count'], 4)
                self.assertEqual([str(q['id']) for q in result['questions']],
                                 [self.correct, self.incorrect, self.partial, self.written])
                self.assertEqual([q['position'] for q in result['questions']], [1, 2, 3, 4])
                self.assertEqual(result['answers'], self.attempt.answers)
                self.assertEqual(result['manual_grades'], self.attempt.manual_grades)
                self.assertEqual(result['question_results'], {
                    self.correct: 'correct', self.incorrect: 'incorrect',
                    self.partial: 'partial', self.written: 'pending',
                })
                for question in result['questions']:
                    self.assertFalse({'solution', 'grading_guide', 'answer_tolerances', 'answer_matching'} & question.keys())
                for secret in ('secret answer', 'private guide'):
                    self.assertNotIn(secret, json.dumps(result))
