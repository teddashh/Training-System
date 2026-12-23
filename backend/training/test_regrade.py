from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from ._test_helpers import APIClient, start_attempt
from .models import Attempt, AttemptBudget, AuditEvent, MarksImport, Question, User
from .reporting import question_analysis
from .services import apply_manual_grades, finalize, identity_for_user
from .tests import make_exam


class RegradeTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('regrade-owner', role='instructor')
        self.user = User.objects.create_user('regrade-user')
        self.peer = User.objects.create_user('regrade-peer')
        self.exam = make_exam(self.staff, limit=4, essay=True)
        self.path = f'/api/exams/{self.exam.pk}/marks/regrades/'
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.first = self.submission(self.user)
        self.second = self.submission(self.user, reverse=True)
        self.other = self.submission(self.peer)
        self.key = str(self.first.snapshot[0]['id'])
        self.essay = str(self.first.snapshot[1]['id'])

    def submission(self, user, reverse=False):
        a = start_attempt(self.exam.pk, identity_for_user(user))
        choice, essay = a.snapshot
        if reverse:
            choice['options'].reverse()
            choice['solution'] = [0]
            a.save(update_fields=['snapshot'])
        a.answers = {str(choice['id']): int(reverse), str(essay['id']): 'Practice'}
        finalize(a)
        apply_manual_grades(a, {str(essay['id']): {'points': 35, 'feedback': 'Keep this feedback'}})
        return a

    def preview(self, **data):
        return self.client.post(self.path, {'reason': 'Key review', 'scope': 'exam', 'action': 'rescore', **data}, format='json')

    def apply(self, plan):
        return self.client.post(self.path + plan['id'] + '/', {}, format='json')

    def options(self, **params):
        return self.client.get(self.path, {'choices':1, 'scope':'exam', **params}).data['questions']

    def test_learner_correction_matches_frozen_text_across_shuffle_without_rewriting_evidence(self):
        self.exam.questions.all().delete()
        Question.objects.create(exam=self.exam, description='New', options=['Wrong', 'Correct'], solution=[1])
        options = self.options()
        self.assertEqual(len(options), 1)
        option = options[0]
        self.assertEqual(option['count'], 3)
        self.assertEqual(option['options'], ['safe', 'unsafe'])
        used = list(AttemptBudget.objects.order_by('pk').values_list('used', flat=True))
        response = self.preview(scope='learner', attempt_id=str(self.first.pk), variant=option['variant'],
                                action='replace', correction={'solution':[1]})
        self.assertEqual(response.status_code, 201)
        data = response.data
        self.assertEqual(data['attempt_count'], 2)
        self.assertEqual([r['after']['score'] for r in data['outcomes']], [95, 95])
        self.assertFalse(Attempt.objects.filter(score=95).exists())
        self.assertEqual(self.apply(data).data['status'], 'applied')
        self.assertEqual(self.apply(data).status_code, 200)
        for attempt in [self.first, self.second]:
            persisted = Attempt.objects.get(pk=attempt.pk)
            self.assertEqual((persisted.score, persisted.passed), (95, True))
            self.assertEqual(persisted.manual_grades[self.essay], attempt.manual_grades[self.essay])
            self.assertEqual(persisted.manual_grades[self.key]['source'], 'regrade')
            self.assertEqual(persisted.snapshot, attempt.snapshot)
            self.assertEqual(persisted.answers, attempt.answers)
            self.assertEqual(persisted.answer_revision, attempt.answer_revision)
            self.assertEqual(persisted.grading_revision, attempt.grading_revision + 1)
        self.other.refresh_from_db()
        self.assertEqual(self.other.score, 35)
        self.assertEqual(list(AttemptBudget.objects.order_by('pk').values_list('used', flat=True)), used)
        self.assertEqual(AuditEvent.objects.filter(action='attempt.regraded').count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action='marks.regraded').count(), 1)
        self.assertEqual(self.client.get(self.path).data['count'], 1)
        self.assertEqual(self.client.get(self.path.replace('/regrades/', '/imports/')).data['count'], 0)
        self.assertEqual(self.client.get(self.path.replace('/regrades/', '/imports/') + data['id'] + '/').status_code, 404)
        self.assertEqual(next(q for q in question_analysis(Attempt.objects.all()) if q['type']=='single')['full_credit'], 2)

    def test_whole_exam_rescore_skips_manual_points_and_active_papers(self):
        active = start_attempt(self.exam.pk, identity_for_user(self.user))
        self.second.manual_grades[self.key] = {'source':'csv', 'points':12, 'feedback':'Reviewed'}
        self.second.save()
        Attempt.objects.exclude(pk=active.pk).update(score=1, passed=False)
        data = self.preview().data
        self.assertEqual(data['attempt_count'], 3)
        self.assertEqual(self.apply(data).status_code, 200)
        self.second.refresh_from_db()
        self.assertEqual(self.second.score, 47)
        self.assertEqual(self.second.manual_grades[self.key]['points'],12)
        self.first.refresh_from_db()
        self.assertEqual(self.first.score,35)
        active.refresh_from_db()
        self.assertEqual(active.status, 'in_progress')
        self.assertEqual(active.grading_revision,0)

    def test_single_attempt_credit_then_rescore_with_pending_essay_and_csv_feedback(self):
        self.first.manual_grades = {self.key: {'points':None, 'feedback':'Preserve me', 'source':'csv'}}
        self.first.status = 'pending_review'
        self.first.passed = None
        self.first.save()
        target = {'scope':'attempt', 'attempt_id':str(self.first.pk), 'variant':self.options()[0]['variant']}
        data = self.preview(**target, action='full_credit').data
        self.assertEqual(data['attempt_count'], 1)
        self.assertIsNone(data['outcomes'][0]['after']['score'])
        self.apply(data)
        self.first.refresh_from_db()
        self.assertEqual(self.first.score,60)
        self.assertEqual(self.first.status,'pending_review')
        self.assertEqual(self.first.manual_grades[self.key]['feedback'], 'Preserve me')
        self.apply(self.preview(**target).data)
        self.first.refresh_from_db()
        self.assertEqual(self.first.score,0)
        self.assertIsNone(self.first.manual_grades[self.key]['points'])
        self.assertEqual(self.first.manual_grades[self.key]['feedback'], 'Preserve me')

    def test_different_variant_and_manual_mark_are_never_overridden_by_blanket_credit(self):
        self.other.snapshot[0]['points'] = 12
        self.other.save()
        self.second.manual_grades[self.key] = {'points':22, 'feedback':'Protected','source':'csv'}
        self.second.save()
        chosen = next(r for r in self.options() if r['points']==60)
        data = self.preview(variant=chosen['variant'], action='full_credit').data
        self.assertEqual(data['attempt_count'],1)
        self.apply(data)
        self.second.refresh_from_db()
        self.assertEqual(self.second.manual_grades[self.key]['points'],22)
        self.other.refresh_from_db()
        self.assertNotIn(self.key,self.other.manual_grades)

    def test_scope_permissions_bad_inputs_stale_or_changed_preview_cannot_write(self):
        variant = self.options()[0]['variant']
        foreign = make_exam(self.staff)
        other = start_attempt(foreign.pk, identity_for_user(self.user))
        finalize(other)
        for values in [{'scope':'attempt'}, {'scope':'learner','attempt_id':str(other.pk)}, {'scope':'everything'},
                {'attempt_id':str(self.first.pk)}, {'action':'full_credit'}, {'action':'replace','variant':variant},
                {'action':'replace','variant':variant,'correction':{'solution':[40]}}, {'reason':'   '},
                {'variant':'a'*24}, {'action':'replace','variant':variant,'correction':{'solution':[0],'points':10}}]:
            self.assertEqual(self.preview(**values).status_code,400)
        data = self.preview(variant=variant,action='full_credit').data
        self.client.force_authenticate(self.user)
        self.assertEqual(self.client.get(self.path, {'choices':1,'scope':'exam'}).status_code,403)
        self.assertEqual(self.apply(data).status_code,403)
        self.client.force_authenticate(User.objects.create_user('regrade-admin',role='admin'))
        self.assertEqual(self.apply(data).status_code,403)
        self.client.force_authenticate(self.staff)
        apply_manual_grades(self.other,{self.essay:{'points':1}})
        self.assertEqual(self.apply(data).status_code,409)
        self.assertFalse(AuditEvent.objects.filter(action='attempt.regraded').exists())
        self.first.refresh_from_db()
        self.assertEqual(self.first.score,35)
        expired = self.preview().data
        MarksImport.objects.filter(pk=expired['id']).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.apply(expired).status_code,409)

    def test_replacements_preserve_readable_keys_and_score_all_objective_formats(self):
        cases = [
            ('ordering', ['z', 'a', 'b'], [0, 2, 1], [1, 0, 2], {'solution':[0, 2, 1]}),
            ('multiple', ['z', 'a', 'b'], [0], [1, 2], {'solution':[0, 1]}),
            ('integer', [], ['7'], '8', {'solution':['8']}),
            ('numeric', [], ['7'], '8.2', {'solution':['8'], 'answer_tolerances':['0.2']}),
            ('short', [], ['beta'], 'Alpha', {'solution':['Alpha'], 'answer_matching':['exact']}),
        ]
        for kind, options, old_key, answer, correction in cases:
            with self.subTest(kind=kind):
                attempt = Attempt.objects.get(pk=self.first.pk)
                question = {**attempt.snapshot[0], 'type':kind, 'options':options, 'solution':old_key,
                            'answer_tolerances':['0'] if kind == 'numeric' else []}
                attempt.snapshot = [question]
                attempt.answers = {self.key:answer}
                attempt.manual_grades = {}
                attempt.score = 0
                attempt.save()
                scope = {'scope':'attempt','attempt_id':str(attempt.pk)}
                chosen = self.options(**scope)[0]
                preview = self.preview(**scope, variant=chosen['variant'], action='replace', correction=correction)
                self.assertEqual(preview.status_code,201)
                receipt = self.apply(preview.data).data
                self.assertEqual(receipt['outcomes'][0]['after']['score'],100)
                self.assertEqual(receipt['regrade']['question']['options'],sorted(options))
                self.assertEqual(receipt['regrade']['question']['solution'],chosen['solution'])
                self.assertEqual(receipt['regrade']['correction'],correction)
                self.assertNotIn('regrade',self.client.get(self.path).data['results'][0])
                attempt.refresh_from_db()
                self.assertEqual(attempt.snapshot,[question])
