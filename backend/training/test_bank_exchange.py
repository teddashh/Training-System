from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from .bank_yaml import dump_questions, load_questions
from .figures import process_figure
from .models import AuditEvent, BankQuestion, Exam, Question, QuestionFigure, User
from .test_figures import image_bytes

URL = '/api/question-bank/exchange/'
HEADER = 'training-bank/1'
YAKSH = b"""---
summary: |-
  Shipment
type: |-
  mcq
description: |-
  <b>Choose</b> the package
language: python
points: 5.0
testcase:
- test_case_type: mcqtestcase
  options: A
  correct: false
- test_case_type: mcqtestcase
  options: B
  correct: true
active: true
files: []
tags: [warehouse, operations]
"""


def archive(yaml, attachments):
    stream = BytesIO()
    with ZipFile(stream, 'w', ZIP_DEFLATED) as zipped:
        zipped.writestr('questions_dump.yaml', yaml)
        for name, data in attachments:
            zipped.writestr(name, data)
    return stream.getvalue()


class ExchangeTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('editor', role='instructor')
        self.other = User.objects.create_user('another', role='instructor')
        self.learner = User.objects.create_user('employee')
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def upload(self, data, token=None, name='questions.yaml'):
        request = {'file': SimpleUploadedFile(name, data), 'mode': 'preview'}
        if token is not None:
            request.update(mode='apply', token=token)
        return self.client.post(URL, request, format='multipart')

    def test_template_preview_authorization_and_single_use_confirmation(self):
        example = self.client.get(URL, {'mode': 'template', 'kind': 'yaml'})
        self.assertEqual(example.status_code, 200)
        self.assertEqual(len(load_questions(example.content)), 7)
        preview = self.upload(example.content)
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(len(preview.data['items']), 7)
        self.assertFalse(BankQuestion.objects.exists())
        token = preview.data['token']
        self.client.force_authenticate(self.other)
        self.assertEqual(self.upload(example.content, token).status_code, 400)
        self.client.force_authenticate(self.learner)
        self.assertEqual(self.client.get(URL, {'mode': 'template'}).status_code, 403)
        self.assertEqual(self.upload(example.content).status_code, 403)
        self.assertEqual(self.upload(example.content, token).status_code, 403)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.upload(YAKSH, token).status_code, 400)
        self.assertEqual(self.upload(example.content, token).status_code, 201)
        self.assertEqual(self.upload(example.content, token).status_code, 409)
        self.assertEqual(BankQuestion.objects.filter(owner=self.owner).count(), 7)
        self.assertEqual(AuditEvent.objects.filter(action='question_bank.imported').count(), 1)

    def test_yaksh_yaml_and_scoped_round_trip_export(self):
        preview = self.upload(YAKSH)
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['items'][0]['solution'], [1])
        applied = self.upload(YAKSH, preview.data['token'])
        self.assertEqual(applied.status_code, 201)
        entry = BankQuestion.objects.get()
        self.assertEqual(entry.description, 'Choose the package')
        self.assertEqual(entry.tags, ['warehouse', 'operations'])
        for schema in ('bank', 'yaksh'):
            args = {'mode': 'export', 'ids': str(entry.pk), 'kind': 'yaml', 'schema': schema}
            response = self.client.get(URL, args)
            self.assertEqual(response.status_code, 200)
            self.assertIn('no-store', response['Cache-Control'])
            self.assertNotIn(b'owner', response.content)
            again = self.upload(response.content)
            self.assertEqual(again.status_code, 200, again.data)
            self.assertEqual(again.data['items'][0]['solution'], [1])
        hidden = BankQuestion.objects.create(owner=self.other, type='essay', description='Private')
        self.assertEqual(self.client.get(URL, {**args, 'ids': f'{entry.pk},{hidden.pk}'}).status_code, 404)
        self.assertEqual(self.client.get(URL, {**args, 'ids': f'{entry.pk},{entry.pk}'}).status_code, 400)

    def test_zip_figure_references_preview_rollback_and_native_export(self):
        record = {'format': HEADER, 'description': 'Describe the route', 'type': 'essay', 'grading_guide': 'Name two exits',
                  'points': 8, 'topic': 'Safety', 'tags': ['team'], 'language': 'zh-TW', 'archived': True,
                  'figure': 'figures/map.png', 'figure_alt': 'Two exits', 'figure_caption': 'Plan'}
        content = archive(dump_questions([record, record]), [('figures/map.png', image_bytes())])
        preview = self.upload(content, name='bank.zip')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertTrue(preview.data['items'][0]['thumbnail'].startswith('data:image/png;base64,'))
        self.assertFalse(QuestionFigure.objects.exists())
        self.assertFalse(BankQuestion.objects.exists())
        result = self.upload(content, preview.data['token'], 'bank.zip')
        self.assertEqual(result.status_code, 201)
        self.assertEqual(QuestionFigure.objects.count(), 1)
        rows = list(BankQuestion.objects.order_by('pk'))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].figure_id, rows[1].figure_id)
        self.assertTrue(rows[0].archived)
        args = {'ids': ','.join(str(r.pk) for r in reversed(rows)), 'mode': 'export', 'kind': 'zip'}
        self.assertEqual(self.client.get(URL, {**args, 'kind': 'yaml'}).status_code, 400)
        document = self.client.get(URL, args)
        self.assertEqual(document.status_code, 200)
        with ZipFile(BytesIO(document.content)) as zipped:
            self.assertEqual(len(zipped.namelist()), 2)
            records = load_questions(zipped.read('questions_dump.yaml'))
            self.assertEqual(records[0]['grading_guide'], 'Name two exits')
            self.assertEqual(records[0]['figure_alt'], 'Two exits')
            self.assertEqual(records[0]['language'], 'zh-TW')
        self.assertEqual(self.upload(document.content, name='bank.zip').status_code, 200)

    def test_zip_aliases_missing_images_hooks_invalid_questions_and_bad_yaml_are_atomic(self):
        attached = YAKSH.replace(b'files: []', b'files:\n- - figure.png\n  - false\nfigure_alt: Warehouse')
        image = ('additional_files/figure.png', image_bytes())
        good = archive(attached, [image])
        self.assertEqual(self.upload(good, name='bank.zip').status_code, 200)
        link = ZipInfo('additional_files/link.png')
        link.external_attr = 0o120777 << 16
        for raw in [archive(attached, []), archive(attached, [(image[0], b'bad')]),
                    archive(attached, [image, ('../escape', b'x')]), archive(attached, [image, (link, b'x')]),
                    archive(attached, [image, (image[0].upper(), image[1])]),
                    archive(attached, [image, ('scripts/a.py', b'bad')]), archive(attached, [image, ('x.yaml', YAKSH)]),
                    archive(attached.replace(b'  - false', b'  - true'), [image]),
                    archive(attached + YAKSH.replace(b'mcq', b'code'), [image]), b'corrupt']:
            with self.subTest(size=len(raw)):
                self.assertEqual(self.upload(raw, name='questions.zip').status_code, 400)
        for raw in [YAKSH + b'---\ntype: code\n', YAKSH.replace(b'correct: true', b'correct: false'),
                    YAKSH + b'figure: secret-key\n', b'value: !!python/object:foo\n',
                    b'- invalid', b'x: 1\nx: 2', b'\xff', b'x' * (2 * 1024 * 1024 + 1)]:
            self.assertEqual(self.upload(raw).status_code, 400)
        self.assertFalse(BankQuestion.objects.exists())
        self.assertFalse(QuestionFigure.objects.exists())

    def test_malformed_non_form_request_and_stale_bank_defaults_are_handled(self):
        self.assertEqual(self.client.post(URL, ['bad'], format='json').status_code, 400)
        row = BankQuestion.objects.create(owner=self.owner, type='short', description='Legacy',
                                          solution=['yes'], answer_matching=[])
        response = self.client.get(URL, {'mode': 'export', 'schema': 'yaksh', 'ids': str(row.pk)})
        self.assertEqual(response.status_code, 400)

    def test_all_template_formats_can_be_previewed_without_persistence(self):
        for kind in ('yaml', 'zip'):
            for schema in ('bank', 'yaksh'):
                response = self.client.get(URL, {'mode': 'template', 'kind': kind, 'schema': schema})
                self.assertEqual(response.status_code, 200)
                preview = self.upload(response.content, name='example.' + kind)
                self.assertEqual(preview.status_code, 200, preview.data)
                self.assertEqual(len(preview.data['items']), 7 if schema == 'bank' else 5)
        self.assertFalse(BankQuestion.objects.exists())

    def test_cli_accepts_yaml_and_figure_zip_as_drafts_and_rolls_back_invalid_packages(self):
        with TemporaryDirectory() as work:
            source = Path(work) / 'question.yaml'
            source.write_bytes(YAKSH)
            settings = {'title': 'Draft from file', 'stdout': StringIO()}
            with self.assertRaises(CommandError):
                call_command('import_yaksh', str(source), owner=self.learner.username, **settings)
            call_command('import_yaksh', str(source), owner=self.owner.username, **settings)
            first = Question.objects.get()
            self.assertEqual(first.solution, [1])
            self.assertFalse(first.exam.published)
            self.assertEqual(first.exam.owner, self.owner)

            package = Path(work) / 'bank.zip'
            row = {'format': HEADER, 'type': 'essay', 'points': 3, 'description': 'Report',
                   'tags': ['exam'], 'figure': 'figures/site.png', 'figure_alt': 'Plan', 'grading_guide': 'Two exits'}
            image = [('figures/site.png', image_bytes())]
            package.write_bytes(archive(dump_questions([row, {**row, 'points': -2}]), image))
            with self.assertRaises(CommandError):
                call_command('import_yaksh', str(package), owner=self.owner.username, **settings)
            self.assertFalse(QuestionFigure.objects.exists())
            self.assertEqual(Exam.objects.count(), 1)
            package.write_bytes(archive(dump_questions([row]), image))
            call_command('import_yaksh', str(package), owner=self.owner.username, **settings)
            second = Question.objects.exclude(pk=first.pk).get()
            self.assertEqual(second.figure_alt, 'Plan')
            self.assertIsNotNone(second.figure)
            self.assertEqual(second.grading_guide, 'Two exits')
            self.assertFalse(second.exam.published)

    def test_yaksh_round_trip_keeps_literal_markup_and_entities_in_text(self):
        row = BankQuestion.objects.create(owner=self.owner, type='single', description='Write <code> &amp; text',
                                          solution=[0], options=['<section>', '&copy;'])
        response = self.client.get(URL, {'mode': 'export', 'schema': 'yaksh', 'ids': str(row.pk)})
        preview = self.upload(response.content)
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['items'][0]['description'], row.description)
        self.assertEqual(preview.data['items'][0]['options'], row.options)

    def test_export_batches_authorized_figure_reads_and_preserves_selection_order(self):
        rows = []
        for size in range(10, 16):
            image = process_figure(image_bytes(size=(size, size)), created_by=self.owner)
            rows.append(BankQuestion.objects.create(owner=self.owner, type='essay', figure=image,
                                                    figure_alt='Chart', description=str(size)))
        keys = ','.join(str(q.pk) for q in reversed(rows))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(URL, {'mode': 'export', 'kind': 'zip', 'ids': keys})
        self.assertEqual(response.status_code, 200)
        reads = [q for q in queries if 'FROM "training_questionfigure"' in q['sql']]
        self.assertEqual(len(reads), 1)
        with ZipFile(BytesIO(response.content)) as package:
            records = load_questions(package.read('questions_dump.yaml'))
            self.assertEqual([r['description'] for r in records], [r.description for r in reversed(rows)])
            self.assertEqual(len(package.namelist()), 7)

    def test_review_shows_default_score_and_supports_annotated_yaksh_figures(self):
        data = dump_questions([{'format': HEADER, 'description': 'Review', 'type': 'essay'}])
        preview = self.upload(data)
        self.assertEqual(preview.data['items'][0]['points'], 10)
        raw = YAKSH.replace(b'files: []', b'files: [[file.png, false]]')
        attachments = [('additional_files/file.png', image_bytes())]
        self.assertEqual(self.upload(archive(raw, attachments), name='yaksh.zip').status_code, 400)
        reviewed = archive(raw + b'figure_alt: Map\n', attachments)
        preview = self.upload(reviewed, name='yaksh.zip')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['items'][0]['figure_alt'], 'Map')
        self.assertFalse(QuestionFigure.objects.exists())
