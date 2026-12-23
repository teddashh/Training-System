"""Portable question-bank records and the data-only subset of Yaksh dumps."""

import base64
import hashlib
import re
import stat
import uuid
import zlib
from html import escape, unescape
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from django.core import signing
from django.db import transaction
from django.http import Http404, HttpResponse
from django.utils.html import strip_tags
from PIL import Image
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import has_exams
from .bank_yaml import MAX_TEXT, dump_questions, load_questions
from .exam_files import MAX_FILES, validated_file
from .figures import MAX_INPUT, process_figure
from .i18n import current_locale, translate
from .models import AuditEvent, BankQuestion, QuestionAttachment, QuestionFigure, User
from .serializers import BankQuestionSerializer, QuestionSerializer
from .services import audit

BANK = 'training-bank/1'
MAX_UPLOAD = 12 * 1024 * 1024
MAX_IMAGES = 40
MAX_PIXELS = 40_000_000
SALT = 'question-bank-preview-v1'
INVALID = 'Upload a valid YAML or ZIP question file with 1–200 questions.'
INVALID_ITEM = 'Check the question type, answers, points and metadata.'
INVALID_IMAGE = 'Include one PNG, JPEG or WebP per question in the ZIP and provide alternative text.'
REVIEW = 'Preview this file again before importing.'
NEEDS_BANK = 'Use the bank format to preserve these questions and grading rules.'
NEEDS_ZIP = 'Choose ZIP to include question figures.'
TOO_LARGE = 'The package exceeds 12 MiB, 2 MiB of YAML, 40 images or 40 megapixels.'
FIELDS = set(BankQuestionSerializer.Meta.fields) - {'id', 'updated_at'}


