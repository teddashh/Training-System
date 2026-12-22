"""Passed-result folder policy, validation and the scheduler duty."""
import hashlib
import logging
import re
import unicodedata
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import results_folder_writer as writer
from .csv_exports import csv_bytes
from .exam_exports import PASSED_COLUMNS, collect_exam_passed_summary
from .i18n import translate
from .models import PassedResultFolder, ResultsFolderAccount
from .runtime_settings import decrypt, option, settings_snapshot

logger = logging.getLogger('training.results_folder')
FOLDER_MESSAGE = r'Enter a folder such as \\server\share\folder.'
IDENTITY_MESSAGE = ('Cannot export passed results: resolve missing or conflicting employee IDs '
                    'and e-mail addresses in the CSV report first.')
MESSAGES = {
    'unreachable': 'The server could not be reached.',
    'refused': 'The account or password was not accepted.',
    'missing': 'The folder was not found.',
    'denied': 'The account cannot write to this folder.',
    'failed': 'The file could not be written.',
    'identity': IDENTITY_MESSAGE,
}


def available():
    return not settings.ENVIRONMENT_LABEL and option('as400_results')


def control(value):
    return any(unicodedata.category(char).startswith('C') for char in value)


def validate_account(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or control(value):
        raise ValidationError(translate('Check the required fields.'))
    return value  # authoritative account text, including case/spacing


def validate_folder(value):
    if isinstance(value, str) and len(value) <= 400 and not control(value):
        value = value.replace('/', '\\').rstrip('\\')
        if value.startswith('\\\\'):
            parts = value[2:].split('\\')
            if (len(parts) >= 2 and re.fullmatch(r'[A-Za-z0-9.-]{1,253}', parts[0])
                    and all(1 <= len(part) <= 255 and part not in ('.', '..')
                            and not any(char in '\\/:*?"<>|' for char in part) for part in parts[1:])):
                return value
    raise ValidationError(translate(FOLDER_MESSAGE))


def record_log(exam_id, rows, secondary, code):
    # Never include folder, account, file name, body or exception text.
    logger.log(logging.WARNING if code else logging.INFO,
               'results folder exam=%s rows=%s secondary=%s code=%s',
               exam_id, rows, bool(secondary), code or 'ok')


def _process_rule(rule_id):
    # Serialize scheduler sign-ins with tests/account edits, including refusal updates.
    with transaction.atomic():
        account = ResultsFolderAccount.objects.select_for_update().filter(pk=1).first()
        if not account or account.refused or not account.account:
            return False
        password = decrypt(account.password)
        if not password:
            return False
        rule = PassedResultFolder.objects.select_for_update().select_related('exam').filter(pk=rule_id).first()
        now = timezone.now()
        if not rule or (rule.retry_at and rule.retry_at > now):
            return True
        count = 0
        try:
            try:
                rows = collect_exam_passed_summary(rule.exam)
            except ValidationError:
                rule.error, rule.retry_at = 'identity', None
                rule.save(update_fields=['error', 'retry_at'])
                record_log(rule.exam_id, 0, False, 'identity')
                return True
            if not rows:
                return True
            count = len(rows)
            body = csv_bytes(PASSED_COLUMNS, ([row[column] for column in PASSED_COLUMNS] for row in rows), spreadsheet=False)
            digest = hashlib.sha256(body).hexdigest()
            if digest == rule.content_hash:
                if rule.error or rule.failures or rule.retry_at:
                    # The folder already holds exactly this content: an earlier refusal no longer applies.
                    rule.error, rule.failures, rule.retry_at = '', 0, None
                    rule.save(update_fields=['error', 'failures', 'retry_at'])
                return True
            # A previous transfer can outlive the administrator’s decision to stop exports.
            with settings_snapshot():
                if not available():
                    return False
            name, secondary = writer.write(rule.folder, account.account, password, rule.exam_id, body)
        except Exception as error:  # noqa: BLE001 - Account for every failed delivery in the retry schedule.
            code = error.code if isinstance(error, writer.FolderError) else 'failed'
            rule.error = code
            rule.failures += 1
            rule.retry_at = timezone.now() + timedelta(minutes=min(60, 2 ** min(rule.failures, 6)))
            rule.save(update_fields=['error', 'failures', 'retry_at'])
            if code == 'refused':
                account.refused = True
                account.save(update_fields=['refused'])
            record_log(rule.exam_id, count, getattr(error, 'secondary', False), code)
            return code != 'refused'
        rule.content_hash, rule.file_name, rule.rows = digest, name, count
        rule.written_at, rule.error, rule.failures, rule.retry_at = timezone.now(), '', 0, None
        rule.save(update_fields=['content_hash', 'file_name', 'rows', 'written_at', 'error', 'failures', 'retry_at'])
        record_log(rule.exam_id, count, secondary, '')
        return True


def deliver_passed_results():
    if not available():
        return
    # No cached credentials or connections survive an individual rule attempt.
    for rule_id in PassedResultFolder.objects.order_by('pk').values_list('pk', flat=True):
        if not _process_rule(rule_id):
            break
