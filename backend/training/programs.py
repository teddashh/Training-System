"""A leased database queue for the separate, explicitly configured programming judge."""
from contextlib import nullcontext
from datetime import timedelta

from django.db import connection, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from . import judge
from .i18n import translate
from .models import (
    Attempt,
    BankQuestion,
    ExamPreview,
    LegacyAnswer,
    PracticeProgress,
    ProgramJob,
)
from .version_snapshots import digest

OWNERS = {'attempt': Attempt, 'preview': ExamPreview, 'practice': PracticeProgress, 'bank': BankQuestion}
MAX_TRIES = 3
LEASE = timedelta(seconds=240)


def configured_spec(solution):
    if not isinstance(solution, list) or len(solution) != 1:
        raise ValidationError(translate(judge.INVALID_SPEC))
    spec = judge.validate_spec(solution[0])
    if spec['language'] not in judge.available_languages():
        raise ValidationError(translate('Programming assessment is unavailable for this language.'))
    return spec


def safe_question(question):
    if question['type'] != 'code':
        return question
    return {**question, 'solution': [], 'program': judge.public_spec(question['solution'][0])}


def awarded(maximum, result):
    if result['passed']:
        return maximum
    # Round half up in cents. Only a fully correct submission earns full credit.
    cents = round(maximum * 100)
    partial = (2 * cents * result['earned'] + result['possible']) // (2 * result['possible'])
    return min(cents - 1, partial) / 100


def signature(owner, question, source):
    if isinstance(owner, BankQuestion):
        generation = owner.updated_at
    elif isinstance(owner, PracticeProgress):
        generation = owner.version
    else:
        generation = [owner.started_at, getattr(owner, 'reopen_count', 0), getattr(owner, 'run', '')]
    return digest([generation, question['id'], question['solution'], source])


def discard_edits(owner, answers):
    """Retire old handles on autosave as well as explicit run and final submission."""
    if not owner.answers:
        return
    changed = [q['id'] for q in owner.snapshot if q['type'] == 'code'
               and owner.answers.get(str(q['id'])) != answers.get(str(q['id']))]
    if changed:
        owner.programjob_set.filter(question_id__in=changed).delete()
        if isinstance(owner, Attempt):
            LegacyAnswer.objects.filter(sitting__attempt=owner, question_id__in=changed).delete()


def enqueue(owner, question, source, *, author=None):
    """Caller holds the owner lock. A replacement always gets a fresh public UUID."""
    key = next(name for name, model in OWNERS.items() if isinstance(owner, model))
    fields = {key: owner, 'author': author, 'question_id': question['id']}
    expected = signature(owner, question, source)
    previous = ProgramJob.objects.select_for_update().filter(**fields).first()
    if previous:
        if previous.signature == expected and previous.status != 'failed':
            return previous
        previous.delete()
    return ProgramJob.objects.create(**fields, signature=expected, bank_source=source if author else '')


def job_data(job):
    data = {'id': str(job.pk), 'status': job.status}
    if job.status == 'done':
        data['result'] = job.result
    return data


def code_results(owner, questions, answers):
    """Return feedback only for visible, saved answers matching this exact run."""
    codes = {str(q['id']): q for q in questions if q['type'] == 'code' and str(q['id']) in answers}
    grades = getattr(owner, 'manual_grades', {})
    results = {key: grades[key]['code'] for key in codes if grades.get(key, {}).get('source') == 'judge'}
    missing = codes.keys() - results.keys()
    if missing:
        for job in owner.programjob_set.filter(question_id__in=missing):
            key = str(job.question_id)
            source = answers[key]['answer'] if isinstance(owner, PracticeProgress) else answers[key]
            if job.signature == signature(owner, codes[key], source):
                results[key] = job_data(job)
    return results


def mark(owner, question, job):
    key = str(question['id'])
    owner.manual_grades[key] = {'points': awarded(question['points'], job.result), 'source': 'judge',
                                'feedback': '', 'code': job_data(job)}


def submit_programs(owner):
    for q in owner.snapshot:
        if q['type'] == 'code' and (source := owner.answers.get(str(q['id']), '')).strip():
            job = enqueue(owner, q, source)
            if job.status == 'done':
                mark(owner, q, job)


