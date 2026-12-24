"""Per-exam Safe Exam Browser policies. No client settings or secrets in exam snapshots."""

import gzip
import hashlib
import hmac
import json
import os
import plistlib
import re
import zlib
from io import BytesIO

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .access import manages_exam, require_exam
from .i18n import translate
from .models import Attempt, Exam, ExamBrowserProfile
from .runtime_settings import decrypt, encrypt
from .services import audit, in_exam_audience, require_guest_eligible

LIMIT = 1024 * 1024
INVALID = "Use a password-protected exam .seb file up to 1 MiB and its 64-character Config Key."


def launch_url(exam):
    return f'{settings.APP_ORIGIN}{settings.APP_BASE_PATH}/seb/{exam.pk}'


def generated(exam):
    # Flat, ASCII, scalar settings only. Keep the substitutions in config_key in sync.
    return {
        'startURL': launch_url(exam),
        'sebConfigPurpose': 0,
        'sendBrowserExamKey': True,
        'browserWindowWebView': 3,
        'allowDownUploads': True,
        'allowUploads': True,
        'allowDownloads': True,
        'allowSwitchToApplications': False,
        'enableJavaScript': True,
        'allowPreferencesWindow': False,
    }


@sensitive_variables()
def custom_profile(request):
    files = request.FILES.getlist('file')
    key = request.data.get('config_key', '')
    if (not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', key)
            or len(files) != 1 or not files[0].name.lower().endswith('.seb')
            or not 0 < files[0].size <= LIMIT):
        raise ValidationError(translate(INVALID))
    data = files[0].read(LIMIT + 1)
    # The SEB client owns decryption. Only accept bounded, password-protected exam envelopes,
    # never client reconfiguration files. Staff must test the contents in their SEB client.
    try:
        with gzip.GzipFile(fileobj=BytesIO(data)) as stream:
            envelope = stream.read(LIMIT + 1)
        if not 64 <= len(envelope) <= LIMIT or not envelope.startswith(b'pswd'):
            raise ValueError
    except (OSError, ValueError, EOFError, zlib.error):
        raise ValidationError(translate(INVALID)) from None
    return {'data': data, 'encrypted_key': encrypt(key.lower())}


@never_cache
@sensitive_post_parameters()
@api_view(['GET', 'POST'])
@sensitive_variables()
@transaction.atomic
def policy(request, pk):
    if os.getenv("DEMO_MODE", "").lower() == "true":
        raise PermissionDenied(translate("Safe Exam Browser is disabled in the demo. Never enter a Config Key here."))
    exams = Exam.objects.all()
    if request.method == 'POST':
        exams = exams.select_for_update(no_key=True)
    exam = get_object_or_404(exams, pk=pk)
    require_exam(request.user, exam)
    if request.method == 'POST':
        mode = request.data.get('mode') if isinstance(request.data, dict) else None
        if mode not in ('off', 'generated', 'custom'):
            raise ValidationError(translate('Choose a Safe Exam Browser policy.'))
        if str(request.data.get('revision')) != str(exam.seb_revision):
            return Response({'detail': translate('The browser policy changed. Reload before saving.')}, status=409)
        if Attempt.objects.filter(exam=exam, status='in_progress', deadline__gt=timezone.now()).exists():
            return Response({'detail': translate('Wait for active attempts to end before changing the browser policy.')},
                            status=409)
        if mode == 'custom':
            ExamBrowserProfile.objects.update_or_create(exam=exam, defaults=custom_profile(request))
        else:
            if request.FILES or 'config_key' in request.data:
                raise ValidationError(translate('Choose a Safe Exam Browser policy.'))
            ExamBrowserProfile.objects.filter(exam=exam).delete()
        exam.seb_mode = mode
        exam.seb_revision += 1
        exam.save(update_fields=['seb_mode', 'seb_revision'])
        audit(request.user, 'exam.updated', exam.pk, {'seb_mode': mode, 'seb_revision': exam.seb_revision})
    return Response({'mode': exam.seb_mode, 'revision': exam.seb_revision, 'launch_url': launch_url(exam)})


