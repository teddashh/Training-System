from datetime import timedelta
from io import BytesIO
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from ._test_helpers import APIClient
from .models import Attempt, Exam, Identity, Question, User
from .services import question_snapshot


def archive(entries):
    buf = BytesIO()
    with ZipFile(buf, 'w') as package:
        for name, data in entries:
            package.writestr(name, data)
    return buf.getvalue()


class ExamFilesTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user('files-teacher', role='instructor')
        self.other = User.objects.create_user('files-other', role='instructor')
        self.learner = User.objects.create_user('files-learner')
        self.exam = Exam.objects.create(owner=self.author, title='Independent work', published=True)
        self.client = APIClient()
        self.client.force_authenticate(self.author)
        self.q = Question.objects.create(exam=self.exam, description='Upload a report', type='essay')

    def attach(self, name='notes.txt', data=b'handout', *, hidden=False):
        return self.client.post('/api/question-attachments/', {
            'file': SimpleUploadedFile(name, data), 'hidden': str(hidden).lower(),
        }, format='multipart')

    def start(self, **kwargs):
        self.client.force_authenticate(self.learner)
        self.attempt = Attempt.objects.create(
            exam=self.exam, identity=Identity.objects.create(user=self.learner, key='test:files'),
            number=1, pass_score=60, snapshot=question_snapshot(self.exam), style='standard',
            deadline=timezone.now() + timedelta(minutes=10), **kwargs,
        )
        self.url = f'/api/attempts/{self.attempt.pk}/questions/{self.q.pk}/'

    def test_zip_only_flat_safe_bounded_and_atomic(self):
        for members in ([], [('bad.js', b'no')], [('../secret.txt', b'x')],
                        [('a.txt', b'a'), ('A.txt', b'b')], [('a.txt', b'a'), ('b.pdf', b'bad')],
                        [('x.txt', b'a' * (5 * 1024 * 1024 + 1))], [('x.zip', b'x')]):
            self.assertEqual(self.attach('files.zip', archive(members)).status_code, 400)
        self.assertEqual(self.attach('file.png', b'broken').status_code, 400)
        self.assertEqual(self.attach('fake.txt', b'\0binary').status_code, 400)
        reply = self.attach('work.zip', archive([('資料.csv', b'q,a'), ('input.txt', b'42')]), hidden=True)
        self.assertEqual(reply.status_code, 201)
        self.assertEqual([f['name'] for f in reply.data], ['資料.csv', 'input.txt'])
        self.assertTrue(all(f['hidden'] for f in reply.data))
        url = '/api/question-attachments/' + reply.data[0]['key'] + '/'
        self.assertEqual(self.client.get(url).content, b'q,a')
        for user in (self.other, self.learner):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.attach().status_code, 403)

    def test_response_one_slot_per_sitting_question_and_cleanup(self):
        from django.db import IntegrityError, transaction

        from .models import AnswerFile
        self.start()
        slot = AnswerFile.objects.create(attempt=self.attempt, question_id=self.q.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            AnswerFile.objects.create(attempt=self.attempt, question_id=self.q.pk)
        self.attempt.delete()
        self.assertFalse(AnswerFile.objects.filter(pk=slot.pk).exists())

    def test_immutable_visibility_author_scope_and_frozen_learner_download(self):
        from types import SimpleNamespace

        from .serializers import QuestionSerializer
        from .services import public_attempt

        public = self.attach().data[0]
        private = self.attach('restricted.txt', b'fixture', hidden=True).data[0]
        data = {'attachments': [public, private], 'allow_file_upload': True}
        def edit(user, values):
            return QuestionSerializer(self.q, data=values, partial=True, context={'request': SimpleNamespace(user=user)})
        self.assertFalse(edit(self.other, data).is_valid())
        self.assertFalse(edit(self.author, {'attachments': [public, public]}).is_valid())
        self.assertFalse(edit(self.author, {'attachments': [dict(private, hidden=False)]}).is_valid())
        self.assertFalse(edit(self.author, {'attachments': [{'key': []}]}).is_valid())
        valid = edit(self.author, data)
        self.assertTrue(valid.is_valid(), valid.errors)
        self.q = valid.save()
        self.start()
        self.q.delete()
        result = public_attempt(self.attempt)
        self.assertNotIn(private['key'], str(result))
        self.assertNotIn(private['name'], str(result))
        self.assertTrue(result['questions'][0]['allow_file_upload'])
        url = self.url + 'attachments/'
        response = self.client.get(url + public['key'] + '/')
        self.assertEqual(response.content, b'handout')
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.get(url + private['key'] + '/').status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertIn(self.client.get(url + public['key'] + '/').status_code, [403, 404])
        self.client.force_authenticate(self.learner)
        self.attempt.deadline = timezone.now()
        self.attempt.save()
        self.assertEqual(self.client.get(url + public['key'] + '/').status_code, 403)

    def allow_files(self):
        self.q.allow_file_upload = True
        self.q.save()
        self.start(allow_skip=False)
        self.answer = self.url + 'answer/'
        self.review = f'/api/results/{self.attempt.pk}/questions/{self.q.pk}/answer/'
        self.export = f'/api/exams/{self.exam.pk}/submissions/'

    def send(self, data=b'draft', **headers):
        return self.client.post(self.answer, {'file': SimpleUploadedFile('work.txt', data)},
                                format='multipart', **headers)

    def test_independent_text_file_unlock_and_scoped_review(self):
        self.allow_files()
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.client.get(self.answer).content, b'draft')
        detail = f'/api/attempts/{self.attempt.pk}/'
        self.assertEqual(self.client.get(detail).data['answer_files'][str(self.q.pk)]['name'], 'work.txt')
        self.assertEqual(self.client.delete(self.answer).status_code, 204)
        self.assertEqual(self.client.post(detail, {'answers': {}}, format='json').status_code, 400)
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send(b'final').status_code, 200)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.get(self.review).status_code, 404)
        self.assertEqual(self.client.get(self.export).status_code, 404)
        self.client.force_authenticate(self.learner)
        response = self.client.post(detail, {'answers': {}}, format='json')
        self.assertEqual(response.data['status'], 'pending_review')
        self.assertEqual(self.send().status_code, 403)
        self.assertEqual(self.client.delete(self.answer).status_code, 403)
        for user in (self.other, self.learner):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get(self.review).status_code, 403)
            self.assertEqual(self.client.get(self.export).status_code, 403)
        self.client.force_authenticate(self.author)
        self.assertEqual(self.client.get(self.review).content, b'final')
        export = self.client.get(self.export)
        self.assertEqual(export.status_code, 200)
        with ZipFile(BytesIO(b''.join(export.streaming_content))) as package:
            self.assertEqual(package.read(f'{self.attempt.pk}/q{self.q.pk}/work.txt'), b'final')

    def test_reject_wrong_run_locked_unconfigured_stale_and_late_file(self):
        self.allow_files()
        self.attempt.style = 'internal'
        self.attempt.run = 'now'
        self.attempt.snapshot.append({**self.attempt.snapshot[0], 'id': 9000})
        self.attempt.save()
        self.assertEqual(self.send(HTTP_X_ATTEMPT_RUN='old').status_code, 403)
        self.assertEqual(self.send(HTTP_X_ATTEMPT_RUN='now').status_code, 200)
        self.assertEqual(self.client.get(self.answer.replace(f'/{self.q.pk}/', '/9000/'),
                                         HTTP_X_ATTEMPT_RUN='now').status_code, 404)
        self.attempt.reopen_count = 1
        self.attempt.run = ''
        self.attempt.save()
        self.assertEqual(self.send().status_code, 403)
        self.assertEqual(self.send(HTTP_X_ATTEMPT_REOPEN='1').status_code, 200)
        self.attempt.snapshot[0]['allow_file_upload'] = False
        self.attempt.save()
        self.assertEqual(self.send(HTTP_X_ATTEMPT_REOPEN='1').status_code, 404)
        self.attempt.deadline = timezone.now()
        self.attempt.save()
        self.assertEqual(self.send(HTTP_X_ATTEMPT_REOPEN='1').status_code, 403)

    def phone(self):
        grant = self.client.post(self.url + 'phone/', {}, format='json')
        self.assertEqual(grant.status_code, 200)
        self.assertTrue(grant.data['code'].startswith('data:image/png;base64,'))
        self.assertIn('/upload-answer#', grant.data['url'])
        return grant.data['url'].split('#')[1]

    def redeem(self, token, name='mobile.txt'):
        return APIClient().post('/api/answer-upload/', {'token': token, 'file': SimpleUploadedFile(name, b'phone')},
                                format='multipart')

    def test_phone_rotation_revocation_scope_and_replay(self):
        self.allow_files()
        url = self.url + 'phone/'
        first = self.phone()
        second = self.phone()
        self.assertEqual(self.redeem(first).status_code, 404)
        self.assertEqual(self.redeem(second, 'bad.png').status_code, 400)
        self.assertTrue(self.client.get(url).data['pending'])
        self.assertEqual(self.redeem(second).status_code, 204)
        self.assertEqual(self.redeem(second).status_code, 404)
        status = self.client.get(url)
        self.assertFalse(status.data['pending'])
        self.assertEqual(status.data['file']['name'], 'mobile.txt')
        self.assertNotIn(second, str(status.data))
        self.assertEqual(self.client.get(self.answer).content, b'phone')
        third = self.phone()
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.redeem(third).status_code, 404)
        self.assertEqual(self.client.get(self.answer).content, b'phone')
        stale = self.phone()
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.redeem(stale).status_code, 404)

    def test_phone_never_outlives_grant_account_deadline_or_submission(self):
        self.allow_files()
        token = self.phone()
        slot = self.attempt.answer_files.get()
        self.assertNotEqual(slot.token_hash, token)
        slot.expires_at = timezone.now()
        slot.save()
        self.assertEqual(self.redeem(token).status_code, 404)
        token = self.phone()
        self.learner.is_active = False
        self.learner.save()
        self.assertEqual(self.redeem(token).status_code, 403)
        self.learner.is_active = True
        self.learner.save()
        self.attempt.status = 'pending_review'
        self.attempt.save()
        self.assertEqual(self.redeem(token).status_code, 403)
        self.attempt.status = 'in_progress'
        self.attempt.deadline = timezone.now()
        self.attempt.save()
        self.assertEqual(self.redeem(token).status_code, 403)

    def test_bank_exchange_preserves_visibility_without_exporting_database_keys(self):
        from .models import BankQuestion, QuestionAttachment

        fixture = self.attach('hidden.txt', b'key', hidden=True).data[0]
        public = self.attach().data[0]
        bank = BankQuestion.objects.create(owner=self.author, description='report', type='essay',
                                           attachments=[fixture, public], allow_file_upload=True)
        url = '/api/question-bank/exchange/'
        params = {'ids': str(bank.pk), 'mode': 'export', 'kind': 'zip'}
        self.assertEqual(self.client.get(url, {**params, 'kind': 'yaml'}).status_code, 400)
        reply = self.client.get(url, params)
        with ZipFile(BytesIO(reply.content)) as package:
            self.assertNotIn(fixture['key'].encode(), package.read('questions_dump.yaml'))
        def upload(**params):
            return self.client.post(url, {'file': SimpleUploadedFile('bank.zip', reply.content), **params},
                                    format='multipart')
        preview = upload(mode='preview')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(QuestionAttachment.objects.count(), 2)
        self.assertEqual(upload(mode='apply', token=preview.data['token']).status_code, 201)
        copy = BankQuestion.objects.exclude(pk=bank.pk).get()
        self.assertTrue(copy.allow_file_upload)
        self.assertEqual([f['hidden'] for f in copy.attachments], [True, False])
        self.assertNotEqual(copy.attachments[0]['key'], fixture['key'])
        self.assertEqual(QuestionAttachment.objects.get(pk=copy.attachments[0]['key']).data, b'key')

    def test_reopened_slot_replacement_keeps_prior_file_evidence(self):
        import uuid

        self.allow_files()
        self.assertEqual(self.send(b'first').status_code, 200)
        detail = f'/api/attempts/{self.attempt.pk}/'
        self.assertEqual(self.client.post(detail, {'answers': {}}, format='json').status_code, 200)
        self.attempt.refresh_from_db()
        self.client.force_authenticate(self.author)
        key = uuid.uuid4()
        response = self.client.post(detail + 'reopenings/', {
            'request_id': str(key), 'minutes': 5, 'reason': 'Correct the submitted report',
            'answer_revision': self.attempt.answer_revision, 'submitted_at': self.attempt.submitted_at.isoformat(),
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.send(b'second', HTTP_X_ATTEMPT_REOPEN='1').status_code, 200)
        old = detail + f'reopenings/{key}/'
        link = old + f'questions/{self.q.pk}/answer/'
        self.assertEqual(self.client.get(link).status_code, 403)
        self.client.force_authenticate(self.author)
        evidence = self.client.get(old)
        self.assertEqual(evidence.data['answer_files'][str(self.q.pk)]['name'], 'work.txt')
        self.assertEqual(self.client.get(link).content, b'first')
        self.assertEqual(self.client.get(link.replace(str(key), str(uuid.uuid4()))).status_code, 404)