def _input(job, *, lock=False):
    """Re-read immutable fixture and current response before and after external evaluation."""
    key, model = next((name, model) for name, model in OWNERS.items() if getattr(job, name + '_id'))
    rows = model.objects.select_for_update() if lock else model.objects
    owner = rows.filter(pk=getattr(job, key + '_id')).first()
    if not owner:
        return None
    if isinstance(owner, BankQuestion):
        from .access import manages_exam
        if owner.archived or not manages_exam(job.author, owner):
            return None
        question = {'id': owner.pk, 'solution': owner.solution, 'type': owner.type}
        source = job.bank_source
    elif isinstance(owner, PracticeProgress):
        exam = owner.exam
        if owner.version != exam.practice_version:
            return None
        question = next((q for q in exam.practice if q['id'] == job.question_id), None)
        source = owner.answers.get(str(job.question_id), {}).get('answer')
    else:
        if isinstance(owner, ExamPreview) and owner.expires_at <= timezone.now():
            return None
        question = next((q for q in owner.snapshot if q['id'] == job.question_id), None)
        source = owner.answers.get(str(job.question_id))
    if not question or question['type'] != 'code' or signature(owner, question, source) != job.signature:
        return None
    return owner, question, source


def _claim():
    # PostgreSQL workers can skip a row being claimed by another process. SQLite
    # has no row locks, so avoid upgrading a read transaction to a write lock.
    locking = connection.features.has_select_for_update
    with transaction.atomic() if locking else nullcontext():
        now = timezone.now()
        due = ProgramJob.objects.filter(status__in=['queued', 'running'], available_at__lte=now)
        if locking:
            due = due.select_for_update(skip_locked=connection.features.has_select_for_update_skip_locked)
        job = due.order_by('available_at', 'id').first()
        if not job:
            return None
        lease = ProgramJob.objects.filter(pk=job.pk, status=job.status, tries=job.tries, available_at=job.available_at)
        # An expired third lease must not dispatch a fourth request.
        if job.tries >= MAX_TRIES:
            job.status = 'failed'
            lease.update(status='failed', bank_source='', updated_at=now)
        else:
            job.status = 'running'
            job.tries += 1
            job.available_at = now + LEASE
            if not lease.update(status=job.status, tries=job.tries, available_at=job.available_at, updated_at=now):
                return None
        return job


@transaction.atomic
def _settle(job, result):
    # The same owner-before-job lock order as enqueue(), never over network I/O.
    current = _input(job, lock=True)
    row = ProgramJob.objects.select_for_update().filter(pk=job.pk, status='running',
                                                        available_at=job.available_at, tries=job.tries).first()
    if not row:
        return
    if not current:
        row.delete()
        return
    owner, question, _ = current
    if result is None:
        row.status = 'failed' if job.tries >= MAX_TRIES else 'queued'
        row.available_at = timezone.now() + timedelta(seconds=5 * 2**(job.tries - 1))
    else:
        row.status = 'done'
        row.result = result
    fields = ['status', 'available_at', 'result', 'updated_at']
    if row.bank_id and row.status != 'queued':
        row.bank_source = ''
        fields.append('bank_source')
    row.save(update_fields=fields)
    if not result or not isinstance(owner, (Attempt, ExamPreview)) or owner.status != 'pending_review':
        return
    if owner.manual_grades.get(str(job.question_id), {}).get('points') is not None:
        return
    from .services import audit, grade
    mark(owner, question, row)
    grade(owner)
    fields = ['status', 'score', 'passed', 'manual_grades']
    if isinstance(owner, Attempt):
        owner.grading_revision += 1
        fields.extend(['graded_at', 'grading_revision'])
        audit(None, 'attempt.program_graded', owner.pk, {'question': job.question_id, 'job': str(job.pk)})
    owner.save(update_fields=fields)


def run_one():
    """Return False when no work is due. No database lock spans the remote call."""
    job = _claim()
    if not job:
        return False
    if job.status == 'failed':
        return True
    current = _input(job)
    result = None
    if current:
        _, question, source = current
        try:
            result = judge.evaluate(question['solution'][0], source)
        except (judge.JudgeUnavailable, ValidationError):
            # Never keep exception text, output, credentials or failing fixtures.
            result = None
    _settle(job, result)
    return True


@transaction.atomic
def retry_submission(pk, revision, actor):
    from .services import audit
    # Match submit/settlement lock order. Never dispatch from the API process.
    job = ProgramJob.objects.filter(pk=pk, attempt__isnull=False).first()
    if not job or job.status != 'failed' or job.updated_at != revision:
        return False
    current = _input(job, lock=True)
    if not current:
        return False
    attempt, question, _ = current
    if (attempt.status != 'pending_review'
            or attempt.manual_grades.get(str(job.question_id), {}).get('points') is not None):
        return False
    configured_spec(question['solution'])
    now = timezone.now()
    if not ProgramJob.objects.filter(pk=pk, status='failed', updated_at=revision).update(
            status='queued', tries=0, available_at=now, updated_at=now):
        return False
    audit(actor, 'attempt.program_requeued', attempt.pk, {'question': job.question_id, 'job': str(pk)})
    return True