def _unpack(data, filename):
    """Only read declared, size-bounded members in memory. Never extract."""
    if len(data) > MAX_UPLOAD:
        raise ValidationError(translate(TOO_LARGE))
    images = {}
    ext = PurePosixPath(filename).suffix.casefold()
    try:
        if ext in ('.yaml', '.yml'):
            return load_questions(data), images
        if ext != '.zip':
            raise ValueError
        seen = set()
        yaml = None
        with ZipFile(BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > MAX_IMAGES + 3 or sum(m.file_size for m in members) > MAX_UPLOAD:
                raise ValidationError(translate(TOO_LARGE))
            for entry in members:
                name = entry.orig_filename
                path = PurePosixPath(name)
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if (not name or name != entry.filename or path.is_absolute() or '..' in path.parts
                        or name.casefold() in seen or re.search(r'[\\:\x00-\x1f\x7f]', name)
                        or entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                    raise ValueError
                seen.add(name.casefold())
                if entry.is_dir():
                    if name not in ('figures/', 'additional_files/') or mode not in (0, stat.S_IFDIR):
                        raise ValueError
                    continue
                if path.as_posix() != name or mode not in (0, stat.S_IFREG):
                    raise ValueError
                suffix = path.suffix.casefold()
                if len(path.parts) == 1 and suffix in ('.yaml', '.yml') and yaml is None:
                    if entry.file_size > MAX_TEXT:
                        raise ValidationError(translate(TOO_LARGE))
                    yaml = archive.read(entry)
                elif (len(path.parts) == 2 and (
                    (path.parts[0] in ('figures', 'additional_files') and suffix in ('.png', '.jpg', '.jpeg', '.webp'))
                    or (path.parts[0] == 'attachments' and re.fullmatch(r'[1-9][0-9]?', path.name))
                )):
                    if entry.file_size > MAX_INPUT or len(images) >= MAX_IMAGES:
                        raise ValidationError(translate(TOO_LARGE))
                    images[name] = archive.read(entry)
                else:
                    raise ValueError
        if not yaml:
            raise ValueError
        return load_questions(yaml), images
    except (ValueError, BadZipFile, OSError, RuntimeError, EOFError, OverflowError, zlib.error) as exc:
        raise ValidationError(translate(INVALID)) from exc


def convert_question(data):
    """Adapt Yaksh Question.dump_questions JSON-equivalent records.

    Preserve choice, string, integer and per-answer absolute-tolerance semantics.
    Arrange records require explicit correct_order indexes because Yaksh's
    export omits testcase IDs and does not guarantee their database ordering.
    """
    kind = data.get("type")
    kinds = {
        "mcq": "single",
        "mcc": "multiple",
        "integer": "integer",
        "float": "numeric",
        "arrange": "ordering",
        "string": "short",
    }
    if kind not in kinds:
        raise ValueError(
            f"Unsupported Yaksh type: {kind}. Supported types: mcq, mcc, string, integer, float, arrange."
        )
    if data.get('partial_grading'):
        raise ValueError("Use the bank format to preserve partial credit.")
    cases = data.get("testcase", [])
    if (
        not isinstance(cases, list)
        or not cases
        or any(not isinstance(case, dict) for case in cases)
    ):
        raise ValueError("Provide a non-empty testcase list.")
    result = {
        "description": unescape(
            strip_tags(data.get("description") or data.get("summary", ""))
        ),
        "type": kinds[kind],
        "points": data.get("points", 1),
        "options": [],
        "solution": [],
    }
    if kind in ("mcq", "mcc", "arrange"):
        result["options"] = [unescape(strip_tags(c["options"])) for c in cases]
        if kind == "arrange":
            if "correct_order" not in data:
                raise ValueError(
                    "Arrange questions require reviewed correct_order indexes; the original export omits reliable ordering metadata."
                )
            result["solution"] = data["correct_order"]
        else:
            result["solution"] = [
                i for i, c in enumerate(cases) if c.get("correct") is True
            ]
    elif kind == "string":
        # Answers are plain text: preserve capitalization, spaces and line breaks.
        # Missing/unknown source modes require review rather than guessed grading.
        if any(case.get("string_check") not in ("lower", "exact") for case in cases):
            raise ValueError(
                "String testcases require an explicit lower or exact string_check."
            )
        result["solution"] = [case["correct"] for case in cases]
        result["answer_matching"] = [case["string_check"] for case in cases]
    else:
        result["solution"] = [str(c["correct"]) for c in cases]
        if kind == "float":
            result["answer_tolerances"] = [
                str(c.get("error_margin") or 0) for c in cases
            ]
    for field in ("figure", "figure_alt", "figure_caption", "grading_guide"):
        if field in data:
            result[field] = data[field]
    serializer = QuestionSerializer(data=result)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _question(record):
    if record.get('format') == BANK:
        if set(record) - FIELDS - {'format'}:
            raise ValueError
        return {key: value for key, value in record.items() if key != 'format'}

    if ('format' in record or 'figure' in record or record.get('partial_grading')
            or record.get('grade_assignment_upload') or type(record.get('active', True)) is not bool):
        raise ValueError
    kind = record.get('type')
    if kind not in ('mcq', 'mcc', 'integer', 'float', 'arrange', 'string'):
        raise ValidationError(translate('Unsupported Yaksh evaluator. Code and file submissions cannot be imported.'))
    if kind == 'arrange' and 'correct_order' not in record:
        raise ValidationError(translate('Provide reviewed zero-based correct_order indexes for arrange questions.'))
    cases = record.get('testcase')
    if not isinstance(cases, list) or len(cases) > 20:
        raise ValueError
    expected = ('mcq' if kind == 'mcc' else kind) + 'testcase'
    for case in cases:
        if not isinstance(case, dict) or case.get('test_case_type', expected) != expected:
            raise ValueError
        if kind in ('mcq', 'mcc') and type(case.get('correct')) is not bool:
            raise ValueError
    source = {k: record[k] for k in ('type', 'points', 'description', 'summary', 'testcase', 'correct_order') if k in record}
    item = convert_question(source)
    item.update(tags=record.get('tags', []), archived=not record.get('active', True))
    if record.get('language') in ('en', 'zh-TW', 'es'):
        item['language'] = record['language']
    files = record.get('files', [])
    if files:
        if (not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], list)
                or len(files[0]) != 2 or not isinstance(files[0][0], str) or files[0][1] is not False):
            raise ValidationError(translate(INVALID_IMAGE))
        item.update(figure='additional_files/' + files[0][0], figure_alt=record.get('figure_alt', ''),
                    figure_caption=record.get('figure_caption', ''))
    return item


