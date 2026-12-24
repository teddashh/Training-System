import csv
import io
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
    ScormPackage,
    ScormState,
    User,
)
from .services import identity_for_user


class GradebookTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('organizer', role='instructor')
        self.learner = User.objects.create_user('student', display_name='=Unsafe')
        self.other = User.objects.create_user('other')
        self.teacher = APIClient()
        self.teacher.force_authenticate(self.owner)
        self.client = APIClient()
        self.client.force_authenticate(self.learner)
        self.course = Course.objects.create(owner=self.owner, published=True, title='Safety', blocks=[
            {'type': 'heading', 'text': 'First'}, {'type': 'text', 'text': 'Conditions'},
            {'type': 'heading', 'text': 'Next'}, {'type': 'text', 'text': 'Report'},
        ])
        self.exam = Exam.objects.create(owner=self.owner, title='Quiz', published=True)
        self.link = CourseAssessment.objects.create(course=self.course, exam=self.exam)
        self.row = Enrollment.objects.create(user=self.learner, course=self.course, progress=50)
        self.url = f'/api/courses/{self.course.pk}/'
        self.grades = self.url + 'grades/'
        self.policy = {
            'name': 'Skill band', 'visible': False, 'course_weight': 40,
            'exams': [{'id': self.exam.pk, 'weight': 60}],
            'ranges': [{'label': 'Developing', 'minimum': 0}, {'label': 'Qualified', 'minimum': 71}],
        }

    def save(self, policy, revision=0):
        return self.teacher.post(self.grades, {'revision': revision, 'policy': policy}, format='json')

    def attempt(self, number, score, status='graded'):
        return Attempt.objects.create(identity=identity_for_user(self.learner), number=number, exam=self.exam,
                                      deadline=timezone.now()+timedelta(days=1), pass_score=75, score=score, status=status)

    def test_hidden_policy_never_leaks_and_boundary_uses_best_graded_score(self):
        self.attempt(1, 85)
        self.attempt(2, 65)
        self.attempt(3, 100, 'pending_review')
        saved = self.save(self.policy)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.data['policy']['ranges'][0]['minimum'], 71)
        self.assertEqual(saved.data['rows'][0]['score'], 71)
        self.assertEqual(saved.data['rows'][0]['grade'], 'Qualified')
        self.assertEqual(self.save(None).status_code, 409)
        hidden = self.client.get(self.grades + '?mine=1').data
        self.assertIsNone(hidden['policy'])
        self.assertIsNone(hidden['rows'][0]['score'])
        self.assertNotIn('Qualified', str(hidden))
        self.assertFalse(hidden['rows'][0]['scores'])
        self.assertEqual(self.save(dict(self.policy, visible=True), 1).status_code, 200)
        shown = self.client.get(self.grades + '?mine=1').data
        self.assertEqual(shown['rows'][0]['grade'], 'Qualified')
        self.assertNotIn('grade_policy', self.client.get(self.url).data)
        self.assertEqual(self.save(None, 2).status_code, 200)
        self.assertIsNone(self.client.get(self.grades + '?mine=1').data['policy'])

    def test_missing_results_detached_or_unpublished_exam_cannot_yield_a_grade(self):
        self.assertEqual(self.save(dict(self.policy, visible=True)).status_code, 200)
        self.assertIsNone(self.teacher.get(self.grades).data['rows'][0]['score'])
        self.attempt(1, 90)
        self.exam.published = False
        self.exam.save()
        self.assertIsNone(self.client.get(self.grades + '?mine=1').data['policy'])
        self.link.delete()
        report = self.teacher.get(self.grades).data
        self.assertTrue(report['stale'])
        self.assertIsNone(report['rows'][0]['grade'])
        self.assertNotIn('Quiz', str(report))

    def test_first_personal_grade_report_uses_ended_session_for_required_exam_visibility(self):
        self.course.venue = 'onsite'
        self.course.delivery_mode = 'scheduled'
        self.course.grade_policy = dict(self.policy, visible=True)
        self.course.save()
        self.exam.audience = 'course'
        self.exam.save()
        self.link.release = 'required'
        self.link.save()
        ended = timezone.now() - timedelta(minutes=1)
        session = CourseSession.objects.create(course=self.course, title='Lab',
                                               starts_at=ended - timedelta(hours=1), ends_at=ended)
        self.row.session = session
        self.row.progress = 0
        self.row.save()
        other = Enrollment.objects.create(course=self.course, user=self.other, session=session)

        self.assertEqual(self.client.get(self.grades).status_code, 403)
        self.assertFalse(self.course.enrollments.filter(completed_at__isnull=False).exists())
        first = self.client.get(self.grades + '?mine=1').data
        self.assertEqual(first['rows'][0]['qualification'], 'exam')
        self.assertEqual(first['rows'][0]['completed_at'], ended.isoformat())
        self.assertEqual(first['policy'], self.course.grade_policy)
        self.assertEqual([item['id'] for item in first['exams']], [self.exam.pk])
        self.assertEqual(self.client.get(self.grades + '?mine=1').data, first)
        other.refresh_from_db()
        self.assertIsNone(other.completed_at)
        other.attendance = 'absent'
        other.save()
        self.client.force_authenticate(self.other)
        absent = self.client.get(self.grades + '?mine=1').data
        self.assertEqual(absent['rows'][0]['qualification'], 'study')
        self.assertIsNone(absent['policy'])
        self.assertEqual(absent['exams'], [])
        other.attendance = ''
        unrelated = Course.objects.create(owner=self.owner, title='Other workshop', published=True,
                                          delivery_mode='scheduled', venue='onsite')
        other.session = CourseSession.objects.create(course=unrelated, title='Lab', starts_at=session.starts_at,
                                                     ends_at=ended)
        other.save()
        mismatch = self.client.get(self.grades + '?mine=1').data
        self.assertIsNone(mismatch['rows'][0]['completed_at'])
        self.assertEqual(mismatch['exams'], [])

    def test_reject_invalid_scale_weight_and_foreign_links(self):
        for extra in [
            {'name': '   '}, {'course_weight': 39}, {'course_weight': 101},
            {'ranges': [{'label': 'A', 'minimum': 70}]},
            {'ranges': [{'label': 'A', 'minimum': 0}, {'label': 'a', 'minimum': 10}]},
            {'ranges': [{'label': 'Fail', 'minimum': 0}, {'label': 'Pass', 'minimum': 0}]},
            {'exams': [{'id': 1234, 'weight': 60}]},
            {'exams': [{'id': self.exam.pk, 'weight': 30}]*2},
        ]:
            self.assertEqual(self.save({**self.policy, **extra}).status_code, 400, extra)

    def test_role_and_report_boundaries_are_checked_per_exam(self):
        self.assertEqual(self.client.get(self.grades).status_code, 403)
        self.assertEqual(self.client.get(self.grades + '?mine=1&csv=1').status_code, 403)
        self.assertEqual(self.client.post(self.grades, {}, format='json').status_code, 403)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(self.grades + '?mine=1').status_code, 403)
        self.exam.owner = self.other
        self.exam.save()
        self.assertEqual(self.teacher.get(self.grades).status_code, 403)
        self.assertEqual(self.teacher.get(self.grades + '?csv=1').status_code, 403)
        self.assertEqual(self.save(self.policy).status_code, 403)

    def test_native_module_progress_is_idempotent_and_old_completion_contract_still_works(self):
        response = self.client.post(self.url+'content/')
        modules = response.data['modules']
        self.assertEqual([m['title'] for m in modules], ['First', 'Next'])
        url = self.url + 'complete/'
        self.assertEqual(self.client.post(url, {'module':'missing'}, format='json').status_code, 400)
        for _ in range(2):
            result = self.client.post(url, {'module':modules[0]['id']}, format='json')
            self.assertEqual(result.data['progress'], 50)
        own = self.client.get(self.grades + '?mine=1').data['rows'][0]
        self.assertTrue(own['modules'][0]['completed'])
        self.assertFalse(own['modules'][1]['completed'])
        self.assertEqual(self.client.post(url).data, {'progress': 100})
        self.row.refresh_from_db()
        self.assertEqual(len(self.row.completed_modules), 2)
        self.assertIsNotNone(self.row.completed_at)
        self.row.status = 'removed'
        self.row.save()
        self.assertEqual(self.client.post(url, {'module':modules[1]['id']}, format='json').status_code, 403)
        self.assertEqual(self.client.get(self.grades + '?mine=1').status_code, 403)

    def test_csv_neutralizes_names_excludes_unapproved_rows_and_limits_queries(self):
        self.assertEqual(self.save(self.policy).status_code, 200)
        Enrollment.objects.create(course=self.course, user=self.other, status='pending')
        self.attempt(1, 85)
        with CaptureQueriesContext(connection) as first:
            export = self.teacher.get(self.grades+'?csv=1')
        rows = list(csv.DictReader(io.StringIO(export.content.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['person'], "'=Unsafe")
        self.assertEqual(rows[0]['grade'], 'Qualified')
        self.assertIn('First', rows[0]['modules'])
        for index in range(5):
            Enrollment.objects.create(course=self.course, user=User.objects.create_user('person'+str(index)))
        with CaptureQueriesContext(connection) as many:
            self.teacher.get(self.grades+'?csv=1')
        self.assertLessEqual(len(many), len(first)+1)

    def test_scorm_objectives_are_whitelisted_and_unknown_progress_is_not_zero(self):
        package = ScormPackage.objects.create(course=self.course, title='Package', version='2004', launch_path='index.html')
        ScormState.objects.create(package=package, user=self.learner, cmi={
            'cmi.objectives.0.completion_status':'completed', 'cmi.objectives.1.completion_status':'incomplete',
            'cmi.suspend_data':'private', 'cmi.objectives.0.description':'private'})
        self.row.progress_known = False
        self.row.save()
        self.assertEqual(self.save({**self.policy, 'exams': [], 'course_weight':100}).status_code, 200)
        row = self.teacher.get(self.grades).data['rows'][0]
        self.assertIsNone(row['progress'])
        self.assertIsNone(row['score'])
        self.assertNotIn('private', str(row))
        self.assertEqual([item['completed'] for item in row['modules']], [True, False])

    def test_copy_remaps_exam_ids_keeps_grades_private_and_starts_a_new_revision(self):
        from .duplication import duplicate_course
        self.assertEqual(self.save({**self.policy, 'visible': True}).status_code, 200)
        self.course.refresh_from_db()
        copy, quizzes = duplicate_course(self.course, {self.exam.pk: self.exam}, self.owner, [])
        self.assertEqual(copy.grade_revision, 0)
        self.assertFalse(copy.grade_policy['visible'])
        self.assertEqual(copy.grade_policy['exams'], [{'id': quizzes[0]['id'], 'weight':60}])
        self.assertNotEqual(quizzes[0]['id'], self.exam.pk)
        self.assertEqual(copy.versions.get().snapshot['grade_policy'], copy.grade_policy)

    def test_multi_activity_modules_follow_manifest_order_and_keep_unstarted_units(self):
        package = ScormPackage.objects.create(course=self.course, title='Package', version='2004', launch_path='a.html',
            manifest={'activities':[{'id':key, 'title':label} for key,label in [('c','Briefing'),('a','Walkthrough'),('b','Lab')]]})
        for user, activity, progress in [(self.learner,'a',20), (self.other,'b',100), (self.learner,'c',100)]:
            ScormState.objects.create(user=user, package=package, activity=activity, progress=progress,
                                      cmi={'cmi.suspend_data':'private', 'cmi.interactions.0.learner_response':'secret'})
        items = self.teacher.get(self.grades).data['rows'][0]['modules']
        self.assertEqual([(m['title'], m['completed']) for m in items],
                         [('Briefing',True), ('Walkthrough',False), ('Lab',False)])
        self.assertEqual(self.client.get(self.grades+'?mine=1').data['rows'][0]['modules'], items)
        csv = self.teacher.get(self.grades+'?csv=1').content.decode()
        self.assertIn('Walkthrough', csv)
        self.assertNotIn('private', csv)
        self.assertNotIn('secret', csv)

    def test_qualification_is_separate_from_grade_and_needs_every_current_pass(self):
        def status():
            return self.client.get(self.grades + '?mine=1').data['rows'][0]['qualification']

        self.assertIsNone(status())
        self.link.release = 'required'
        self.link.save()
        self.assertEqual(status(), 'study')
        prior = self.attempt(1, 100)
        prior.passed = True
        prior.save()
        self.row.completed_at = timezone.now()
        self.row.save()
        self.assertEqual(status(), 'exam')
        review = self.attempt(2, None, 'pending_review')
        self.assertEqual(status(), 'review')
        review.status, review.score, review.passed = 'graded', 65, False
        review.save()
        self.assertEqual(status(), 'retake')
        review.passed, review.score = True, 90
        review.save()
        self.assertEqual(status(), 'qualified')
        self.assertEqual(self.teacher.get(self.grades).data['rows'][0]['qualification'], 'qualified')
        csv_data = self.teacher.get(self.grades + '?csv=1').content.decode('utf-8-sig')
        header, data = list(csv.reader(io.StringIO(csv_data)))
        self.assertEqual((header[-1], data[-1]), ('qualification', 'qualified'))
        extra = Exam.objects.create(owner=self.owner, title='Extra')
        CourseAssessment.objects.create(course=self.course, exam=extra, release='required')
        self.assertEqual(status(), 'qualified')
        extra.published = True
        extra.save()
        self.assertEqual(status(), 'exam')
        review.passed = False
        review.save()
        self.assertEqual(status(), 'retake')

    def test_course_assignment_and_transcript_use_the_same_qualification(self):
        self.link.release = 'required'
        self.link.save()
        self.row.progress = 100
        self.row.completed_at = timezone.now()
        self.row.save()
        LearningAssignment.objects.create(course=self.course, user=self.learner, created_by=self.owner,
                                          due_at=timezone.now() - timedelta(hours=1))

        def evidence(expected, status):
            record = self.client.get(f'/api/learning/records/{self.learner.pk}/').data['courses'][0]
            self.assertEqual(record['qualification'], expected)
            self.assertIsNotNone(record['completed_at'])
            assignment = self.client.get('/api/assignments/').data[0]
            self.assertEqual((assignment['qualification'], assignment['status']), (expected, status))
            self.assertEqual(assignment['overdue'], expected != 'qualified')
            self.assertEqual(bool(assignment['completed_at']), expected == 'qualified')
            return assignment

        evidence('exam', 'in_progress')
        first = self.attempt(1, None, 'pending_review')
        evidence('review', 'pending_review')
        first.status, first.passed, first.score = 'graded', False, 10
        first.save()
        evidence('retake', 'in_progress')
        final = self.attempt(2, 90)
        final.passed, final.graded_at = True, timezone.now()
        final.save()
        self.assertEqual(evidence('qualified', 'completed')['completed_at'], final.graded_at)
        response = self.teacher.get('/api/assignments/export/')
        row = next(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(row['qualification'], 'qualified')
