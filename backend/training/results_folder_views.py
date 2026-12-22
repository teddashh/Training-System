"""System-administrator API; only the explicit test performs SMB within a request."""
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from . import results_folder as folders
from . import runtime_settings as config
from .access import system_admin
from .i18n import translate
from .models import Exam, PassedResultFolder, ResultsFolderAccount
from .services import audit


class ResultsFolderAdministrator(BasePermission):
    def has_permission(self, request, view):
        if not folders.available():
            raise Http404
        return system_admin(request.user)


def rule_payload(rule):
    return {'id': rule.pk, 'exam': {'id': rule.exam_id, 'title': rule.exam.title, 'record_id': rule.exam.record_id},
                'folder': rule.folder, 'file_name': rule.file_name, 'rows': rule.rows,
                'written_at': rule.written_at, 'error': translate(folders.MESSAGES[rule.error]) if rule.error else '',
                'retry_at': rule.retry_at}


def payload():
    row = ResultsFolderAccount.objects.filter(pk=1).first()
    # A password that can no longer be read (the encryption key changed) counts as not saved.
    return {'account': row.account if row else '', 'password_set': bool(row and config.decrypt(row.password)),
                'refused': bool(row and row.refused),
                'rules': [rule_payload(rule) for rule in PassedResultFolder.objects.select_related('exam').order_by('pk')]}


@api_view(['GET', 'PUT'])
@permission_classes([ResultsFolderAdministrator])
def detail(request):
    if request.method == 'GET':
        return Response(payload())
    account = folders.validate_account(request.data.get('account'))
    password = request.data.get('password', '')
    if not isinstance(password, str) or len(password) > 256:
        raise ValidationError(translate('Check the required fields.'))
    with transaction.atomic():
        ResultsFolderAccount.objects.get_or_create(pk=1)
        row = ResultsFolderAccount.objects.select_for_update().get(pk=1)
        if password:
            try:
                row.password = config.encrypt(password)
            except (ValueError, TypeError, UnicodeError):
                raise ValidationError(translate('The encryption key is invalid.')) from None
        if not config.decrypt(row.password):
            raise ValidationError(translate('Enter the password again.'))
        row.account, row.refused, row.updated_by = account, False, request.user
        row.save()
        PassedResultFolder.objects.update(retry_at=None, failures=0)
        audit(request.user, 'results_folder.account', '')
    return Response(payload())


@api_view(['POST'])
@permission_classes([ResultsFolderAdministrator])
def test(request):
    folder = folders.validate_folder(request.data.get('folder'))
    with transaction.atomic():
        # The row lock spans the network call: concurrent clicks cannot authenticate twice.
        ResultsFolderAccount.objects.get_or_create(pk=1)
        row = ResultsFolderAccount.objects.select_for_update().get(pk=1)
        now = timezone.now()
        if row.tested_at and row.tested_at > now - timedelta(seconds=10):
            return Response({'detail': translate('Wait a moment before the next test.')}, status=429)
        row.tested_at = now
        row.save(update_fields=['tested_at'])
        password = config.decrypt(row.password)
        if not row.account or not password:
            return Response({'detail': translate('Enter the password again.')}, status=400)
        try:
            folders.writer.test_folder(folder, row.account, password)
        except folders.writer.FolderError as error:
            if error.code == 'refused':
                row.refused = True
                row.save(update_fields=['refused'])
            audit(request.user, 'results_folder.test', '', {'code': error.code})
            return Response({'detail': translate(folders.MESSAGES[error.code])}, status=400)
        row.refused = False
        row.save(update_fields=['refused'])
        audit(request.user, 'results_folder.test', '', {'code': ''})
    return Response({'ok': True})


@api_view(['POST'])
@permission_classes([ResultsFolderAdministrator])
def rules(request):
    folder = folders.validate_folder(request.data.get('folder'))
    exam_id = request.data.get('exam')
    if type(exam_id) is not int or exam_id < 1:
        raise ValidationError(translate('Check the required fields.'))
    exam = get_object_or_404(Exam, pk=exam_id)
    try:
        with transaction.atomic():
            rule = PassedResultFolder.objects.create(exam=exam, folder=folder, created_by=request.user)
            audit(request.user, 'results_folder.rule.create', rule.pk, {'exam': exam.pk})
    except IntegrityError:
        if not PassedResultFolder.objects.filter(exam=exam).exists():
            raise
        raise ValidationError(translate('This exam already has a folder.')) from None
    return Response(rule_payload(rule), status=201)


@api_view(['DELETE'])
@permission_classes([ResultsFolderAdministrator])
@transaction.atomic
def remove_rule(request, rule_id):
    rule = get_object_or_404(PassedResultFolder.objects.select_for_update(), pk=rule_id)
    audit(request.user, 'results_folder.rule.delete', rule.pk, {'exam': rule.exam_id})
    rule.delete()
    return Response(status=204)


@api_view(['POST'])
@permission_classes([ResultsFolderAdministrator])
@transaction.atomic
def write_again(request, rule_id):
    rule = get_object_or_404(PassedResultFolder.objects.select_for_update(), pk=rule_id)
    rule.content_hash, rule.failures, rule.retry_at = '', 0, None
    rule.save(update_fields=['content_hash', 'failures', 'retry_at'])
    audit(request.user, 'results_folder.rule.write', rule.pk, {'exam': rule.exam_id})
    return Response(status=202)