def _first_message(detail):
    if isinstance(detail, dict):
        return _first_message(next(iter(detail.values())))
    if isinstance(detail, list):
        return _first_message(detail[0])
    return str(detail)


def _thumbnail(figure):
    output = BytesIO()
    with Image.open(BytesIO(bytes(figure.data))) as image:
        image.thumbnail((160, 120))
        image.save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


@transaction.atomic
def prepare_questions(data, filename, owner, *, preview):
    rows, images = _unpack(data, filename)
    figures, thumbnails, prepared = {}, {}, []
    attachments = {}
    pixels = 0
    for index, record in enumerate(rows, 1):
        try:
            item = _question(record)
            path = item.pop('figure', None)
            if path is not None:
                if not isinstance(path, str) or path not in images or path.startswith('attachments/'):
                    raise ValidationError(translate(INVALID_IMAGE))
                if path not in figures:
                    raw = images[path]
                    figure = QuestionFigure.objects.defer(None).filter(sha256=hashlib.sha256(raw).hexdigest()).first()
                    if figure is None:
                        figure = process_figure(raw, created_by=owner)
                    pixels += figure.width * figure.height
                    if pixels > MAX_PIXELS:
                        raise ValidationError(translate(TOO_LARGE))
                    figures[path] = figure
                    if preview:
                        thumbnails[path] = _thumbnail(figure)
                item['figure'] = figures[path].key
            if entries := item.get('attachments'):
                if not isinstance(entries, list) or len(entries) > MAX_FILES:
                    raise ValueError
                item['attachments'] = []
                for entry in entries:
                    ref = entry['path']
                    if (not ref.startswith('attachments/') or ref not in images
                            or type(entry['hidden']) is not bool or not isinstance(entry['name'], str)):
                        raise ValueError
                    if ref not in attachments:
                        name, content = validated_file(entry['name'], images[ref])
                        attachments[ref] = QuestionAttachment.objects.create(
                            name=name, size=len(content), data=content, owner=owner, hidden=entry['hidden']).metadata()
                    metadata = attachments[ref]
                    if entry != {'name': metadata['name'], 'hidden': metadata['hidden'], 'path': ref}:
                        raise ValueError
                    item['attachments'].append(metadata)
            serializer = BankQuestionSerializer(data=item, context={'attachment_owner': owner})
            serializer.is_valid(raise_exception=True)
            values = serializer.validated_data
            if preview:
                values.setdefault('points', BankQuestion._meta.get_field('points').get_default())
                values.pop('figure', None)
                if path:
                    values['thumbnail'] = thumbnails[path]
            prepared.append(values)
        except (ValueError, OverflowError, TypeError, KeyError, AttributeError, ValidationError) as exc:
            reason = _first_message(exc.detail) if isinstance(exc, ValidationError) else translate(INVALID_ITEM)
            raise ValidationError(translate('Question {number} — {reason}', number=index, reason=reason)) from exc
    if images.keys() != figures.keys() | attachments.keys():
        raise ValidationError(translate(INVALID_IMAGE))
    if preview:
        # The image pipeline uses the same immutable model for validation.
        # This savepoint discards any newly sanitized images before returning.
        transaction.set_rollback(True)
    return prepared


