"""Private data-only attachments and submitted work. Never expose a media URL."""

import base64
import json
import re
import secrets
import stat
import unicodedata
import zlib
from contextlib import ExitStack
from datetime import timedelta
from io import BytesIO
from pathlib import PurePosixPath
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from django.conf import settings
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .access import has_exams, require_results, scope_q
from .figures import MAX_INPUT, clean_image
from .i18n import translate
from .models import AnswerFile, Attempt, Exam, PreservedAnswerFile, QuestionAttachment
from .services import audit, available_question_count, check_invite, hash_token
from .views import accessible_attempt

MAX_FILES = 10
INVALID = 'Choose a PDF, UTF-8 TXT or CSV, PNG, JPEG or WebP file up to 5 MiB.'
INVALID_ZIP = 'Use a flat ZIP of 1–10 supported files, at most 5 MiB combined.'
IMAGES = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}


def validated_file(name, data):
    name = unicodedata.normalize('NFC', name)
    ext = PurePosixPath(name).suffix.lower()
    if (not 0 < len(data) <= MAX_INPUT or len(name) > 120 or name.startswith(('.', ' '))
            or re.search(r'[\\/:"<>|*?]', name) or any(unicodedata.category(c).startswith('C') for c in name)
            or re.match(r'(?i)^(con|prn|aux|nul|com[1-9]|lpt[1-9])\.', name)):
        raise ValidationError(translate(INVALID))
    if ext in IMAGES:
        data, fmt, *_ = clean_image(data)
        valid = fmt == IMAGES[ext] and len(data) <= MAX_INPUT
    elif ext == '.pdf':
        valid = data.startswith(b'%PDF-') and data.rstrip().endswith(b'%%EOF')
    elif ext in ('.txt', '.csv'):
        try:
            valid = '\x00' not in data.decode('utf-8')
        except UnicodeDecodeError:
            valid = False
    else:
        valid = False
    if not valid:
        raise ValidationError(translate(INVALID))
    return name, data


def read_upload(request, *, expand=False):
    files = request.FILES.getlist('file')
    if len(files) != 1 or not 0 < files[0].size <= MAX_INPUT:
        raise ValidationError(translate(INVALID))
    upload = files[0]
    data = upload.read(MAX_INPUT + 1)
    if not expand or not upload.name.lower().endswith('.zip'):
        return [validated_file(upload.name, data)]
    try:
        with ZipFile(BytesIO(data)) as package:
            entries = package.infolist()
            if not 1 <= len(entries) <= MAX_FILES or sum(e.file_size for e in entries) > MAX_INPUT:
                raise ValueError
            result, seen = [], set()
            total = 0
            for entry in entries:
                if (entry.orig_filename != entry.filename or entry.flag_bits & 1
                        or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG)
                        or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)):
                    raise ValueError
                name, content = validated_file(entry.filename, package.read(entry))
                total += len(content)
                if name.casefold() in seen or total > MAX_INPUT:
                    raise ValueError
                result.append((name, content))
                seen.add(name.casefold())
            return result
    except (ValueError, RuntimeError, NotImplementedError, BadZipFile, EOFError, zlib.error):
        raise ValidationError(translate(INVALID_ZIP)) from None


def download(row):
    response = HttpResponse(bytes(row.data), content_type='application/octet-stream')
    response['Content-Disposition'] = content_disposition_header(True, row.name)
    response['X-Content-Type-Options'] = 'nosniff'
    response['Content-Security-Policy'] = "default-src 'none'; sandbox"
    response['Cross-Origin-Resource-Policy'] = 'same-origin'
    response['Cache-Control'] = 'private, no-store'
    return response


@api_view(['POST'])
def author_upload(request):
    if not has_exams(request.user):
        raise PermissionDenied()
    hidden = request.data.get('hidden', 'false')
    if hidden not in ('true', 'false'):
        raise ValidationError(translate(INVALID))
    uploads = read_upload(request, expand=True)
    with transaction.atomic():
        rows = QuestionAttachment.objects.bulk_create([
            QuestionAttachment(owner=request.user, name=name, data=data, size=len(data), hidden=hidden == 'true')
            for name, data in uploads
        ])
        audit(request.user, 'question.attachment', rows[0].pk, {'count': len(rows), 'hidden': rows[0].hidden})
        return Response([row.metadata() for row in rows], status=201)


@never_cache
@api_view(['GET'])
def author_file(request, key):
    return download(get_object_or_404(QuestionAttachment.objects.filter(scope_q(request.user, 'exams')), pk=key))


