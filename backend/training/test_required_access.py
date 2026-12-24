"""The required lesson gate must apply independently of how a paper is discovered."""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from ._test_helpers import APIClient
from .admission import completion_evidence, missing_requirement
from .general_invitations import check_general
from .models import (
    Attempt,
    AttemptBudget,
    Course,
    CourseAssessment,
    CourseSession,
    Enrollment,
    GeneralInvitation,
    Invitation,
    LearningAssignment,
    TrainingLink,
    TrainingLinkVisitor,
    User,
)
from .services import (
    exam_audience_sets,
    hash_token,
    identity_for_user,
    in_exam_audience,
    start_attempt,
    visible_exam,
)
from .tests import make_exam


@override_settings(DEBUG=True)
class RequiredAccessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('required-owner', role='admin')
        self.learner = User.objects.create_user('required-learner')
        self.identity = identity_for_user(self.learner)
        self.course = Course.objects.create(owner=self.owner, title='Required lessons', published=True)
        self.exam = make_exam(self.owner)
        self.exam.audience = 'course'
        self.exam.style = 'standard'
        self.exam.save()
        self.link = CourseAssessment.objects.create(course=self.course, exam=self.exam, release='required')
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.start = f'/api/exams/{self.exam.pk}/start/'
        self.now = timezone.now()

    def test_other_grants_and_progress_cannot_override_unmet_requirements(self):
        other = Course.objects.create(owner=self.owner, title='Immediate', published=True)
        Enrollment.objects.create(user=self.learner, course=other, status='approved')
        CourseAssessment.objects.create(course=other, exam=self.exam)
        LearningAssignment.objects.create(exam=self.exam, user=self.learner, created_by=self.owner)
        self.exam.allowed_users.add(self.learner)
        for audience in ('course', 'people', 'all'):
            with self.subTest(audience=audience):
                self.exam.audience = audience
                self.exam.save(update_fields=['audience'])
                self.assertFalse(in_exam_audience(self.exam, self.learner))
                self.assertEqual(self.client.post(self.start).status_code, 404)
                with self.assertRaises(PermissionDenied):
                    start_attempt(self.exam.pk, self.identity)
        seat = Enrollment.objects.create(user=self.learner, course=self.course, status='approved', progress=100)
        for status, completed, published, release_at in (
            ('approved', None, True, None),
            ('pending', self.now, True, None),
            ('approved', self.now, False, None),
            ('approved', self.now, True, self.now + timedelta(days=1)),
        ):
            with self.subTest(status=status, published=published, release_at=release_at):
                seat.status, seat.completed_at = status, completed
                seat.save()
                self.course.published, self.course.release_at = published, release_at
                self.course.save()
                self.assertEqual(self.client.post(self.start).status_code, 404)
        self.assertFalse(AttemptBudget.objects.exists())
        self.course.release_at = self.now
        self.course.save()
        self.assertEqual(self.client.post(self.start).status_code, 200)
        self.assertEqual(Attempt.objects.count(), 1)

    def test_membership_is_batched_and_each_paper_requires_its_own_course(self):
        papers = [self.exam, *(make_exam(self.owner) for _ in range(5))]
        for paper in papers[1:]:
            CourseAssessment.objects.create(course=self.course, exam=paper, release='required')
        for completed in (False, True):
            if completed:
                Enrollment.objects.create(user=self.learner, course=self.course, status='approved',
                                          completed_at=self.now, progress=100)
            with self.assertNumQueries(2):
                membership = exam_audience_sets(self.learner, refresh_completion=False)
            with self.assertNumQueries(0):
                for paper in papers:
                    self.assertEqual(visible_exam(paper, self.learner, membership), completed)
        self.assertEqual(self.client.post(self.start).status_code, 200)
        attempt = Attempt.objects.get()
        Enrollment.objects.filter(user=self.learner).update(status='cancelled')
        self.assertEqual(self.client.get(f'/api/attempts/{attempt.pk}/').status_code, 200)
        self.assertEqual(start_attempt(self.exam.pk, self.identity).pk, attempt.pk)

    def test_required_seat_is_scoped_to_the_learner_and_current_course_release(self):
        Enrollment.objects.create(user=self.owner, course=self.course, status='approved',
                                  completed_at=self.now, progress=100)
        self.assertTrue(visible_exam(self.exam, self.owner))
        self.assertFalse(visible_exam(self.exam, self.learner))
        seat = Enrollment.objects.create(user=self.learner, course=self.course, status='approved',
                                         completed_at=self.now, progress=100)
        for status, published, release_at, allowed in (
            ('approved', True, self.now, True),
            ('removed', True, self.now, False),
            ('approved', False, self.now, False),
            ('approved', True, self.now + timedelta(days=1), False),
            ('approved', True, None, True),
        ):
            with self.subTest(status=status, published=published, release_at=release_at):
                seat.status = status
                seat.save(update_fields=['status'])
                self.course.published, self.course.release_at = published, release_at
                self.course.save(update_fields=['published', 'release_at'])
                with self.assertNumQueries(2):
                    membership = exam_audience_sets(self.learner, refresh_completion=False)
                self.assertEqual(self.exam.pk in membership['blocked_required'], not allowed)
                self.assertEqual(visible_exam(self.exam, self.learner, membership), allowed)

    def test_one_unmet_link_blocks_both_another_completion_and_a_future_session(self):
        # Legacy/imported data can contain multiple grants in either creation order.
        other = Course.objects.create(owner=self.owner, title='Second course', published=True)
        scheduled = Course.objects.create(owner=self.owner, title='Class', published=True, delivery_mode='scheduled')
        session = CourseSession.objects.create(course=scheduled, title='Later', starts_at=self.now + timedelta(days=1),
                                               ends_at=self.now + timedelta(days=2))
        Enrollment.objects.create(user=self.learner, course=scheduled, status='approved', session=session)
        Enrollment.objects.create(user=self.learner, course=self.course, status='approved',
                                  completed_at=self.now, progress=100)
        CourseAssessment.objects.create(course=scheduled, exam=self.exam, release='after_session',
                                        allow_before_session_end=False)
        CourseAssessment.objects.create(course=other, exam=self.exam, release='required')
        membership = exam_audience_sets(self.learner)
        self.assertFalse(visible_exam(self.exam, self.learner, membership))
        for key in ('participation_opens', 'immediate_participation', 'participation'):
            self.assertNotIn(self.exam.pk, membership[key])
        Enrollment.objects.create(user=self.learner, course=other, status='approved',
                                  completed_at=self.now, progress=100)
        membership = exam_audience_sets(self.learner)
        self.assertEqual(membership['participation'], {self.exam.pk})
        self.assertEqual(membership['participation_opens'], {self.exam.pk: session.ends_at})
        self.assertTrue(visible_exam(self.exam, self.learner, membership))

    def test_link_issuance_and_preexisting_general_access_are_blocked(self):
        self.client.force_authenticate(self.owner)
        for path, data in (
            ('invitations/issue', {'key': self.learner.username}),
            ('invitations/bulk', {'csv': 'key\nrequired-learner\n'}),
            ('general-invitations', {}),
        ):
            with self.subTest(path=path):
                response = self.client.post(f'/api/{path}/', {'exam': self.exam.pk, **data}, format='json')
                self.assertEqual(response.status_code, 403)
        self.assertFalse(Invitation.objects.exists())
        self.assertFalse(GeneralInvitation.objects.exists())
        general = GeneralInvitation.objects.create(exam=self.exam, created_by=self.owner, token_hash=hash_token('old'))
        with self.assertRaises(PermissionDenied):
            check_general(general, require_mail=False)

    def guest(self):
        inv = Invitation.objects.create(
            exam=self.exam, created_by=self.owner, identity=self.identity,
            expires_at=self.now + timedelta(hours=2), token_hash=hash_token('old'), max_attempts=2,
        )
        guest = APIClient()
        session = guest.session
        session['guest_invitation'] = str(inv.pk)
        session.save()
        return inv, guest

    def test_a_guest_matching_a_qualified_account_cannot_start_or_take_over_its_sitting(self):
        Enrollment.objects.create(user=self.learner, course=self.course, status='approved', completed_at=self.now, progress=100)
        inv, guest = self.guest()
        self.assertEqual(guest.post('/api/guest/exam/').status_code, 403)
        self.assertFalse(Attempt.objects.exists())
        attempt = start_attempt(self.exam.pk, self.identity)
        self.assertEqual(guest.get('/api/guest/exam/').status_code, 403)
        self.assertEqual(guest.post('/api/guest/exam/').status_code, 403)
        self.assertEqual(guest.get(f'/api/attempts/{attempt.pk}/').status_code, 403)
        inv.refresh_from_db()
        self.assertEqual(inv.used, 0)

    def test_old_guest_sitting_and_history_survive_but_no_guest_retake(self):
        inv, guest = self.guest()
        self.link.release = 'after_completion'
        self.link.save()
        attempt = start_attempt(self.exam.pk, self.identity, inv)
        self.link.release = 'required'
        self.link.save()
        self.assertEqual(guest.post('/api/guest/exam/').status_code, 200)
        self.assertEqual(guest.get(f'/api/attempts/{attempt.pk}/').status_code, 200)
        Attempt.objects.filter(pk=attempt.pk).update(status='graded', passed=False)
        info = guest.get('/api/guest/exam/').json()
        self.assertEqual(info['remaining'], 0)
        self.assertEqual(info['last_result']['id'], str(attempt.pk))
        self.assertEqual(guest.post('/api/guest/exam/').status_code, 403)
        self.assertEqual(Attempt.objects.count(), 1)

    def test_training_link_lists_only_guest_eligible_quizzes(self):
        link = TrainingLink.objects.create(course=self.course, created_by=self.owner, token_hash=hash_token('old'),
                                           expires_at=self.now + timedelta(days=1))
        visitor = TrainingLinkVisitor.objects.create(link=link, identity=self.identity, email='example@example.com')
        other = make_exam(self.owner)
        CourseAssessment.objects.create(course=self.course, exam=other)
        guest = APIClient()
        session = guest.session
        session['guest_training_visitor'] = visitor.pk
        session.save()
        data = guest.get('/api/guest/training/').json()
        self.assertEqual([item['exam_id'] for item in data['quizzes']], [other.pk])
        response = guest.post('/api/guest/training/quiz/', {'exam': self.exam.pk}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Invitation.objects.filter(exam=self.exam).exists())

    def test_lesson_only_or_an_old_pass_cannot_unlock_another_course(self):
        next_course = Course(owner=self.owner, title='Next course', prerequisite=self.course)
        seat = Enrollment.objects.create(user=self.learner, course=self.course, status='approved',
                                         progress=100, completed_at=self.now)
        self.assertEqual(missing_requirement(next_course, self.learner), 'prerequisite')
        attempt = start_attempt(self.exam.pk, self.identity)
        Attempt.objects.filter(pk=attempt.pk).update(status='graded', passed=True)
        seat.completed_at = attempt.started_at + timedelta(seconds=1)
        seat.save()
        self.assertEqual(missing_requirement(next_course, self.learner), 'prerequisite')
        seat.completed_at = attempt.started_at
        seat.save()
        with self.assertNumQueries(1):
            evidence = completion_evidence([self.learner.pk])
        self.assertIsNone(missing_requirement(next_course, self.learner, evidence))
        CourseAssessment.objects.create(course=self.course, exam=make_exam(self.owner))
        self.assertIsNone(missing_requirement(next_course, self.learner))
        next_course.require_exam_pass = True
        self.assertEqual(missing_requirement(next_course, self.learner), 'passes')
