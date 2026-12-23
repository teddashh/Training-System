"""Copy definitions only. Call inside the edit locks and the request transaction."""
import copy
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path

from django.conf import settings
from rest_framework.exceptions import ValidationError

from .i18n import translate
from .models import (
    Course,
    CourseAssessment,
    CourseLesson,
    CourseMaterial,
    Exam,
    ExamBrowserProfile,
    Question,
    ScormPackage,
)
from .services import audit
from .versioning import capture_course_version, capture_exam_version

COURSE_FIELDS = ['description', 'category', 'cover', 'duration_minutes', 'venue', 'delivery_mode', 'requires_approval',
                 'enrollment_opens_at', 'enrollment_closes_at', 'prerequisite_id', 'require_exam_pass',
                 'hidden', 'release_at', 'reminders', 'content_timing', 'blocks']
EXAM_FIELDS = ['seb_mode', 'seb_revision', 'description', 'style', 'duration_minutes', 'max_attempts', 'retry_interval_minutes', 'attempt_reset_minutes', 'allow_skip', 'allow_response_review', 'practice', 'practice_version', 'pass_score', 'shuffle_questions', 'shuffle_options', 'questions_per_attempt', 'question_pools', 'starts_at', 'ends_at', 'audience', 'allowed_departments']
QUESTION_FIELDS = ['attachments', 'allow_file_upload', 'pool', 'description', 'type', 'options', 'solution', 'answer_tolerances', 'answer_matching', 'figure_id', 'figure_alt', 'figure_caption', 'grading_guide', 'explanation', 'points', 'partial_grading', 'position']
MATERIAL_FIELDS = ['title', 'position', 'access', 'timing', 'filename', 'size', 'url']
PACKAGE_FIELDS = ['version', 'launch_path', 'title', 'has_source', 'manifest']


def values(row, names):
    return {name: copy.deepcopy(getattr(row, name)) for name in names}


def title(row):
    return ('Copy of ' + row.title)[:row._meta.get_field('title').max_length]


@contextmanager
def copied_files():
    """Wrap the *outer* atomic block, including serialization and commit failures."""
    paths = []
    try:
        yield paths
    except BaseException:
        for path in reversed(paths):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        raise


def copy_file(source, destination, paths):
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Register before writing so a partial copy is removed too. Never hard-link.
    paths.append(destination)
    shutil.copyfile(source, destination)


def duplicate_exam(source, actor, *, record=True):
    from .groups import lock_groups
    groups = list(source.allowed_groups.values_list('pk', flat=True))
    if groups:
        lock_groups(groups)
    exam = Exam.objects.create(owner=actor, title=title(source), published=False, **values(source, EXAM_FIELDS))
    if source.seb_mode == 'custom':
        profile = ExamBrowserProfile.objects.get(exam=source)
        ExamBrowserProfile.objects.create(exam=exam, data=profile.data, encrypted_key=profile.encrypted_key)
    exam.allowed_users.set(source.allowed_users.all())
    exam.allowed_groups.set(groups)
    Question.objects.bulk_create([
        Question(exam=exam, **values(question, QUESTION_FIELDS))
        for question in source.questions.order_by('position', 'id')
    ])
    if record:
        finish_exam(source, exam, actor)
    return exam


def finish_exam(source, exam, actor):
    capture_exam_version(exam, actor, baseline=False)
    audit(actor, 'exam.duplicated', exam.pk, {'source': source.pk, 'copy': exam.pk})


def duplicate_course(source, exams, actor, paths):
    from .groups import lock_groups
    from .models import TrainingGroup
    # Lock the union once in PK order before copying several exam audiences.
    groups = list(TrainingGroup.objects.filter(exams__pk__in=exams).values_list('pk', flat=True))
    if groups:
        lock_groups(groups)
    # A copy starts with no delegated access, private plans or teaching revision history.
    course = Course.objects.create(owner=actor, title=title(source), published=False, **values(source, COURSE_FIELDS))
    root = Path(settings.MEDIA_ROOT)
    material_ids = {}
    for material in source.materials.order_by('position', 'id'):
        key = ''
        if material.file_key:
            key = uuid.uuid4().hex + Path(material.file_key).suffix
            copy_file(root / 'materials' / material.file_key, root / 'materials' / key, paths)
        copied_material = CourseMaterial.objects.create(course=course, created_by=actor, file_key=key,
                                                         **values(material, MATERIAL_FIELDS))
        material_ids[material.pk] = copied_material.pk
    for package in source.packages.order_by('created_at', 'id'):
        new = ScormPackage(course=course, **values(package, PACKAGE_FIELDS))
        destination = root / 'packages' / str(new.pk)
        paths.append(destination)
        # copytree uses copy2/copyfile, streaming files into distinct inodes.
        shutil.copytree(root / 'packages' / str(package.pk), destination)
        if package.has_source:
            copy_file(root / 'sources' / (str(package.pk) + '.zip'),
                      root / 'sources' / (str(new.pk) + '.zip'), paths)
        new.save()
    copied = []
    exam_ids = {}
    for link in source.assessment_links.order_by('created_at', 'id'):
        original = exams[link.exam_id]
        exam = duplicate_exam(original, actor, record=False)
        CourseAssessment.objects.create(course=course, exam=exam, created_by=actor,
                                       release=link.release, allow_before_session_end=link.allow_before_session_end)
        # Maintain the legacy mirror as linking does, without touching the source.
        exam.save(update_fields=['course'])
        finish_exam(original, exam, actor)
        exam_ids[original.pk] = exam.pk
        copied.append({'id': exam.pk, 'title': exam.title})
    for original in source.lessons.prefetch_related('resources'):
        lesson = CourseLesson.objects.create(
            course=course, video_id=material_ids.get(original.video_id), exam_id=exam_ids.get(original.exam_id),
            **values(original, ['position', 'module', 'title', 'body', 'published', 'section', 'markers']))
        lesson.resources.set([material_ids[r.pk] for r in original.resources.all() if r.pk in material_ids])
    if source.grade_policy and all(item['id'] in exam_ids for item in source.grade_policy['exams']):
        course.grade_policy = {**source.grade_policy, 'visible': False, 'exams': [
            {**item, 'id': exam_ids[item['id']]} for item in source.grade_policy['exams']]}
        course.save(update_fields=['grade_policy'])
    capture_course_version(course, actor, baseline=False)
    audit(actor, 'course.duplicated', course.pk, {'source': source.pk, 'copy': course.pk})
    return course, copied


def file_failure():
    return ValidationError(translate('The content files could not be copied. Please try again.'))