def _yaksh(question):
    kind = {'single': 'mcq', 'multiple': 'mcc', 'short': 'string', 'integer': 'integer', 'numeric': 'float'}.get(question['type'])
    if (not kind or question.get('figure') or question.get('attachments') or question.get('partial_grading')
            or 'normalized' in question.get('answer_matching', [])):
        raise ValidationError(translate(NEEDS_BANK))
    answers = question['solution']
    if ((kind == 'string' and len(question.get('answer_matching', [])) != len(answers))
            or (kind == 'float' and len(question.get('answer_tolerances', [])) != len(answers))):
        raise ValidationError(translate(NEEDS_BANK))
    if kind in ('mcq', 'mcc'):
        cases = [{'test_case_type': 'mcqtestcase', 'options': escape(option, quote=False), 'correct': i in answers}
                 for i, option in enumerate(question['options'])]
    else:
        cases = [{'test_case_type': kind + 'testcase', 'correct': answer} for answer in answers]
        for i, case in enumerate(cases):
            if kind == 'string':
                case['string_check'] = question['answer_matching'][i]
            if kind == 'float':
                case['error_margin'] = question['answer_tolerances'][i]
    # Yaksh displays rich text. Escape bank text once, including literal HTML entities.
    description = escape(question['description'], quote=False)
    return {'summary': description[:100], 'type': kind, 'language': 'python',
            'description': description, 'points': question['points'], 'testcase': cases,
            'active': not question.get('archived', False), 'tags': question.get('tags', []), 'files': []}


def _template(schema):
    common = {'points': 5, 'language': current_locale()}
    choices = [translate('Company portal'), translate('Personal email'), translate('Internal help desk')]
    rows = [
        {'type': 'single', 'description': translate('Where do you open a support ticket?'),
         'options': choices, 'solution': [2]},
        {'type': 'multiple', 'description': translate('Select both approved channels.'),
         'options': choices, 'solution': [0, 2]},
        {'type': 'short', 'description': translate('Enter the reference code AB-12.'),
         'solution': ['AB-12'], 'answer_matching': ['exact']},
        {'type': 'integer', 'description': translate('How many items are in two boxes of six?'), 'solution': ['12']},
        {'type': 'numeric', 'description': translate('Enter half of 9.'), 'solution': ['4.5'], 'answer_tolerances': ['0.01']},
    ]
    if schema == 'bank':
        rows += [
            {'type': 'ordering', 'description': translate('Put the ticket steps in order.'),
             'options': [translate('Resolve'), translate('Open'), translate('Close')], 'solution': [1, 0, 2]},
            {'type': 'essay', 'description': translate('Describe a service interruption.'),
             'grading_guide': translate('Include the time, impact and action taken.')},
        ]
    return [{**common, **row} for row in rows]


def _selected(queryset, ids, kind):
    if not re.fullmatch(r'[1-9][0-9]{0,17}(?:,[1-9][0-9]{0,17}){0,199}', ids):
        raise ValidationError(translate('Select 1–200 different questions.'))
    keys = [int(raw) for raw in ids.split(',')]
    if len(set(keys)) != len(keys):
        raise ValidationError(translate('Select 1–200 different questions.'))
    selected = queryset.filter(pk__in=keys).in_bulk()
    if set(selected) != set(keys):
        raise Http404
    rows, paths, files = [], {}, {}
    pixels = total_bytes = 0
    for key in keys:
        row = selected[key]
        item = {field: getattr(row, field) for field in sorted(FIELDS - {'figure'})}
        if row.attachments:
            if kind != 'zip':
                raise ValidationError(translate('Choose ZIP to include question attachments.'))
            item['attachments'] = []
            for attachment in row.attachments:
                key_id = uuid.UUID(attachment['key'])
                if key_id not in files:
                    total_bytes += attachment['size']
                    if total_bytes > MAX_UPLOAD or len(files) + len(paths) >= MAX_IMAGES:
                        raise ValidationError(translate(TOO_LARGE))
                    files[key_id] = f'attachments/{len(files) + 1}'
                item['attachments'].append({'name': attachment['name'], 'hidden': attachment['hidden'],
                                            'path': files[key_id]})
        if row.figure_id:
            if kind != 'zip':
                raise ValidationError(translate(NEEDS_ZIP))
            extension = row.figure.content_type.split('/')[-1]
            name = f'figures/{row.figure.sha256}.{extension}'
            if row.figure_id not in paths:
                pixels += row.figure.width * row.figure.height
                total_bytes += row.figure.size
                if (pixels > MAX_PIXELS or len(paths) + len(files) >= MAX_IMAGES or row.figure.size > MAX_INPUT
                        or total_bytes > MAX_UPLOAD):
                    raise ValidationError(translate(TOO_LARGE))
                paths[row.figure_id] = name
            item['figure'] = name
        rows.append(item)
    # Load the immutable blobs only after all rows have passed scope and size checks.
    blobs = QuestionFigure.objects.filter(pk__in=paths).values_list('pk', 'data')
    images = {paths[pk]: bytes(blob) for pk, blob in blobs}
    if files:
        blobs = QuestionAttachment.objects.filter(pk__in=files).values_list('pk', 'data')
        images.update({files[pk]: bytes(blob) for pk, blob in blobs})
    return rows, images


