"""Definition evidence and participant binding, using synthetic content only."""
import importlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from ._test_helpers import APIClient, start_attempt
from .models import (
    Attempt,
    Course,
    CourseAssessment,
    CourseMaterial,
    CourseSession,
    CourseVersion,
    Enrollment,
    Exam,
    ExamVersion,
    Question,
    ScormPackage,
    User,
)
from .services import audit, finalize, identity_for_user
from .tests import make_exam
from .versioning import (
    annotate_current_version,
    capture_batch,
    capture_course_version,
    capture_exam_version,
    history_metadata,
)


@override_settings(DEBUG=True)
class DefinitionVersionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('version-manager', role='admin', display_name='Synthetic manager')
        self.learner = User.objects.create_user('version-learner')
        self.exam = make_exam(self.owner)
        self.course = Course.objects.create(title='Synthetic training', owner=self.owner, published=True)
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_ids_are_stable_and_current_version_reads_never_create(self):
        from .admin_forms import AttemptAdminForm
        self.assertNotIn('exam_version', AttemptAdminForm().fields)
        self.assertEqual(self.exam.record_id, f'EXAM-{self.exam.pk:06d}')
        self.assertEqual(self.course.record_id, f'TRN-{self.course.pk:06d}')
        self.assertIsNone(self.exam.current_version)
        self.assertIsNone(self.course.current_version)
        self.assertEqual(history_metadata(self.exam), [])
        self.assertFalse(ExamVersion.objects.exists())
        self.assertFalse(CourseVersion.objects.exists())
        capture_exam_version(self.exam, self.owner, baseline=False)
        with self.assertNumQueries(1):
            self.assertEqual(annotate_current_version(Exam.objects.all()).get().current_version, 1)

    def test_same_content_editor_save_keeps_version_despite_recreated_question_ids(self):
        first = capture_exam_version(self.exam, self.owner, baseline=False)
        old_question = self.exam.questions.get().pk
        response = self.client.patch(f'/api/exams/{self.exam.pk}/', {'title': self.exam.title,
            'questions': [{'description': 'Select the safe option', 'options': ['unsafe', 'safe'],
                           'solution': [1], 'points': 60, 'type': 'single', 'position': 0}]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotEqual(self.exam.questions.get().pk, old_question)
        self.assertEqual(self.exam.versions.get().pk, first.pk)
        self.assertEqual(response.data['current_version'], 1)

    def test_edit_increment_revert_and_immutable_history(self):
        first = capture_exam_version(self.exam, self.owner, baseline=False)
        for title in ['Updated synthetic title', self.exam.title]:
            response = self.client.patch(f'/api/exams/{self.exam.pk}/', {'title': title}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(list(self.exam.versions.values_list('number', flat=True)), [3, 2, 1])
        self.assertEqual(self.exam.versions.get(number=3).content_hash, first.content_hash)
        first.refresh_from_db()
        self.assertEqual(first.snapshot['title'], self.exam.title)
        first.number = 50
        with self.assertRaises(ValueError):
            first.save()
        with self.assertRaises(ValueError):
            self.exam.versions.update(snapshot={})
        with self.assertRaises(ValueError):
            self.exam.versions.all().delete()
        with self.assertRaises(ValueError):
            first.delete()

    def test_attempt_restart_binds_latest_and_finalization_keeps_original(self):
        first = capture_exam_version(self.exam, self.owner, baseline=False)
        attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        self.assertEqual(attempt.exam_version_id, first.pk)
        self.exam.title = 'Changed after participant started'
        self.exam.save()
        second = capture_exam_version(self.exam, self.owner)
        attempt.refresh_from_db()
        self.assertEqual(attempt.exam_version_id, first.pk)
        restarted = start_attempt(self.exam.pk, attempt.identity)
        self.assertEqual(restarted.pk, attempt.pk)
        self.assertEqual(restarted.exam_version_id, second.pk)
        self.exam.title = 'Changed during second sitting'
        self.exam.save()
        capture_exam_version(self.exam, self.owner)
        finalize(restarted)
        restarted.refresh_from_db()
        self.assertEqual(restarted.exam_version_id, second.pk)

    def test_reopen_preserves_exact_submitted_version_after_definition_edit(self):
        attempt = start_attempt(self.exam.pk, identity_for_user(self.learner))
        original = attempt.exam_version_id
        finalize(attempt)
        self.exam.title = 'Definition edited after submission'
        self.exam.save()
        capture_exam_version(self.exam, self.owner)
        response = self.client.post(f'/api/attempts/{attempt.pk}/reopenings/', {
            'request_id': str(uuid.uuid4()), 'minutes': 10, 'reason': 'Synthetic interrupted exam',
            'answer_revision': attempt.answer_revision, 'submitted_at': attempt.submitted_at.isoformat(),
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        resumed = start_attempt(self.exam.pk, attempt.identity)
        self.assertEqual(resumed.exam_version_id, original)

    def test_new_enrollment_binds_definition_and_later_progress_does_not_rebind(self):
        first = capture_course_version(self.course, self.owner, baseline=False)
        row = Enrollment.objects.create(course=self.course, user=self.learner)
        self.assertEqual(row.course_version_id, first.pk)
        self.course.title = 'Updated training content'
        self.course.save()
        capture_course_version(self.course, self.owner)
        row.progress, row.completed_at = 100, timezone.now()
        row.save()
        row.refresh_from_db()
        self.assertEqual(row.course_version_id, first.pk)

    def test_baseline_existing_definitions_does_not_invent_participant_versions(self):
        identity = identity_for_user(self.learner)
        old_attempt = Attempt.objects.create(exam=self.exam, identity=identity, number=1, snapshot=[],
                                             pass_score=70, deadline=timezone.now())
        old_enrollment = Enrollment.objects.create(course=self.course, user=self.learner)
        historical = MigrationExecutor(connection).loader.project_state([('training', '0037_definition_versions')]).apps
        module = importlib.import_module('training.migrations.0037_definition_versions')
        before = timezone.now()
        module.baseline_existing_definitions(historical, connection.schema_editor())
        version = self.exam.versions.get()
        self.assertTrue(version.baseline)
        self.assertIsNone(version.actor_id)
        self.assertGreaterEqual(version.created_at, before)
        self.assertEqual(version.snapshot['questions'][0]['solution'], [1])
        self.assertEqual(self.course.versions.count(), 1)
        old_attempt.refresh_from_db()
        old_enrollment.refresh_from_db()
        self.assertIsNone(old_attempt.exam_version_id)
        self.assertIsNone(old_enrollment.course_version_id)
        # A rolled-back application can still insert without the additive FKs.
        previous = MigrationExecutor(connection).loader.project_state([('training', '0036_session_time_zone')]).apps
        rollback_attempt = previous.get_model('training', 'Attempt').objects.create(exam_id=self.exam.pk,
            identity_id=identity.pk, number=2, snapshot=[], pass_score=70, deadline=timezone.now())
        self.assertIsNone(Attempt.objects.get(pk=rollback_attempt.pk).exam_version_id)
        rollback_user = previous.get_model('training', 'User').objects.create(username='rollback-version-learner')
        rollback_enrollment = previous.get_model('training', 'Enrollment').objects.create(
            course_id=self.course.pk, user_id=rollback_user.pk)
        self.assertIsNone(Enrollment.objects.get(pk=rollback_enrollment.pk).course_version_id)
        finalize(old_attempt)
        old_enrollment.progress = 50
        old_enrollment.save()
        old_attempt.refresh_from_db()
        old_enrollment.refresh_from_db()
        self.assertIsNone(old_attempt.exam_version_id)
        self.assertIsNone(old_enrollment.course_version_id)

    def test_snapshots_exclude_capabilities_and_metadata_excludes_answers(self):
        self.course.registration_key = 'synthetic-registration-capability'
        self.course.save()
        CourseMaterial.objects.create(course=self.course, title='Reference', created_by=self.owner,
            file_key='synthetic-storage-key', url='https://example.test/file?token=synthetic-secret')
        ScormPackage.objects.create(course=self.course, version='1.2', title='Package',
                                    launch_path='synthetic-launch-capability/index.html')
        CourseSession.objects.create(course=self.course, title='Session', starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(hours=1), meeting_url='https://example.test/meet?token=synthetic-secret')
        version = capture_course_version(self.course, self.owner)
        payload = json.dumps(version.snapshot)
        for forbidden in ['synthetic-registration-capability', 'synthetic-storage-key',
                          'synthetic-launch-capability', 'synthetic-secret']:
            self.assertNotIn(forbidden, payload)
        capture_exam_version(self.exam, self.owner)
        metadata = history_metadata(self.exam)[0]
        self.assertEqual(set(metadata), {'number', 'created_at', 'actor', 'baseline', 'content_hash'})
        self.assertEqual(metadata['actor'], 'Synthetic manager')
        self.assertNotIn('solution', json.dumps(metadata))

    def test_compound_training_creation_captures_only_final_definition_before_enrollment(self):
        now = timezone.now()
        response = self.client.post('/api/trainings/', {'request_id': str(uuid.uuid4()),
            'title': 'Complete synthetic training', 'sessions': [{'title': 'One', 'location': 'Room',
                'starts_at': (now + timedelta(days=1)).isoformat(),
                'ends_at': (now + timedelta(days=1, hours=1)).isoformat()},
                {'title': 'Two', 'location': 'Room', 'starts_at': (now + timedelta(days=2)).isoformat(),
                 'ends_at': (now + timedelta(days=2, hours=1)).isoformat()}],
            'exam': self.exam.pk, 'rosters': [{'session': 0, 'people': [self.learner.pk]}], 'notify': False}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        course = Course.objects.get(pk=response.data['course'])
        version = course.versions.get()
        self.assertFalse(version.baseline)
        self.assertEqual(len(version.snapshot['sessions']), 2)
        self.assertEqual(version.snapshot['assessments'][0]['exam_id'], self.exam.pk)
        self.assertEqual(course.enrollments.get().course_version_id, version.pk)

    def test_link_mutation_versions_only_affected_courses_and_preserves_exam_definition(self):
        capture_course_version(self.course, self.owner, baseline=False)
        capture_exam_version(self.exam, self.owner, baseline=False)
        for courses in [[self.course.pk], []]:
            response = self.client.patch(f'/api/exams/{self.exam.pk}/', {'courses': courses}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.course.versions.count(), 3)
        self.assertEqual(self.exam.versions.count(), 1)

    def test_snapshot_failure_rolls_back_definition_edit_and_audit(self):
        first = capture_exam_version(self.exam, self.owner, baseline=False)
        with (
            patch('training.versioning.exam_snapshot_v1', side_effect=RuntimeError('synthetic capture failure')),
            self.assertRaises(RuntimeError),
        ):
            self.client.patch(f'/api/exams/{self.exam.pk}/', {'title': 'Must roll back'}, format='json')
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.title, first.snapshot['title'])
        self.assertEqual(self.exam.versions.count(), 1)

    def test_batch_rollback_and_no_op_session_audit_create_no_intermediate_versions(self):
        capture_course_version(self.course, self.owner, baseline=False)
        with (
            self.assertRaises(RuntimeError),
            transaction.atomic(),
            capture_batch(),
        ):
            self.course.title = 'Uncommitted title'
            self.course.save()
            audit(self.owner, 'course.updated', self.course.pk)
            raise RuntimeError('rollback')
        self.assertEqual(self.course.versions.count(), 1)
        audit(self.owner, 'course.updated', self.course.pk)
        self.assertEqual(self.course.versions.count(), 1)

    def test_admin_question_edit_is_captured_after_related_save(self):
        from types import SimpleNamespace

        from django.contrib import admin

        from .admin import QuestionAdmin
        first = capture_exam_version(self.exam, self.owner, baseline=False)
        question = self.exam.questions.get()
        question.description = 'Updated in advanced administration'
        form = SimpleNamespace(instance=question, save_m2m=lambda: None)
        request = SimpleNamespace(user=self.owner)
        model_admin = QuestionAdmin(Question, admin.site)
        model_admin.save_model(request, question, form, True)
        model_admin.save_related(request, form, [], True)
        self.assertEqual(self.exam.versions.count(), 2)
        first.refresh_from_db()
        self.assertEqual(first.snapshot['questions'][0]['description'], 'Select the safe option')


@skipUnless(connection.vendor == 'postgresql', 'PostgreSQL row-lock evidence')
class VersionConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create_user('concurrent-version-owner', role='admin')
        self.learner = User.objects.create_user('concurrent-version-learner')
        self.exam = make_exam(self.owner)
        self.first = capture_exam_version(self.exam, self.owner, baseline=False)
        self.identity = identity_for_user(self.learner)

    def test_concurrent_duplicate_capture_produces_one_version(self):
        self.exam.title = 'One real edit'
        self.exam.save()
        def capture():
            try:
                return capture_exam_version(self.exam.pk).pk
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: capture(), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.exam.versions.count(), 2)

    def test_start_waits_for_definition_edit_and_binds_its_final_snapshot(self):
        locked, release = Event(), Event()
        def edit():
            try:
                with transaction.atomic():
                    exam = Exam.objects.select_for_update(no_key=True).get(pk=self.exam.pk)
                    exam.title = 'Committed newest definition'
                    exam.save()
                    exam.questions.update(solution=[0])
                    capture_exam_version(exam)
                    locked.set()
                    if not release.wait(10):
                        raise AssertionError('test release timed out')
            finally:
                connections.close_all()
        def start():
            try:
                return start_attempt(self.exam.pk, self.identity).exam_version_id
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            editing = pool.submit(edit)
            self.assertTrue(locked.wait(10))
            starting = pool.submit(start)
            release.set()
            editing.result(timeout=15)
            version_id = starting.result(timeout=15)
        self.assertEqual(ExamVersion.objects.get(pk=version_id).snapshot['title'], 'Committed newest definition')
        self.assertEqual(Attempt.objects.get(exam=self.exam).snapshot[0]['solution'], [0])
        self.assertEqual(ExamVersion.objects.get(pk=version_id).snapshot['questions'][0]['solution'], [0])

    def test_link_set_drift_returns_conflict_without_reversing_parent_locks(self):
        from .versioning import lock_exam_link_courses
        course = Course.objects.create(title='Concurrent course link', owner=self.owner, published=True)
        observed, attached = Event(), Event()
        def pause_after_course_locks(*args, **kwargs):
            ids = lock_exam_link_courses(*args, **kwargs)
            observed.set()
            if not attached.wait(10):
                raise AssertionError('test attach timed out')
            return ids
        def patch_links():
            try:
                client = APIClient()
                client.force_authenticate(self.owner)
                return client.patch(f'/api/exams/{self.exam.pk}/', {'courses': []}, format='json').status_code
            finally:
                connections.close_all()
        with (
            patch('training.versioning.lock_exam_link_courses', side_effect=pause_after_course_locks),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            editing = pool.submit(patch_links)
            self.assertTrue(observed.wait(10))
            with transaction.atomic():
                Course.objects.select_for_update().get(pk=course.pk)
                Exam.objects.select_for_update(no_key=True).get(pk=self.exam.pk)
                CourseAssessment.objects.create(course=course, exam=self.exam)
                audit(self.owner, 'course.assessment_linked', course.pk, {'exam': self.exam.pk})
            attached.set()
            self.assertEqual(editing.result(timeout=15), 409)
        self.assertTrue(CourseAssessment.objects.filter(course=course, exam=self.exam).exists())
