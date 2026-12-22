import csv
import io
import re
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import path
from django.utils import timezone
from rest_framework.test import APIClient

from ._test_helpers import set_options
from .exam_exports import (
    PASSED_COLUMNS,
    REPORT_COLUMNS,
    collect_passed_summary,
    export_exams,
    person_email,
)
from .models import Attempt, Exam, ExamVersion, Identity, Invitation, User

urlpatterns = [path('api/exam-exports/', export_exams)]


@override_settings(ROOT_URLCONF=__name__, DEBUG=True)
class ExamExportTests(TestCase):
    def setUp(self):
        set_options(as400_results=True)
        self.owner = User.objects.create_user('export-owner', role='instructor')
        self.admin = User.objects.create_user('export-admin', role='admin')
        self.learner = User.objects.create_user('export-learner', employee_id='000123', department='Safety', email='learner@example.test')
        self.identity = Identity.objects.create(user=self.learner, label='Synthetic learner', key='SECRET-CAPABILITY-NEVER-EXPORT')
        self.exam = Exam.objects.create(owner=self.owner, title='Synthetic exam', published=False)
        self.empty = Exam.objects.create(owner=self.owner, title='No attempts yet')
        self.hidden = Exam.objects.create(owner=self.admin, title='Other owner exam')
        self.client = APIClient();self.client.force_authenticate(self.owner)

    def attempt(self, **kwargs):
        values = {'exam': self.exam, 'identity': self.identity, 'number': 1, 'status': 'graded', 'pass_score': 70,
            'deadline': timezone.now()-timedelta(hours=1), 'submitted_at': timezone.now(), 'graded_at': timezone.now(),
            'score': 80, 'passed': True, 'snapshot': [{'solution':'SECRET-ANSWER'}], 'answers': {'1':'SECRET-RESPONSE'}}
        values.update(kwargs)
        return Attempt.objects.create(**values)

    def guest_attempt(self, email, label, **kwargs):
        identity=Identity.objects.create(label=label, key='guest-'+str(Identity.objects.count()))
        invitation=Invitation.objects.create(exam=self.exam, identity=identity,
            verification_email=email, token_hash='synthetic-'+str(identity.pk), created_by=self.owner,
            expires_at=timezone.now()+timedelta(days=1))
        return self.attempt(identity=identity, invitation=invitation, **kwargs)

    def export(self, query='format=ibmi'):
        return self.client.get('/api/exam-exports/?'+query)

    def rows(self, response=None):
        response = response if response is not None else self.export()
        self.assertEqual(response.status_code, 200, getattr(response,'data',''))
        return list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'),newline='')))

    def test_seven_columns_replace_zip_and_preserve_keys(self):
        self.attempt();response=self.export();rows=self.rows(response)
        self.assertEqual(list(rows[0]),list(PASSED_COLUMNS))
        self.assertEqual(rows[0]['Employee ID'],'000123');self.assertEqual(rows[0]['Passed'],'True')
        self.assertEqual(rows[0]['Employee e-mail'],'learner@example.test')
        self.assertIn('text/csv',response['Content-Type']);self.assertIn('all-exams-passed-as400.csv',response['Content-Disposition'])
        self.assertEqual(response['X-Export-Row-Count'],'1');self.assertNotIn(b'SECRET-',response.content)
        self.assertFalse(response.content.startswith((b'PK',b'\xef\xbb\xbf')))

    def test_disabled_as400_format_refused_and_csv_available(self):
        set_options(as400_results=False)
        response = self.export()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['format'][0].code, 'invalid_choice')
        self.assertEqual(self.export('format=csv').status_code, 200)

    @override_settings(ENVIRONMENT_LABEL='Testing')
    def test_enabled_as400_download_available_in_labeled_environment(self):
        self.assertEqual(self.export().status_code, 200)

    def test_single_all_and_result_permissions(self):
        self.attempt();self.attempt(exam=self.hidden);self.attempt(exam=self.empty)
        self.assertEqual(len(self.rows()),2)
        single=self.export(f'format=ibmi&exam={self.exam.pk}')
        self.assertEqual(len(self.rows(single)),1);self.assertIn(f'exam-{self.exam.pk}-passed-as400.csv',single['Content-Disposition'])
        for format in ('csv','ibmi'):
            self.assertEqual(self.export(f'format={format}&exam={self.hidden.pk}').status_code,404)
            self.assertEqual(self.export(f'format={format}&exam=999999').status_code,404)
        for role in ('learner','course_creator','training_scheduler','unknown'):
            self.owner.role=role
            for format in ('csv','ibmi'):self.assertEqual(self.export('format='+format).status_code,403)
        self.client.force_authenticate(self.admin);self.assertEqual(len(self.rows()),3)

    def test_unauthenticated_inactive_and_staff_without_results_denied(self):
        self.client.force_authenticate(None);self.assertIn(self.export().status_code,(401,403))
        self.owner.is_active=False;self.client.force_authenticate(self.owner);self.assertEqual(self.export().status_code,403)
        self.owner.is_active=True;self.owner.role='learner';self.owner.is_staff=True;self.owner.is_superuser=True
        self.assertEqual(self.export().status_code,403)

    def test_only_current_graded_submitted_passes_and_header_only_empty(self):
        self.attempt(passed=False)
        self.attempt(number=2,status='pending_review',passed=True)
        self.attempt(number=3,status='in_progress',passed=True,reopen_count=1)
        self.attempt(number=4,submitted_at=None)
        self.attempt(number=5,passed=None)
        response=self.export();self.assertEqual(self.rows(response),[])
        self.assertEqual(list(csv.reader(io.StringIO(response.content.decode()))),[list(PASSED_COLUMNS)])
        self.assertEqual(response['X-Export-Row-Count'],'0')

    def test_latest_pass_per_employee_per_exam_not_latest_failed_attempt(self):
        now=timezone.now()
        self.attempt(submitted_at=now-timedelta(days=2))
        self.attempt(number=2,submitted_at=now-timedelta(days=1))
        self.attempt(number=3,passed=False,submitted_at=now)
        self.attempt(exam=self.empty)
        self.assertEqual(len(self.rows()),2)
        self.assertEqual(len(self.rows(self.export('format=csv'))),4)
        Attempt.objects.filter(exam=self.exam,passed=True).update(passed=False)
        self.assertEqual([r['Exam ID'] for r in self.rows()],[self.empty.record_id])

    def test_email_fallback_deduplicates_case_and_chooses_latest_label(self):
        self.learner.employee_id=None;self.learner.save();self.attempt(submitted_at=timezone.now()-timedelta(days=1))
        self.guest_attempt('LEARNER@example.test','Latest synthetic label')
        rows=self.rows();self.assertEqual(len(rows),1);self.assertEqual(rows[0]['Participant'],'Latest synthetic label')
        self.assertEqual(rows[0]['Employee ID'],'');self.assertEqual(rows[0]['Employee e-mail'],'LEARNER@example.test')

    def test_missing_invalid_and_overlapping_identity_fail_without_partial_download(self):
        self.attempt()
        for employee_id,email in ((None,''),(' 123','valid@example.test')):
            self.learner.employee_id=employee_id;self.learner.email=email;self.learner.save()
            response=self.export();self.assertEqual(response.status_code,400)
            self.assertNotIn('Content-Disposition',response);self.assertNotIn('SECRET-',str(response.data))
            self.assertEqual(len(self.rows(self.export('format=csv'))),1)
        self.learner.employee_id='000123';self.learner.email='same@example.test';self.learner.save()
        self.guest_attempt('SAME@example.test','Synthetic fallback')
        self.assertEqual(self.export().status_code,400)

    def test_latest_tie_conflict_requires_review(self):
        self.learner.employee_id=None;self.learner.save();now=timezone.now();self.attempt(submitted_at=now)
        self.guest_attempt(self.learner.email,'Different synthetic label',submitted_at=now)
        self.assertEqual(self.export().status_code,400)

    def test_guest_uses_only_bound_matching_invitation_email(self):
        identity=Identity.objects.create(key='SECRET-GUEST',label='Synthetic guest')
        invitation=Invitation.objects.create(exam=self.exam,identity=identity,token_hash='SECRET-TOKEN',
            verification_email='guest@example.test',created_by=self.owner,expires_at=timezone.now()+timedelta(days=1))
        a=self.attempt(identity=identity,invitation=invitation)
        self.assertEqual(self.rows()[0]['Employee e-mail'],'guest@example.test')
        self.assertNotIn(b'SECRET-',self.export().content)
        a.invitation=None;a.save(update_fields=['invitation']);self.assertEqual(self.export().status_code,400)
        a.invitation=invitation;a.identity=self.identity
        self.assertEqual(person_email(a),'learner@example.test')
        a.identity=Identity.objects.create(key='SECRET-MISMATCH')
        self.assertEqual(person_email(a),'')

    def test_invariant_machine_headers_utf8_quotes_controls_and_keys(self):
        self.exam.title='=SUM(1,2)\n"界"';self.exam.save()
        self.identity.label='Synthetic\r\nlearner';self.identity.save()
        self.learner.employee_id='=00123';self.learner.save();self.attempt()
        response=self.client.get('/api/exam-exports/?format=ibmi',HTTP_ACCEPT_LANGUAGE='zh-TW')
        row=self.rows(response)[0]
        self.assertEqual(list(row),list(PASSED_COLUMNS));self.assertEqual(row['Employee ID'],'=00123')
        self.assertEqual(row['Exam'],'=SUM(1,2) "界"')
        self.assertNotIn(b'\n',response.content.replace(b'\r\n',b''))
        normal=self.rows(self.export('format=csv'))[0];self.assertEqual(normal['Employee ID'],"'=00123")
        self.assertEqual(normal['Exam'],"'"+self.exam.title)

    def test_existing_twelve_column_csv_values_versions_and_pending_are_preserved(self):
        a=self.attempt()
        version=ExamVersion.objects.create(exam=self.exam,number=1,snapshot={'title':'Frozen','solution':'SECRET-VERSION'},content_hash='a'*64)
        self.attempt(number=2,exam_version=version,status='pending_review',score=99,passed=True)
        rows=self.rows(self.export('format=csv'))
        self.assertEqual(list(rows[0]),list(REPORT_COLUMNS))
        self.assertEqual(list(rows[0].values())[:8],[self.exam.title,self.identity.label,'1','graded','80.0','True',str(a.submitted_at),'Safety'])
        self.assertEqual([r['Exam version'] for r in rows],['Unknown','1'])
        self.assertEqual((rows[1]['Score'],rows[1]['Passed']),('',''))
        self.assertEqual([r['Exam'] for r in rows],[self.exam.title]*2)
        self.assertNotIn(b'SECRET-',self.export('format=csv').content)

    def test_no_business_writes_no_answers_selected_and_no_expired_finalization(self):
        a=self.attempt(status='in_progress',submitted_at=None)
        for format in ('csv','ibmi'):
            with CaptureQueriesContext(connection) as queries:self.assertEqual(self.export('format='+format).status_code,200)
            self.assertFalse(any(re.match(r'\s*(INSERT|UPDATE|DELETE)\b',q['sql'],re.IGNORECASE) for q in queries))
            self.assertFalse(any('"snapshot"' in q['sql'] or '"answers"' in q['sql'] or '"password"' in q['sql'] for q in queries))
        a.refresh_from_db();self.assertEqual(a.status,'in_progress');self.assertIsNone(a.submitted_at)

    def test_no_pagination_truncation_before_deduplication(self):
        now=timezone.now()
        Attempt.objects.bulk_create([Attempt(exam=self.exam,identity=self.identity,number=n,status='graded',
          pass_score=70,deadline=now,submitted_at=now,score=80,passed=True) for n in range(1,1002)])
        self.assertEqual(len(self.rows()),1)
        self.assertEqual(len(self.rows(self.export('format=csv'))),1001)

    def test_inputs_private_headers_and_removed_zip(self):
        for query in ('exam=0','exam=x','format=unknown','format=zip'):self.assertEqual(self.export(query).status_code,400)
        for format in ('csv','ibmi'):
            response=self.export('format='+format)
            self.assertEqual(response['Cache-Control'],'private, no-store');self.assertEqual(response['X-Content-Type-Options'],'nosniff')
            self.assertIn('text/csv',response['Content-Type']);self.assertNotIn('.zip',response['Content-Disposition'])