@never_cache
@api_view(['GET'])
@permission_classes([AllowAny])
def download(request, pk):
    from .invitation_rules import invitation_rules
    from .views import session_invite

    exam = get_object_or_404(Exam, pk=pk)
    if not manages_exam(request.user, exam):
        if not exam.published:
            raise PermissionDenied()
        rules = exam
        if not request.user.is_authenticated or not in_exam_audience(exam, request.user):
            if not request.session.get('guest_invitation'):
                raise PermissionDenied()
            inv = session_invite(request)
            if inv.exam_id != pk:
                raise PermissionDenied()
            if not Attempt.objects.filter(invitation=inv, exam=exam, status='in_progress',
                                          deadline__gt=timezone.now()).exists():
                require_guest_eligible(exam)
            rules = invitation_rules(inv)
        if rules.ends_at and rules.ends_at <= timezone.now():
            raise PermissionDenied()
    if exam.seb_mode == 'generated':
        data = plistlib.dumps(generated(exam))
    elif exam.seb_mode == 'custom':
        data = bytes(get_object_or_404(ExamBrowserProfile, exam=exam).data)
    else:
        raise Http404
    return HttpResponse(data, content_type='application/seb', headers={
        'Content-Disposition': f'attachment; filename="exam-{pk}.seb"',
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'; sandbox",
        'Cross-Origin-Resource-Policy': 'same-origin',
    })


@sensitive_variables()
def config_key(exam):
    if exam.seb_mode == 'generated':
        # SEB Config Key canonical serialization for the flat scalar profile above.
        ordered = dict(sorted(generated(exam).items(), key=lambda entry: entry[0].casefold()))
        payload = json.dumps(ordered, ensure_ascii=False, separators=(',', ':'))
        return hashlib.sha256(payload.encode('utf-8')).hexdigest()
    if exam.seb_mode == 'custom':
        encrypted = ExamBrowserProfile.objects.filter(exam=exam).values_list('encrypted_key', flat=True).first()
        return decrypt(encrypted)
    return ''


@sensitive_variables()
def require_seb(request, exam, *, attempt=None, restarting=None):
    """Verify the official request header or SEB's page-bound JS proof for native app requests."""
    if exam.seb_mode == 'off':
        return
    denied = PermissionDenied({
        'code': 'seb_required',
        'exam_id': str(exam.pk),
        'detail': translate('Open the current exam settings in Safe Exam Browser to continue.'),
    })
    if request is None:
        raise denied
    origin = settings.APP_ORIGIN + settings.APP_BASE_PATH
    proof = request.headers.get('X-SafeExamBrowser-ConfigKeyHash')
    if proof is not None:
        url = origin + request.get_full_path_info()
    else:
        # WKWebView exposes a key hashed with the document URL, not the fetch URL.
        # Only accept the associated same-origin page for the requested operation.
        proof = request.headers.get('X-Training-SEB-ConfigKeyHash', '')
        url = request.headers.get('Referer', '').split('#', 1)[0]
        if not url.startswith(origin + '/'):
            raise denied
        page = url[len(origin):].split('?', 1)[0]
        if attempt is not None:
            allowed = {f'/attempt/{attempt.pk}'}
        else:
            allowed = {'/exams', '/my-exams', '/invite', '/assignments', '/my-training', '/join'}
            if restarting:
                allowed.add(f'/attempt/{restarting.pk}')
        if page not in allowed:
            raise denied
    if not re.fullmatch(r'[0-9a-fA-F]{64}', proof):
        raise denied
    key = config_key(exam)
    if not re.fullmatch(r'[0-9a-f]{64}', key):
        raise denied
    expected = hashlib.sha256((url + key).encode('utf-8')).hexdigest()
    if not hmac.compare_digest(proof.lower(), expected):
        raise denied