def current_question(attempt, qid, run):
    if (attempt.status != 'in_progress' or attempt.deadline <= timezone.now()
            or (attempt.style == 'internal' and not attempt.reopen_count and (not run or run != attempt.run))):
        raise PermissionDenied()
    for question in attempt.snapshot[:available_question_count(attempt)]:
        if question['id'] == qid:
            return question
    raise Http404


@never_cache
@api_view(['GET'])
@permission_classes([AllowAny])
def attempt_attachment(request, pk, qid, key):
    attempt = get_object_or_404(Attempt.objects.select_related('identity', 'exam'), pk=pk)
    accessible_attempt(request, attempt)
    question = current_question(attempt, qid, request.headers.get('X-Attempt-Run'))
    if not any(row['key'] == str(key) for row in question.get('attachments', [])):
        raise Http404
    return download(get_object_or_404(QuestionAttachment, pk=key, hidden=False))


def answer_question(attempt, qid, run, reopen):
    question = current_question(attempt, qid, run)
    if str(attempt.reopen_count) != str(reopen):
        raise PermissionDenied()
    if question['type'] != 'essay' or not question.get('allow_file_upload'):
        raise Http404


def candidate(request, pk, qid, *, lock=False):
    attempts = Attempt.objects.select_related('identity', 'exam')
    if lock:
        attempts = attempts.select_for_update(of=('self',))
    attempt = get_object_or_404(attempts, pk=pk)
    accessible_attempt(request, attempt)
    answer_question(attempt, qid, request.headers.get('X-Attempt-Run'), request.headers.get('X-Attempt-Reopen', '0'))
    return attempt


def save_answer(slot, upload, source):
    slot.name, slot.data = upload
    slot.token_hash = slot.expires_at = None
    slot.uploaded_at = timezone.now()
    if slot.uploaded_at >= slot.attempt.deadline:
        raise PermissionDenied()
    slot.save()
    audit(slot.attempt.identity.user, 'attempt.file_saved', slot.attempt_id,
          {'question': slot.question_id, 'source': source})
    return {'name': slot.name, 'uploaded_at': slot.uploaded_at}


@never_cache
@csrf_protect
@api_view(['GET', 'POST', 'DELETE'])
@permission_classes([AllowAny])
def answer_file(request, pk, qid):
    attempt = candidate(request, pk, qid)
    if request.method == 'GET':
        return download(get_object_or_404(attempt.answer_files, question_id=qid, uploaded_at__isnull=False))
    # Validate bounded bytes before taking a lock. Recheck admission and clock under the submission lock.
    upload = read_upload(request)[0] if request.method == 'POST' else None
    with transaction.atomic():
        attempt = candidate(request, pk, qid, lock=True)
        if request.method == 'DELETE':
            attempt.answer_files.filter(question_id=qid).delete()
            audit(attempt.identity.user, 'attempt.file_removed', attempt.pk, {'question': qid})
            return Response(status=204)
        slot, _ = AnswerFile.objects.defer('data').get_or_create(attempt=attempt, question_id=qid)
        return Response(save_answer(slot, upload, 'desktop'))


@never_cache
@api_view(['GET'])
def reviewer_file(request, pk, qid):
    attempt = get_object_or_404(Attempt.objects.select_related('exam'), pk=pk)
    require_results(request.user, attempt.exam)
    slot = get_object_or_404(AnswerFile, attempt=attempt, question_id=qid, uploaded_at__isnull=False,
                             attempt__status__in=['pending_review', 'graded'])
    audit(request.user, 'attempt.file_download', pk, {'question': qid})
    return download(slot)


@never_cache
@api_view(['GET'])
def submissions(request, pk):
    exam = get_object_or_404(Exam, pk=pk)
    require_results(request.user, exam)
    files = AnswerFile.objects.filter(attempt__exam=exam, attempt__status__in=['pending_review', 'graded'],
                                      uploaded_at__isnull=False).order_by('attempt_id', 'question_id')
    # A single ordered cursor avoids holding an entire class of BLOBs in Python memory.
    index = []
    with ExitStack() as resources:
        output = resources.enter_context(SpooledTemporaryFile(max_size=8 * 1024 * 1024))
        with ZipFile(output, 'w') as archive:
            rows = files.select_related('attempt__identity').only(
                'attempt__identity__label', 'attempt__number', 'question_id', 'name', 'data', 'uploaded_at')
            for row in rows.iterator(chunk_size=1):
                path = f'{row.attempt_id}/q{row.question_id}/{row.name}'
                archive.writestr(path, bytes(row.data))
                index.append({'path': path, 'participant': row.attempt.identity.label,
                              'attempt': row.attempt.number, 'uploaded_at': row.uploaded_at.isoformat()})
            if not index:
                raise Http404(translate('No submitted files for this exam.'))
            archive.writestr('submissions.json', json.dumps(index, ensure_ascii=False))
        output.seek(0)
        audit(request.user, 'exam.files_export', pk, {'count': len(index)})
        response = FileResponse(output, as_attachment=True, filename=f'exam-{pk}-submissions.zip',
                                content_type='application/zip', headers={'X-Content-Type-Options': 'nosniff'})
        resources.pop_all()  # FileResponse owns the stream until the download ends.
        return response