@skipUnless(connection.vendor=='postgresql','Requires PostgreSQL transaction isolation')
@override_settings(ROOT_URLCONF=__name__,DEBUG=True)
class ExamExportSnapshotTests(TransactionTestCase):
    def test_readonly_repeatable_snapshot(self):
        set_options(as400_results=True)
        owner=User.objects.create_user('snapshot-owner',role='instructor')
        Exam.objects.create(owner=owner,title='Synthetic snapshot exam')
        client=APIClient();client.force_authenticate(owner);observed={}
        def inspect(*args,**kwargs):
            with connection.cursor() as c:
                c.execute('SHOW transaction_isolation');observed['isolation']=c.fetchone()[0]
                c.execute('SHOW transaction_read_only');observed['readonly']=c.fetchone()[0]
            return collect_passed_summary(*args,**kwargs)
        with CaptureQueriesContext(connection) as queries,patch('training.exam_exports.collect_passed_summary',side_effect=inspect):
            response=client.get('/api/exam-exports/?format=ibmi')
        self.assertEqual(response.status_code,200);self.assertEqual(observed,{'isolation':'repeatable read','readonly':'on'})
        sql=[q['sql'] for q in queries];start=sql.index('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        self.assertEqual(next(q for q in sql[start+1:] if q.lstrip().upper().startswith('SELECT')),'SELECT statement_timestamp()')
        self.assertTrue(response['X-Exported-At'].endswith('Z'))
        with connection.cursor() as c:c.execute('SHOW transaction_read_only');self.assertEqual(c.fetchone()[0],'off')
