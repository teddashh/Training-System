"""Atomic append-only definition history for audited application mutations.

Writers lock courses (ascending PK), then exams with NO KEY UPDATE. Capture is
part of the same transaction, never an on_commit callback or a read-side repair.
Raw SQL, bulk writers and external scripts must explicitly use these helpers;
they cannot reconstruct intermediate edits made outside the audited workflows.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import transaction
from django.db.models import OuterRef, Subquery
from rest_framework.exceptions import APIException

from .models import Course, CourseVersion, Exam, ExamVersion
from .version_snapshots import course_snapshot_v2, digest, exam_snapshot_v1

_pending = ContextVar('definition_versions', default=None)


class DefinitionConflict(APIException):
    status_code = 409
    default_detail = 'Training links changed. Refresh before trying again.'


def lock_exam_link_courses(exam_id, requested_ids=()):
    """Lock only affected courses before the caller takes the exam lock."""
    ids = set(Course.objects.filter(assessment_links__exam_id=exam_id).values_list('pk', flat=True)) if exam_id else set()
    for value in requested_ids:
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if 0 < number <= 9223372036854775807:
            ids.add(number)
    list(Course.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    return ids


def check_exam_link_courses(exam, locked_ids):
    if not set(exam.assessment_links.values_list('course_id', flat=True)).issubset(locked_ids):
        raise DefinitionConflict()


def annotate_current_version(queryset):
    model, field = (ExamVersion, 'exam_id') if queryset.model is Exam else (CourseVersion, 'course_id')
    return queryset.annotate(current_version_number=Subquery(
        model.objects.filter(**{field: OuterRef('pk')}).order_by('-number').values('number')[:1]))


def history_metadata(entity):
    rows = entity.versions.order_by('-number').values_list(
        'number', 'created_at', 'actor__display_name', 'actor__username', 'baseline', 'content_hash'
    )
    return [{'number': number, 'created_at': created_at.isoformat(), 'actor': display_name or username,
             'baseline': baseline, 'content_hash': content_hash}
            for number, created_at, display_name, username, baseline, content_hash in rows]


def _capture(kind, pk, actor=None, *, baseline=None):
    model, version_model, snapshot_fn = ((Exam, ExamVersion, exam_snapshot_v1) if kind == 'exam'
                                        else (Course, CourseVersion, course_snapshot_v2))
    with transaction.atomic():
        entity = model.objects.select_for_update(no_key=True).get(pk=pk)
        snapshot = snapshot_fn(entity)
        content_hash = digest(snapshot)
        previous = entity.versions.order_by('-number').first()
        if previous and previous.content_hash == content_hash:
            return previous
        return version_model.objects.create(**{kind: entity}, number=previous.number + 1 if previous else 1,
            snapshot=snapshot, content_hash=content_hash,
            actor=actor if actor and actor.is_authenticated else None,
            baseline=(not previous if baseline is None else baseline))


def capture_exam_version(exam, actor=None, *, baseline=None):
    return _capture('exam', getattr(exam, 'pk', exam), actor, baseline=baseline)


def capture_course_version(course, actor=None, *, baseline=None):
    return _capture('course', getattr(course, 'pk', course), actor, baseline=baseline)


def flush_versions():
    pending = _pending.get()
    if pending is None:
        return
    # Deterministic parent order matches admission and linking locks.
    for (kind, pk), (actor, baseline) in sorted(pending.items()):
        _capture(kind, pk, actor, baseline=baseline)
    pending.clear()


@contextmanager
def capture_batch():
    """Group a compound definition write; caller's atomic block includes exit."""
    if _pending.get() is not None:
        yield
        return
    token = _pending.set({})
    try:
        yield
        flush_versions()
    finally:
        _pending.reset(token)


def _record(kind, pk, actor, baseline=None):
    pending = _pending.get()
    if pending is not None:
        # Preserve explicit creation attribution across subsequent child edits.
        pending.setdefault((kind, int(pk)), (actor, baseline))
    else:
        _capture(kind, pk, actor, baseline=baseline)


def capture_audited_change(actor, action, target, detail):
    if action in ('exam.created', 'exam.updated', 'exam.import', 'yaksh.imported'):
        _record('exam', target, actor, False if action in ('exam.created', 'exam.import', 'yaksh.imported') else None)
    elif action in ('course.created', 'course.updated', 'course.grade_policy', 'course.materials_reordered',
                    'course.assessment_linked', 'course.assessment_detached', 'course.assessment_release',
                    'course.session_deleted', 'course.training_cancelled', 'course.cover_scene', 'course.cover_restored'):
        _record('course', target, actor, False if action == 'course.created' else None)
    elif action in ('course.session_created', 'course.session_updated', 'course.material_created',
                    'course.material_updated', 'course.material_deleted', 'scorm.uploaded'):
        _record('course', detail['course'], actor)


def capture_exam_link_versions(exam, actor):
    for course_id in sorted(getattr(exam, '_version_course_ids', ())):
        _record('course', course_id, actor)