def qr_image(url):
    # Generate locally. No token or exam information goes to an external QR service.
    from PIL import Image
    from reportlab.graphics.barcode import qrencoder

    qr = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
    qr.addData(url)
    qr.make()
    n = qr.getModuleCount()
    pixels = Image.new('1', (n + 8, n + 8), 1)
    for y in range(n):
        for x in range(n):
            if qr.isDark(y, x):
                pixels.putpixel((x + 4, y + 4), 0)
    output = BytesIO()
    pixels.resize(((n + 8) * 6,) * 2, Image.Resampling.NEAREST).save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


@never_cache
@csrf_protect
@api_view(['GET', 'POST', 'DELETE'])
@permission_classes([AllowAny])
@transaction.atomic
def phone_grant(request, pk, qid):
    attempt = candidate(request, pk, qid, lock=request.method != 'GET')
    if attempt.exam.seb_mode != 'off':
        raise PermissionDenied()
    slots = attempt.answer_files.filter(question_id=qid).defer('data')
    if request.method == 'GET':
        slot = slots.first()
        return Response({
            'pending': bool(slot and slot.token_hash and slot.expires_at > timezone.now()
                            and slot.run == attempt.run and slot.reopen_count == attempt.reopen_count),
            'file': {'name': slot.name, 'uploaded_at': slot.uploaded_at} if slot and slot.uploaded_at else None,
        })
    if request.method == 'DELETE':
        slots.update(token_hash=None, expires_at=None)
        return Response(status=204)
    token = secrets.token_urlsafe(32)
    url = f'{settings.APP_ORIGIN}{settings.APP_BASE_PATH}/upload-answer#{token}'
    expires = min(attempt.deadline, timezone.now() + timedelta(minutes=5))
    AnswerFile.objects.defer('data').update_or_create(
        attempt=attempt, question_id=qid, defaults={
            'token_hash': hash_token(token), 'expires_at': expires, 'run': attempt.run,
            'reopen_count': attempt.reopen_count,
        })
    return Response({'url': url, 'code': qr_image(url), 'expires_at': expires})


@never_cache
@csrf_protect
@api_view(['POST'])
@permission_classes([AllowAny])
def phone_upload(request):
    token = request.data.get('token') if isinstance(request.data, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{43}', token):
        raise Http404
    slots = AnswerFile.objects.filter(token_hash=hash_token(token)).defer('data')
    ticket = get_object_or_404(slots, expires_at__gt=timezone.now())
    upload = read_upload(request)[0]
    with transaction.atomic():
        # Match submission/restart lock order. One use even if two phones race on the same code.
        attempt = get_object_or_404(Attempt.objects.select_for_update(of=('self',)).select_related(
            'identity__user', 'invitation', 'exam'), pk=ticket.attempt_id)
        if attempt.exam.seb_mode != 'off':
            raise PermissionDenied()
        slot = get_object_or_404(slots, pk=ticket.pk, expires_at__gt=timezone.now())
        answer_question(attempt, slot.question_id, slot.run, slot.reopen_count)
        if attempt.invitation_id:
            check_invite(attempt.invitation)
        elif not attempt.identity.user_id or not attempt.identity.user.is_active:
            raise PermissionDenied()
        if not slots.filter(pk=slot.pk, expires_at__gt=timezone.now()).update(token_hash=None):
            raise Http404
        slot.attempt = attempt
        save_answer(slot, upload, 'phone')
        return Response(status=204)



@never_cache
@api_view(['GET'])
def preserved_file(request, pk, record_id, qid):
    attempt = get_object_or_404(Attempt.objects.select_related('exam'), pk=pk)
    require_results(request.user, attempt.exam)
    slot = get_object_or_404(PreservedAnswerFile, reopening_id=record_id,
                             reopening__attempt=attempt, question_id=qid)
    audit(request.user, 'attempt.file_download', pk, {'question': qid, 'reopening': str(record_id)})
    return download(slot)
