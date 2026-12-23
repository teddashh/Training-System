"""Definition copies use synthetic records and temporary media only."""
import uuid
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.apps import apps
from django.test import TestCase, override_settings
from django.utils import timezone

from . import models as m
from ._test_helpers import APIClient, set_options
from .services import audit, identity_for_user
from .versioning import capture_course_version, capture_exam_version


@override_settings(DEBUG=True)
class DuplicateTests(TestCase):
    def setUp(self):
        self.actor = m.User.objects.create_user('copy-manager', role='training_admin')
        self.owner = m.User.objects.create_user('copy-owner', role='instructor')
        self.person = m.User.objects.create_user('copy-learner')
        self.identity = identity_for_user(self.person)
        self.client = APIClient()
        self.client.force_authenticate(self.actor)
        self.now = timezone.now()
        self.files = TemporaryDirectory()
        self.addCleanup(self.files.cleanup)
        self.root = Path(self.files.name)
        setting = override_settings(MEDIA_ROOT=self.root)
        setting.enable()
        self.addCleanup(setting.disable)
        self.course = m.Course.objects.create(owner=self.owner, title='Synthetic workshop',
            description='Synthetic description', category='Synthetic category', cover='learning-skills',
            duration_minutes=47, published=True, venue='online', delivery_mode='scheduled',
            requires_approval=True, release_at=self.now-timedelta(days=1), reminders=True,
            content_timing='outside', starter_key='TW/sample', registration_key='synthetic-registration',
            blocks=[{'type': 'heading', 'text': 'Synthetic lesson'}, {'type': 'text', 'text': 'Read carefully.'}])
        self.exam = m.Exam.objects.create(owner=self.owner, title='Synthetic assessment',
            description='Synthetic instructions', style='standard', course=self.course,
            duration_minutes=17, max_attempts=3, retry_interval_minutes=45, attempt_reset_minutes=4320,
            allow_skip=False, allow_response_review=False, pass_score=83, published=True,
            audience='groups', allowed_departments=['Synthetic department'],
            starts_at=self.now+timedelta(days=1), ends_at=self.now+timedelta(days=2),
            shuffle_questions=True, shuffle_options=True, questions_per_attempt=2)
        self.exam.allowed_users.add(self.person)
        self.group = m.TrainingGroup.objects.create(name='Synthetic group', created_by=self.owner)
        self.exam.allowed_groups.add(self.group)
        self.figure = m.QuestionFigure.objects.create(sha256='a'*64, content_type='image/png', data=b'synthetic',
            width=1, height=1, size=9, created_by=self.owner)
        for position, kind in [(7, 'numeric'), (2, 'multiple'), (7, 'essay')]:
            m.Question.objects.create(exam=self.exam, description='Synthetic '+kind, type=kind,
                options=['Alpha', 'Beta'], solution=['1'], answer_tolerances=['0.1'],
                answer_matching=['exact'], figure=self.figure, figure_alt='Synthetic figure',
                figure_caption='Synthetic caption', grading_guide='Synthetic rubric', points=13, position=position)
        capture_exam_version(self.exam, self.owner, baseline=False)
        capture_course_version(self.course, self.owner, baseline=False)

    def post(self, kind, source):
        return self.client.post(f'/api/{kind}/{source.pk}/duplicate/', {}, format='json')

    def test_duplicate_option_controls_both_routes(self):
        for enabled in (False, True):
            set_options(duplicate=enabled)
            self.client.force_authenticate(self.actor)
            self.assertIs(self.client.get(f'/api/courses/{self.course.pk}/').data['can_duplicate'], enabled)
            for actor in (self.actor, self.owner, self.person, None):
                self.client.force_authenticate(actor)
                for kind, source in (('courses', self.course), ('exams', self.exam)):
                    with self.subTest(enabled=enabled, actor=actor, kind=kind):
                        response = self.post(kind, source)
                        if not enabled:
                            self.assertEqual(response.status_code, 404)
                        elif actor in (self.actor, self.owner):
                            self.assertEqual(response.status_code, 201)
                        else:
                            self.assertIn(response.status_code, (403, 404))

    def disk(self):
        return {str(p.relative_to(self.root)): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def snapshot(self):
        # Prove every pre-existing row, including links, versions and event records, stays unchanged.
        return {model: {row['pk']: row for row in model.objects.values('pk', *[
            f.attname for f in model._meta.concrete_fields if not f.primary_key])}
            for model in apps.get_app_config('training').get_models(include_auto_created=True)}

    def assert_preserved(self, before):
        for model, rows in before.items():
            for pk, row in rows.items():
                self.assertEqual(model.objects.values('pk', *[f.attname for f in model._meta.concrete_fields
                    if not f.primary_key]).get(pk=pk), row, model.__name__)

    def same_fields(self, source, target, excluded):
        # Deliberately enumerate model metadata rather than the implementation's copy lists.
        for field in source._meta.concrete_fields:
            if field.name not in excluded:
                self.assertEqual(getattr(source, field.attname), getattr(target, field.attname), field.name)

    def exam_events(self):
        batch = m.InvitationBatch.objects.create(id=uuid.uuid4(), created_by=self.owner, exam=self.exam, fingerprint='x'*64)
        general = m.GeneralInvitation.objects.create(exam=self.exam, token_hash='g'*64, created_by=self.owner)
        invitation = m.Invitation.objects.create(exam=self.exam, identity=self.identity, batch=batch,
            general=general, token_hash='i'*64, created_by=self.owner, expires_at=self.now+timedelta(days=2))
        m.AttemptBudget.objects.create(exam=self.exam, identity=self.identity, used=2, limit_override=8)
        attempt = m.Attempt.objects.create(exam=self.exam, identity=self.identity, invitation=invitation,
            exam_version=self.exam.versions.get(), number=1, status='graded', pass_score=83,
            deadline=self.now, score=20, passed=False, answers={'synthetic': [1]})
        m.AttemptReopening.objects.create(id=uuid.uuid4(), attempt=attempt, actor=self.owner, minutes=5,
            reason='Synthetic', previous_submission={}, new_deadline=self.now+timedelta(minutes=5))
        m.MarksImport.objects.create(exam=self.exam, actor=self.owner, reason='Synthetic', plan={}, expires_at=self.now)
        m.ExamPreview.objects.create(exam=self.exam, owner=self.owner, mode='unrestricted', pass_score=83,
            expires_at=self.now+timedelta(days=1))
        m.LearningAssignment.objects.create(exam=self.exam, user=self.person, created_by=self.owner)
        audit(self.owner, 'exam.updated', self.exam.pk)

    def assert_exam(self, source, target, linked=False):
        self.same_fields(source, target, {'id', 'title', 'owner', 'published', 'course', 'created_at'})
        self.assertEqual(target.title, ('Copy of '+source.title)[:200])
        self.assertEqual(target.owner, self.actor)
        self.assertFalse(target.published)
        if not linked:
            self.assertIsNone(target.course_id)
            self.assertFalse(target.assessment_links.exists())
        for field in ('allowed_users', 'allowed_groups'):
            self.assertEqual(list(getattr(source, field).values_list('pk', flat=True)),
                             list(getattr(target, field).values_list('pk', flat=True)))
        original, copied = list(source.questions.all()), list(target.questions.all())
        self.assertEqual(len(original), len(copied))
        for left, right in zip(original, copied):
            self.assertNotEqual(left.pk, right.pk)
            self.same_fields(left, right, {'id', 'exam'})
            self.assertEqual(right.figure_id, self.figure.pk)
        for model in (m.Attempt, m.AttemptBudget, m.Invitation, m.InvitationBatch, m.GeneralInvitation,
                      m.LearningAssignment, m.ExamPreview, m.MarksImport, m.ReminderBatch):
            self.assertFalse(model.objects.filter(exam=target).exists(), model.__name__)
        self.assertEqual(target.versions.count(), 1)
        version = target.versions.get()
        self.assertEqual((version.number, version.actor, version.baseline), (1, self.actor, False))
        self.assertEqual(len(version.snapshot['questions']), 3)
        event = m.AuditEvent.objects.get(action='exam.duplicated', target=str(target.pk))
        self.assertEqual(event.detail, {'source': source.pk, 'copy': target.pk})

    def test_exam_definition_and_exclusions_source_unchanged_and_independent(self):
        self.exam_events()
        before = self.snapshot()
        response = self.post('exams', self.exam)
        self.assertEqual(response.status_code, 201, response.data)
        target = m.Exam.objects.get(pk=response.data['id'])
        self.assert_exam(self.exam, target)
        self.assertEqual(response.data['current_version'], 1)
        self.assertEqual(response.data['courses'], [])
        self.assertEqual(len(response.data['questions']), 3)
        self.assert_preserved(before)
        self.exam.questions.first().delete()
        self.exam.allowed_users.clear()
        self.assertEqual(target.questions.count(), 3)
        self.assertEqual(target.allowed_users.count(), 1)
        target.questions.all().delete()
        self.assertEqual(self.exam.questions.count(), 2)

    def test_title_is_cut_at_model_limit(self):
        for kind, source in [('exams', self.exam), ('courses', self.course)]:
            source.title = '界'*200
            source.save()
            response = self.post(kind, source)
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data['title'], 'Copy of '+'界'*192)

    def course_events(self):
        session = m.CourseSession.objects.create(course=self.course, title='Synthetic session',
            starts_at=self.now+timedelta(days=1), ends_at=self.now+timedelta(days=2))
        m.Enrollment.objects.create(course=self.course, user=self.person, session=session, attendance='present', progress=50)
        m.LearningAssignment.objects.create(course=self.course, user=self.person, created_by=self.owner)
        link = m.TrainingLink.objects.create(course=self.course, token_hash='t'*64,
            created_by=self.owner, expires_at=self.now+timedelta(days=1))
        m.TrainingLinkVisitor.objects.create(link=link, identity=self.identity, email='synthetic@example.test')
        m.ReminderBatch.objects.create(session=session, exam=self.exam, kind='synthetic', event_at=self.now,
            scheduled_at=self.now, key='synthetic-reminder')
        m.TrainingRequest.objects.create(owner=self.owner, request_id=uuid.uuid4(), response={'course': self.course.pk})

    def media(self):
        material = m.CourseMaterial.objects.create(course=self.course, title='Synthetic reference', position=4,
            file_key='synthetic.pdf', filename='synthetic.pdf', size=13, access='view', timing='after', created_by=self.owner)
        path = self.root/'materials'/material.file_key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'%PDF-synthetic')
        m.CourseMaterial.objects.create(course=self.course, title='Synthetic link', position=9,
            url='https://example.test/reference', timing='before', access='download', created_by=self.owner)
        for source in (False, True):
            package = m.ScormPackage.objects.create(course=self.course, version='1.2', launch_path='nested/index.html',
                title='Synthetic package', has_source=source)
            path = self.root/'packages'/str(package.pk)/'nested'/'index.html'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'<p>Synthetic lesson</p>')
            if source:
                path = self.root/'sources'/(str(package.pk)+'.zip')
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b'synthetic studio source')
            m.ScormState.objects.create(package=package, user=self.person, cmi={'synthetic': 'state'})
        return material

    def test_course_definition_materials_packages_links_and_exclusions(self):
        self.exam_events()
        self.course_events()
        self.media()
        second = m.Exam.objects.create(owner=self.owner, title='Second synthetic quiz', audience='course')
        other_course = m.Course.objects.create(owner=self.owner, title='Other synthetic course')
        m.CourseAssessment.objects.create(course=other_course, exam=self.exam)
        m.CourseAssessment.objects.create(course=self.course, exam=second, release='after_session', allow_before_session_end=False)
        m.CourseAssessment.objects.filter(course=self.course, exam=self.exam).update(release='after_session', allow_before_session_end=True)
        before, files = self.snapshot(), self.disk()
        response = self.post('courses', self.course)
        self.assertEqual(response.status_code, 201, response.data)
        target = m.Course.objects.get(pk=response.data['id'])
        self.same_fields(self.course, target, {'id', 'title', 'owner', 'published', 'registration_key', 'starter_key', 'created_at'})
        self.assertEqual(target.title, 'Copy of '+self.course.title)
        self.assertEqual(target.owner, self.actor)
        self.assertFalse(target.published)
        self.assertIsNone(target.registration_key)
        self.assertIsNone(target.starter_key)
        for relation in ('sessions', 'enrollments', 'training_links'):
            self.assertFalse(getattr(target, relation).exists())
        self.assertFalse(m.LearningAssignment.objects.filter(course=target).exists())
        self.assertEqual(target.materials.count(), self.course.materials.count())
        self.assertEqual(target.packages.count(), 2)
        for left, right in zip(self.course.materials.all(), target.materials.all()):
            self.same_fields(left, right, {'id', 'course', 'file_key', 'created_by', 'created_at'})
            self.assertEqual(right.created_by, self.actor)
            if left.file_key:
                self.assertNotEqual(left.file_key, right.file_key)
                a, b = self.root/'materials'/left.file_key, self.root/'materials'/right.file_key
                self.assertEqual(a.read_bytes(), b.read_bytes())
                self.assertNotEqual(a.stat().st_ino, b.stat().st_ino)
        for left, right in zip(self.course.packages.order_by('created_at', 'id'), target.packages.order_by('created_at', 'id')):
            self.same_fields(left, right, {'id', 'course', 'created_at'})
            a, b = (self.root/'packages'/str(p.pk)/'nested'/'index.html' for p in (left, right))
            self.assertEqual(a.read_bytes(), b.read_bytes())
            self.assertNotEqual(a.stat().st_ino, b.stat().st_ino)
            self.assertFalse(m.ScormState.objects.filter(package=right).exists())
            if left.has_source:
                a, b = (self.root/'sources'/(str(p.pk)+'.zip') for p in (left, right))
                self.assertEqual(a.read_bytes(), b.read_bytes())
                self.assertNotEqual(a.stat().st_ino, b.stat().st_ino)
        original, copied = list(self.course.assessment_links.all()), list(target.assessment_links.all())
        self.assertEqual(len(copied), 2)
        for left, right in zip(original, copied):
            self.same_fields(left, right, {'id', 'course', 'exam', 'created_by', 'created_at'})
            self.assertNotEqual(left.exam_id, right.exam_id)
            self.assertEqual(right.exam.course_id, target.pk)
            self.assertEqual(right.exam.assessment_links.count(), 1)
        self.assert_exam(self.exam, copied[0].exam, linked=True)
        self.assertEqual(response.data['copied_exams'], [{'id': link.exam_id, 'title': link.exam.title} for link in copied])
        self.assertEqual([a['id'] for a in response.data['assessments']], [link.exam_id for link in copied])
        self.assertEqual(target.versions.count(), 1)
        version = target.versions.get()
        self.assertEqual((version.number, version.baseline, version.actor), (1, False, self.actor))
        self.assertEqual(len(version.snapshot['materials']), 2)
        self.assertEqual(len(version.snapshot['assessments']), 2)
        event = m.AuditEvent.objects.get(action='course.duplicated', target=str(target.pk))
        self.assertEqual(event.detail, {'source': self.course.pk, 'copy': target.pk})
        self.assert_preserved(before)
        for path, content in files.items():
            self.assertEqual((self.root/path).read_bytes(), content)

    def test_material_deletion_is_independent_in_both_directions(self):
        for delete_source in (True, False):
            with self.subTest(delete_source=delete_source):
                original = self.media()
                response = self.post('courses', self.course)
                target = m.Course.objects.get(pk=response.data['id'])
                copied = target.materials.get(filename=original.filename)
                removed, kept = (original, copied) if delete_source else (copied, original)
                with self.captureOnCommitCallbacks(execute=True):
                    response = self.client.delete(f'/api/courses/{removed.course_id}/materials/{removed.pk}/')
                self.assertEqual(response.status_code, 204, response.data)
                self.assertFalse((self.root/'materials'/removed.file_key).exists())
                self.assertEqual((self.root/'materials'/kept.file_key).read_bytes(), b'%PDF-synthetic')
                # Reset fixtures for the reverse direction.
                self.course.materials.all().delete()

    def test_course_refuses_uneditable_linked_exam_before_creating_anything(self):
        self.media()
        self.actor.role = 'course_creator'
        self.actor.save()
        self.course.owner = self.actor
        self.course.save()
        before, files = self.snapshot(), self.disk()
        response = self.post('courses', self.course)
        self.assertEqual(response.status_code, 403)
        self.assertIn('every linked exam', str(response.data))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)
        data = self.client.get(f'/api/courses/{self.course.pk}/').data
        self.assertTrue(data['can_manage'])
        self.assertFalse(data['can_duplicate'])

    def test_failure_after_files_and_first_exam_rolls_back_rows_and_files(self):
        self.media()
        second = m.Exam.objects.create(owner=self.owner, title='Synthetic second')
        m.CourseAssessment.objects.create(course=self.course, exam=second)
        from .duplication import duplicate_exam
        count = 0
        def fail(*args, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError('Synthetic failure')
            return duplicate_exam(*args, **kwargs)
        before, files = self.snapshot(), self.disk()
        with (
            patch('training.duplication.duplicate_exam', side_effect=fail),
            self.assertRaisesMessage(RuntimeError, 'Synthetic failure'),
        ):
            self.post('courses', self.course)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)

    def test_partial_file_and_serialization_failures_clean_up(self):
        self.media()
        before, files = self.snapshot(), self.disk()
        def partial(source, destination, *args, **kwargs):
            Path(destination).write_bytes(b'partial')
            raise OSError('Synthetic disk failure')
        with patch('training.duplication.shutil.copyfile', side_effect=partial):
            response = self.post('courses', self.course)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)
        with (
            patch('training.serializers.CourseSerializer.to_representation', side_effect=RuntimeError('Synthetic response failure')),
            self.assertRaises(RuntimeError),
        ):
            self.post('courses', self.course)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)

    def test_permission_codes_match_edit_visibility_and_creation_capability(self):
        self.exam.audience = 'all'
        self.exam.save()
        for role, own, expected in [('learner', False, 403), ('course_creator', True, 403),
                ('instructor', False, 403), ('instructor', True, 201), ('training_scheduler', True, 201),
                ('exam_admin', False, 201), ('training_admin', False, 201), ('admin', False, 201)]:
            with self.subTest(role=role, own=own):
                self.actor.role = role
                self.actor.save()
                self.exam.owner = self.actor if own else self.owner
                self.exam.save()
                self.assertEqual(self.post('exams', self.exam).status_code, expected)
        self.actor.role = 'instructor'
        self.actor.save()
        self.exam.owner = self.owner
        self.exam.published = False
        self.exam.save()
        self.assertEqual(self.post('exams', self.exam).status_code, 404)
        self.client.force_authenticate(user=None)
        self.assertEqual(self.post('exams', self.exam).status_code, 403)
        self.assertEqual(self.post('courses', self.course).status_code, 403)

    def test_course_without_exams_can_be_copied_by_course_creator(self):
        self.actor.role = 'course_creator'
        self.actor.save()
        self.course.owner = self.actor
        self.course.assessment_links.all().delete()
        self.course.save()
        response = self.post('courses', self.course)
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['copied_exams'], [])
        self.assertTrue(response.data['can_duplicate'])

    def test_course_permission_matrix_matches_edit_and_linked_exam_rights(self):
        for role, course_owned, exam_owned, expected in [
            ('learner', True, True, 403), ('course_creator', True, True, 403),
            ('exam_admin', False, True, 403), ('instructor', False, True, 403),
            ('instructor', True, False, 403), ('instructor', True, True, 201),
            ('training_scheduler', True, True, 201), ('training_admin', False, False, 201),
        ]:
            with self.subTest(role=role, course_owned=course_owned, exam_owned=exam_owned):
                self.actor.role = role
                self.actor.save()
                self.course.owner = self.actor if course_owned else self.owner
                self.course.save()
                self.exam.owner = self.actor if exam_owned else self.owner
                self.exam.save()
                before = self.snapshot()
                response = self.post('courses', self.course)
                self.assertEqual(response.status_code, expected, response.data)
                if expected != 201:
                    self.assertEqual(self.snapshot(), before)
        self.course.owner = self.owner
        self.course.published = False
        self.course.save()
        self.actor.role = 'course_creator'
        self.actor.save()
        self.assertEqual(self.post('courses', self.course).status_code, 404)

    def test_source_and_copy_can_each_be_deleted_without_changing_the_other(self):
        for delete_source in (False, True):
            response = self.post('courses', self.course)
            target = m.Course.objects.get(pk=response.data['id'])
            exam_copy = target.assessments.get()
            if not delete_source:
                target.delete()
                exam_copy.delete()
                self.assertEqual(self.course.assessments.get().pk, self.exam.pk)
                self.assertEqual(self.exam.questions.count(), 3)
            else:
                self.course.delete()
                self.exam.delete()
                target.refresh_from_db()
                self.assertEqual(target.assessments.get().pk, exam_copy.pk)
                self.assertEqual(exam_copy.questions.count(), 3)

    def test_partial_scorm_copy_and_missing_studio_source_roll_back(self):
        self.media()
        before, files = self.snapshot(), self.disk()
        def partial_tree(source, destination, *args, **kwargs):
            destination.mkdir(parents=True)
            (destination/'partial.html').write_bytes(b'partial')
            raise OSError('Synthetic package failure')
        with patch('training.duplication.shutil.copytree', side_effect=partial_tree):
            self.assertEqual(self.post('courses', self.course).status_code, 400)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)
        package = self.course.packages.get(has_source=True)
        (self.root/'sources'/(str(package.pk)+'.zip')).unlink()
        files = self.disk()
        self.assertEqual(self.post('courses', self.course).status_code, 400)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.disk(), files)

    def test_every_model_field_has_a_copy_decision(self):
        # A field added to one of these models later must be given a decision here and in duplication.py.
        from . import duplication as d
        decided = {
            m.Course: (d.COURSE_FIELDS, 'id title owner published registration_key starter_key grade_policy grade_revision teaching_revision created_at'),
            m.CourseMaterial: (d.MATERIAL_FIELDS, 'id course file_key created_by created_at'),
            m.ScormPackage: (d.PACKAGE_FIELDS, 'id course created_at'),
            m.Exam: (d.EXAM_FIELDS, 'id title owner published course created_at'),
            m.Question: (d.QUESTION_FIELDS, 'id exam'),
            m.CourseAssessment: (['release', 'allow_before_session_end'], 'id course exam created_by created_at'),
        }
        for model, (copied, replaced) in decided.items():
            names = {field.name for field in model._meta.concrete_fields}
            copied = {model._meta.get_field(name).name for name in copied}
            self.assertEqual(names, copied | set(replaced.split()), model.__name__)
            self.assertFalse(copied & set(replaced.split()), model.__name__)
        many = {m.Exam: {'courses', 'allowed_users', 'allowed_groups'}, m.Course: set()}
        for model, expected in many.items():
            self.assertEqual({field.name for field in model._meta.many_to_many}, expected, model.__name__)