def download(queryset, params):
    mode, kind, schema = params.get('mode'), params.get('kind', 'yaml'), params.get('schema', 'bank')
    if kind not in ('yaml', 'zip') or schema not in ('bank', 'yaksh') or mode not in ('template', 'export'):
        raise ValidationError(translate(INVALID))
    rows, images = (_template(schema), {}) if mode == 'template' else _selected(queryset, params.get('ids', ''), kind)
    records = [_yaksh(row) if schema == 'yaksh' else {'format': BANK, **row} for row in rows]
    payload = dump_questions(records)
    if len(payload) > MAX_TEXT or len(payload) + sum(map(len, images.values())) > MAX_UPLOAD:
        raise ValidationError(translate(TOO_LARGE))
    if kind == 'zip':
        stream = BytesIO()
        with ZipFile(stream, 'w', ZIP_DEFLATED) as zipped:
            zipped.writestr('questions_dump.yaml', payload)
            for name, data in images.items():
                zipped.writestr(name, data)
        payload = stream.getvalue()
        if len(payload) > MAX_UPLOAD:
            raise ValidationError(translate(TOO_LARGE))
    return HttpResponse(payload, content_type='application/zip' if kind == 'zip' else 'application/yaml', headers={
        'Content-Disposition': f'attachment; filename="{schema}-{mode}.{kind}"',
        'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store',
    })


@transaction.atomic
def import_questions(request):
    if not isinstance(request.data, dict):
        raise ValidationError(translate(INVALID))
    mode, upload = request.data.get('mode'), request.FILES.get('file')
    if mode not in ('preview', 'apply') or not upload or len(request.FILES.getlist('file')) != 1:
        raise ValidationError(translate(INVALID))
    data = upload.read(MAX_UPLOAD + 1)
    evidence = {'user': request.user.pk, 'sha256': hashlib.sha256(data).hexdigest()}
    if mode == 'preview':
        questions = prepare_questions(data, upload.name, request.user, preview=True)
        token = signing.dumps({**evidence, 'id': uuid.uuid4().hex}, salt=SALT)
        return Response({'items': questions, 'token': token}, headers={'Cache-Control': 'private, no-store'})
    try:
        proof = signing.loads(request.data.get('token', ''), salt=SALT, max_age=900)
    except (signing.BadSignature, TypeError, ValueError) as exc:
        raise ValidationError(translate(REVIEW)) from exc
    if any(proof.get(key) != value for key, value in evidence.items()):
        raise ValidationError(translate(REVIEW))
    owner = User.objects.select_for_update().get(pk=request.user.pk)
    if not owner.is_active or not has_exams(owner):
        raise PermissionDenied()
    if AuditEvent.objects.filter(actor=owner, action='question_bank.imported', target=proof['id']).exists():
        return Response({'detail': translate(REVIEW)}, status=409)
    values = prepare_questions(data, upload.name, owner, preview=False)
    BankQuestion.objects.bulk_create(BankQuestion(owner=owner, **row) for row in values)
    audit(owner, 'question_bank.imported', proof['id'], {'count': len(values)})
    return Response({'count': len(values)}, status=201)
