import secrets
import uuid
from typing import ClassVar

from django.contrib.auth.models import AbstractUser
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Super administrator"
        TRAINING_ADMIN = "training_admin", "Training administrator"
        COURSE_CREATOR = "course_creator", "Course creator"
        EXAM_ADMIN = "exam_admin", "Exam administrator"
        TRAINING_SCHEDULER = "training_scheduler", "Training scheduler"
        INSTRUCTOR = "instructor", "Instructor"
        LEARNER = "learner", "Learner"

    email = models.EmailField(blank=True)
    employee_id = models.CharField(max_length=64, null=True, blank=True, unique=True)
    display_name = models.CharField(max_length=100, blank=True)
    time_zone = models.CharField(max_length=64, blank=True, default='', db_default='')
    time_zone_pinned = models.BooleanField(default=False, db_default=False)
    department = models.CharField(max_length=100, blank=True)
    job_title = models.CharField(max_length=200, blank=True)
    directory_seen_at = models.DateTimeField(null=True, blank=True)
    directory_disabled_at = models.DateTimeField(null=True, blank=True)
    employment = models.CharField(
        max_length=20,
        choices=[("employee", "Employee"), ("contractor", "Contractor")],
        default="employee",
    )
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.LEARNER)
    google_subject = models.CharField(max_length=200, null=True, blank=True, unique=True)
    entra_subject = models.CharField(max_length=200, null=True, blank=True, unique=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                Lower("email"),
                condition=~models.Q(email=""),
                name="unique_user_email_ci",
            ),
            models.UniqueConstraint(Lower("username"), name="unique_username_ci"),
            models.UniqueConstraint(Lower("entra_subject"), name="unique_user_entra_subject_ci"),
        ]


class Identity(models.Model):
    """Stable assessment identity shared by accounts and bound invitations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=320, unique=True)
    user = models.OneToOneField(User, null=True, blank=True, on_delete=models.PROTECT)
    label = models.CharField(max_length=254, blank=True)


class TrainingGroup(models.Model):
    name = models.CharField(max_length=100)
    description = models.CharField(max_length=2000, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='created_training_groups')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    entra_group_id = models.CharField(max_length=36, null=True, blank=True)
    entra_display_name = models.CharField(max_length=256, null=True, blank=True)
    entra_last_synced_at = models.DateTimeField(null=True, blank=True)
    entra_sync_result = models.JSONField(null=True, blank=True)
    members = models.ManyToManyField(User, through='TrainingGroupMembership', through_fields=('group', 'user'), related_name='training_groups')

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower('name'), name='unique_training_group_name_ci'),
            models.UniqueConstraint(Lower('entra_group_id'), name='unique_training_group_entra_ci'),
        ]


class TrainingGroupMembership(models.Model):
    group = models.ForeignKey(TrainingGroup, on_delete=models.CASCADE, related_name='memberships')
    user = models.ForeignKey(User, on_delete=models.PROTECT, related_name='training_group_memberships')
    added_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='added_training_group_memberships')
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['group', 'user'], name='unique_training_group_member')]


class DirectorySyncState(models.Model):
    """Singleton lock for complete directory runs, including scheduled runs."""

    last_run_at = models.DateTimeField(null=True, blank=True)
    next_scheduled_attempt_at = models.DateTimeField(null=True, blank=True)


MATERIAL_TIMING = [('always', 'Anytime'), ('before', 'Before the quiz'),
                   ('after', 'After the quiz'), ('outside', 'Before and after the quiz')]
LINK_MATERIALS = [('set', 'As set on each material'), *MATERIAL_TIMING]
MATERIAL_ACCESS = [('download', 'View and download'), ('view', 'View only')]


class Course(models.Model):
    teaching_revision = models.PositiveIntegerField(default=0, db_default=0, editable=False)
    grade_policy = models.JSONField(blank=True, default=dict, db_default={})
    grade_revision = models.PositiveIntegerField(default=0, db_default=0)
    starter_key = models.CharField(max_length=70, unique=True, null=True, editable=False)
    content_timing = models.CharField(max_length=8, choices=MATERIAL_TIMING, default='always', db_default='always')
    reminders = models.BooleanField(default=False, db_default=False)
    registration_key = models.CharField(max_length=64, null=True, blank=True, unique=True, db_default=None, editable=False)
    venue = models.CharField(max_length=10, default='online', db_default='online', choices=[
        ('online', 'Online'), ('onsite', 'On-site'),
    ])
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=50, default="General training")
    cover = models.CharField(max_length=80, default="learning-skills", blank=True)
    duration_minutes = models.PositiveIntegerField(default=30)
    published = models.BooleanField(default=False)
    requires_approval = models.BooleanField(default=False)
    hidden = models.BooleanField(default=False, db_default=False)
    enrollment_opens_at = models.DateTimeField(null=True, blank=True)
    enrollment_closes_at = models.DateTimeField(null=True, blank=True)
    prerequisite = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT,
                                     related_name='dependent_courses')
    require_exam_pass = models.BooleanField(default=False, db_default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(enrollment_opens_at__lt=models.F('enrollment_closes_at')),
                name='valid_course_enrollment_period'),
            models.CheckConstraint(
                condition=~models.Q(prerequisite_id=models.F('id')),
                name='course_cannot_require_itself'),
            models.CheckConstraint(
                condition=models.Q(require_exam_pass=False) | models.Q(prerequisite__isnull=False),
                name='exam_pass_requires_course'),
        ]
    release_at = models.DateTimeField(null=True, blank=True)
    delivery_mode = models.CharField(max_length=16, default='self_paced', choices=[
        ('self_paced', 'Self-paced'), ('scheduled', 'Scheduled sessions'),
    ])
    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    blocks = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def record_id(self):
        return f'TRN-{self.pk:06d}' if self.pk else None

    @property
    def current_version(self):
        if hasattr(self, 'current_version_number'):
            return self.current_version_number
        return self.versions.order_by('-number').values_list('number', flat=True).first()


class ScormPackage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="packages"
    )
    version = models.CharField(max_length=20)
    launch_path = models.CharField(max_length=500)
    manifest = models.JSONField(default=dict, db_default={}, blank=True)
    title = models.CharField(max_length=200)
    has_source = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class CourseSubject(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='subjects')
    title = models.CharField(max_length=100)
    title_key = models.CharField(max_length=300, editable=False)
    plan = models.TextField(max_length=5000, blank=True)

    class Meta:
        ordering: ClassVar = ['id']
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['course', 'title_key'], name='course_subject_title'),
        ]


class TeachingAssignment(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='teaching_team')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='teaching_assignments')
    role = models.CharField(max_length=10, choices=[('instructor', 'Instructor'), ('assistant', 'Teaching assistant')])
    subjects = models.ManyToManyField(CourseSubject, related_name='assignments', blank=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['course', 'user'], name='course_teacher'),
            models.CheckConstraint(condition=models.Q(role__in=['instructor', 'assistant']), name='valid_teaching_role'),
        ]


class CourseSession(models.Model):
    time_zone = models.CharField(max_length=64, blank=True, default='', db_default='')
    reminders_seen_at = models.DateTimeField(null=True, blank=True, db_default=None, editable=False)
    location = models.CharField(max_length=200, blank=True, default='', db_default='')
    meeting_url = models.URLField(max_length=2000, blank=True, default='', db_default='')
    course = models.ForeignKey(Course, related_name='sessions', on_delete=models.CASCADE)
    title = models.CharField(max_length=100)
    registration_opens_at = models.DateTimeField(null=True, blank=True)
    registration_closes_at = models.DateTimeField(null=True, blank=True)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    capacity = models.PositiveIntegerField(default=100)
    cancelled = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        ordering: ClassVar[list[str]] = ['starts_at', 'id']
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(capacity__gte=1, capacity__lte=10000), name='valid_session_capacity'),
            models.CheckConstraint(condition=models.Q(ends_at__gt=models.F('starts_at')), name='valid_session_window'),
        ]


class Enrollment(models.Model):
    completed_modules = models.JSONField(blank=True, default=dict, db_default={})
    # Pre-versioning records remain unknown; later progress/review never rebinds.
    course_version = models.ForeignKey('CourseVersion', null=True, blank=True, default=None, db_default=None, editable=False,
                                      on_delete=models.PROTECT, related_name='enrollments')
    attended_at = models.DateTimeField(null=True, blank=True)
    attendance = models.CharField(max_length=7, blank=True, default='', db_default='', choices=[
        ('', 'No record'), ('present', 'Present'), ('absent', 'Absent'),
    ])
    attendance_marked_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                             related_name='attendance_marks')
    attendance_marked_at = models.DateTimeField(null=True, blank=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="enrollments"
    )
    session = models.ForeignKey(CourseSession, null=True, blank=True, related_name='enrollments', on_delete=models.PROTECT)
    progress = models.PositiveSmallIntegerField(default=0)
    progress_known = models.BooleanField(default=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=12,
        choices=[
            (value, value) for value in ("approved", "pending", "rejected", "removed", "cancelled")
        ],
        default="approved",
    )
    revision = models.PositiveIntegerField(default=0)
    request_note = models.CharField(max_length=1000, blank=True)
    requested_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=1000, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_enrollments",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        from django.db import transaction
        if self._state.adding and self.course_version_id is None:
            with transaction.atomic():
                Course.objects.select_for_update(no_key=True).get(pk=self.course_id)
                self.course_version = CourseVersion.objects.filter(course_id=self.course_id).order_by('-number').first()
                return super().save(*args, **kwargs)
        return super().save(*args, **kwargs)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["user", "course"], name="unique_enrollment")
        ]


class CourseMaterial(models.Model):
    access = models.CharField(max_length=8, choices=MATERIAL_ACCESS, default='download', db_default='download')
    timing = models.CharField(max_length=8, choices=MATERIAL_TIMING, default='always', db_default='always')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='materials')
    title = models.CharField(max_length=200)
    position = models.PositiveIntegerField(default=0)
    file_key = models.CharField(max_length=64, blank=True)
    filename = models.CharField(max_length=255, blank=True)
    size = models.PositiveIntegerField(default=0)
    url = models.URLField(max_length=2000, blank=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ['position', 'id']


class DiscussionPost(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    module = models.CharField(max_length=24, blank=True, default='')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.CASCADE, related_name='replies')
    author = models.ForeignKey(User, on_delete=models.PROTECT)
    anonymous = models.BooleanField(default=False)
    subject = models.CharField(max_length=160, blank=True)
    body = models.TextField(max_length=5000)
    hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes: ClassVar = [
            models.Index(fields=['course', 'module', 'parent', '-id'], name='discussion_index'),
        ]


class CourseAnnouncement(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE)
    session = models.ForeignKey(CourseSession, null=True, blank=True, on_delete=models.CASCADE)
    author = models.ForeignKey(User, on_delete=models.PROTECT)
    request_id = models.UUIDField()
    subject = models.CharField(max_length=160)
    body = models.TextField(max_length=5000)
    hidden = models.BooleanField(default=False)
    email = models.BooleanField(default=False)
    queued = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['course', 'author', 'request_id'], name='one_course_publication'),
        ]


class AnnouncementReceipt(models.Model):
    """Freeze the approved audience at publication. Reading still requires current access."""
    announcement = models.ForeignKey(CourseAnnouncement, on_delete=models.CASCADE, related_name='receipts')
    enrollment = models.ForeignKey(Enrollment, on_delete=models.CASCADE, related_name='announcement_receipts')
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['announcement', 'enrollment'], name='one_announcement_receipt'),
        ]


class CourseLesson(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='lessons')
    position = models.PositiveIntegerField()
    revision = models.PositiveIntegerField(default=1)
    edition = models.PositiveIntegerField(default=1)
    module = models.CharField(max_length=100)
    title = models.CharField(max_length=200)
    body = models.TextField(max_length=20000, blank=True)
    published = models.BooleanField(default=False)
    section = models.CharField(max_length=24, blank=True)
    exam = models.ForeignKey('Exam', null=True, on_delete=models.SET_NULL)
    video = models.ForeignKey(CourseMaterial, null=True, on_delete=models.RESTRICT, related_name='video_lessons')
    resources = models.ManyToManyField(CourseMaterial, related_name='resource_lessons', blank=True)
    markers = models.JSONField(default=list, blank=True)

    class Meta:
        ordering: ClassVar = ['position', 'id']

    @property
    def completion_key(self):
        return f'lesson-{self.pk}-{self.edition}'


class LessonStudy(models.Model):
    lesson = models.ForeignKey(CourseLesson, related_name='studies', on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    edition = models.PositiveIntegerField()
    answers = models.JSONField(default=dict, blank=True)
    position_ms = models.PositiveIntegerField(default=0)
    finished_video = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['lesson', 'edition', 'user'], name='unique_lesson_study'),
        ]


class LessonWatch(models.Model):
    study = models.ForeignKey(LessonStudy, related_name='watches', on_delete=models.CASCADE)
    session = models.UUIDField()
    sequence = models.PositiveIntegerField()
    duration_ms = models.PositiveIntegerField()
    position_ms = models.PositiveIntegerField()
    watched_ms = models.PositiveIntegerField()
    started_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['study', 'session'], name='unique_lesson_watch'),
        ]


class ScormSession(models.Model):
    """One launch, updated only by a commit from that launch."""
    activity = models.CharField(max_length=200, default='', db_default='', blank=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    package = models.ForeignKey(ScormPackage, on_delete=models.CASCADE)
    started_at = models.DateTimeField(auto_now_add=True)
    saved_at = models.DateTimeField(null=True)
    sequence = models.PositiveBigIntegerField(default=0)
    centiseconds = models.PositiveBigIntegerField(default=0)
    results = models.JSONField(default=dict)

    class Meta:
        indexes: ClassVar = [
            models.Index(fields=['package', 'user', '-started_at'], name='scorm_learner_launch'),
            models.Index(fields=['package', '-id'], name='scorm_recent_launch'),
        ]


class ScormRun(models.Model):
    """One persisted activity draw and active player per package registration."""
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    package = models.ForeignKey(ScormPackage, on_delete=models.CASCADE)
    activity_ids = models.JSONField()
    # Selection made once survives even when a parent omits this branch on a later attempt.
    pinned_choices = models.JSONField(default=dict, db_default={})
    session = models.ForeignKey(ScormSession, null=True, on_delete=models.SET_NULL)
    retry = models.CharField(blank=True, default='', max_length=200)
    review = models.CharField(blank=True, default='', max_length=200)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['user', 'package'], name='unique_scorm_run'),
        ]


class ScormState(models.Model):
    feedback = models.TextField(blank=True, default='', db_default='')
    # The empty identifier preserves existing single-SCO snapshots.
    activity = models.CharField(max_length=200, default='', db_default='', blank=True)
    progress = models.PositiveSmallIntegerField(default=0, db_default=0)
    satisfied = models.BooleanField(default=False, db_default=False)
    feedback_at = models.DateTimeField(null=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    package = models.ForeignKey(ScormPackage, on_delete=models.CASCADE)
    cmi = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["user", "package", "activity"], name="unique_scorm_activity_state"
            )
        ]


class Exam(models.Model):
    seb_mode = models.CharField(max_length=12, default="off", db_default="off", editable=False,
                                choices=[("off", "Off"), ("generated", "Generated"), ("custom", "Custom")])
    seb_revision = models.PositiveIntegerField(default=0, db_default=0, editable=False)
    style = models.CharField(
        max_length=16, choices=[("internal", "Internal training exam"), ("standard", "Standard exam")],
        default="internal", db_default="internal",
    )
    # Modernized Yaksh Quiz / QuestionPaper: the course association is optional.
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    # Rollback compatibility only; new readers use CourseAssessment links.
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.SET_NULL)
    courses = models.ManyToManyField(Course, through="CourseAssessment", related_name="assessments", blank=True)
    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    duration_minutes = models.PositiveIntegerField(default=30)
    max_attempts = models.PositiveSmallIntegerField(default=2)
    retry_interval_minutes = models.PositiveIntegerField(default=0)
    attempt_reset_minutes = models.PositiveIntegerField(default=0)
    allow_skip = models.BooleanField(default=True)
    allow_response_review = models.BooleanField(default=True)
    practice = models.JSONField(default=list, db_default=[], blank=True)
    practice_version = models.UUIDField(null=True, editable=False)
    pass_score = models.PositiveSmallIntegerField(default=70)
    published = models.BooleanField(default=False)
    audience = models.CharField(
        max_length=20,
        default="all",
        choices=[
            ("all", "Everyone"),
            ("course", "Linked course participants only"),
            ("employees", "Employees"),
            ("contractors", "Contractors"),
            ("departments", "Departments"),
            ("people", "Selected people"),
            ("groups", "Groups"),
            ("invitation", "Invitation only"),
        ],
    )
    allowed_departments = models.JSONField(default=list, blank=True)
    allowed_users = models.ManyToManyField(
        User, blank=True, related_name="assigned_exams"
    )
    allowed_groups = models.ManyToManyField(TrainingGroup, blank=True, related_name="exams")
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    questions_per_attempt = models.PositiveSmallIntegerField(null=True, blank=True)
    question_pools = models.JSONField(default=list, db_default=[], blank=True)

    def paper_size(self, fixed=None):
        if self.questions_per_attempt is not None:
            return self.questions_per_attempt
        if fixed is None:
            fixed = getattr(self, 'fixed_count', None)
        if fixed is None:
            fixed = self.questions.filter(pool='').count()
        return fixed + sum(rule['count'] for rule in self.question_pools)


    @property
    def record_id(self):
        return f'EXAM-{self.pk:06d}' if self.pk else None

    @property
    def current_version(self):
        if hasattr(self, 'current_version_number'):
            return self.current_version_number
        return self.versions.order_by('-number').values_list('number', flat=True).first()

    def save(self, *args, **kwargs):
        from django.db import transaction

        from .timing import sync_untimed_attempt_deadlines

        self._deadline_change_detail = None
        with transaction.atomic():
            creating = self._state.adding
            initial_course = self.course_id if creating else None
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                update_fields = set(update_fields)
            if not creating:
                stored = Exam.objects.select_for_update(no_key=True).get(pk=self.pk)
                # The browser policy has its own revision and publisher. A stale full edit
                # (including a background save) must not revert a newer admission policy.
                if update_fields is None:
                    self.seb_mode, self.seb_revision = stored.seb_mode, stored.seb_revision
                self.course_id = self.assessment_links.order_by('created_at', 'pk').values_list('course_id', flat=True).first()
                if update_fields is not None:
                    kwargs['update_fields'] = update_fields | {'course'}
            super().save(*args, **kwargs)
            if not creating and (update_fields is None or 'ends_at' in update_fields):
                duration = (self.duration_minutes
                            if update_fields is None or 'duration_minutes' in update_fields
                            else stored.duration_minutes)
                moved = sync_untimed_attempt_deadlines(
                    self.pk, stored.ends_at, self.ends_at, duration
                )
                if moved:
                    self._deadline_change_detail = {
                        'attempts_moved': moved,
                        'old_ends_at': stored.ends_at.isoformat() if stored.ends_at else None,
                        'new_ends_at': self.ends_at.isoformat() if self.ends_at else None,
                    }
            if initial_course:
                CourseAssessment.objects.get_or_create(exam=self, course_id=initial_course)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(max_attempts__gte=1), name="positive_attempt_limit"
            ),
            models.CheckConstraint(
                condition=models.Q(pass_score__lte=100), name="valid_pass_score"
            ),
            models.CheckConstraint(
                condition=models.Q(retry_interval_minutes__lte=525600),
                name="bounded_retry_interval",
            ),
            models.CheckConstraint(
                condition=models.Q(attempt_reset_minutes__lte=525600),
                name="bounded_attempt_reset",
            ),
        ]


class ExamBrowserProfile(models.Model):
    """Only custom, instructor-provided SEB settings. Never part of an exam serializer."""
    exam = models.OneToOneField(Exam, on_delete=models.CASCADE, primary_key=True)
    data = models.BinaryField()
    encrypted_key = models.TextField(editable=False)


def question_figure_key():
    return secrets.token_urlsafe(32)


class QuestionFigureQuerySet(models.QuerySet):
    def update(self, **kwargs):
        # User deletion may clear attribution; image content is append-only.
        if kwargs != {"created_by": None}:
            raise ValueError("Question figures are immutable.")
        return super().update(**kwargs)

    def delete(self):
        raise ValueError("Question figures cannot be deleted.")


class QuestionFigureManager(models.Manager.from_queryset(QuestionFigureQuerySet)):
    def get_queryset(self):
        return super().get_queryset().defer("data")


class QuestionFigure(models.Model):
    key = models.CharField(max_length=43, unique=True, default=question_figure_key)
    sha256 = models.CharField(max_length=64, unique=True,
                              validators=[RegexValidator(r"^[0-9a-f]{64}$")])
    content_type = models.CharField(max_length=10, choices=[
        ("image/png", "PNG"), ("image/jpeg", "JPEG"), ("image/webp", "WebP"),
    ])
    data = models.BinaryField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField()
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = QuestionFigureManager()

    class Meta:
        base_manager_name = "objects"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Question figures are immutable.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Question figures cannot be deleted.")


class QuestionAttachment(models.Model):
    """Append-only source. A question carries frozen metadata, never the bytes."""
    key = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    hidden = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def metadata(self):
        return {"key": str(self.key), "name": self.name, "size": self.size, "hidden": self.hidden}


class Question(models.Model):
    pool = models.CharField(max_length=60, blank=True, default='', db_default='')
    # Based on Yaksh Question's description / points / type / solution model.
    exam = models.ForeignKey(Exam, related_name="questions", on_delete=models.CASCADE)
    description = models.TextField()
    type = models.CharField(
        max_length=20,
        choices=[
            ("single", "Single choice"),
            ("multiple", "Multiple choice"),
            ("short", "Short answer"),
            ("essay", "Written response"),
            ("code", "Programming"),
            ("integer", "Integer answer"),
            ("numeric", "Numeric answer"),
            ("ordering", "Ordering"),
        ],
        default="single",
    )
    options = models.JSONField(default=list, blank=True)
    solution = models.JSONField(default=list, blank=True)
    answer_tolerances = models.JSONField(default=list, blank=True)
    answer_matching = models.JSONField(default=list, blank=True)
    figure = models.ForeignKey(QuestionFigure, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    figure_alt = models.CharField(max_length=2000, blank=True, default="", db_default="")
    attachments = models.JSONField(default=list, blank=True, db_default=[])
    allow_file_upload = models.BooleanField(default=False, db_default=False)
    figure_caption = models.CharField(max_length=300, blank=True, default="", db_default="")
    explanation = models.TextField(blank=True, default="", db_default="", max_length=5000)
    grading_guide = models.TextField(blank=True, default="", db_default="")
    points = models.FloatField(default=10)
    partial_grading = models.BooleanField(default=False, db_default=False)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering: ClassVar[list[str]] = ["position", "id"]
        constraints: ClassVar = [models.CheckConstraint(condition=models.Q(points__gte=0), name="question_points_nonnegative")]


class BankQuestion(models.Model):
    """Reusable source material; exams copy questions and attempts freeze them."""

    owner = models.ForeignKey(User, on_delete=models.PROTECT)
    category = models.CharField(max_length=100, default="General training")
    topic = models.CharField(max_length=100, blank=True, default="", db_default="")
    language = models.CharField(max_length=10, blank=True, default="", db_default="",
                                choices=[("en", "English"), ("zh-TW", "繁體中文"), ("es", "Español")])
    tags = models.JSONField(default=list, blank=True, db_default=[])
    description = models.TextField()
    type = models.CharField(
        max_length=20, choices=Question._meta.get_field("type").choices
    )
    options = models.JSONField(default=list, blank=True)
    solution = models.JSONField(default=list, blank=True)
    answer_tolerances = models.JSONField(default=list, blank=True)
    answer_matching = models.JSONField(default=list, blank=True)
    figure = models.ForeignKey(QuestionFigure, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    figure_alt = models.CharField(max_length=2000, blank=True, default="", db_default="")
    attachments = models.JSONField(default=list, blank=True, db_default=[])
    allow_file_upload = models.BooleanField(default=False, db_default=False)
    figure_caption = models.CharField(max_length=300, blank=True, default="", db_default="")
    explanation = models.TextField(blank=True, default="", db_default="", max_length=5000)
    grading_guide = models.TextField(blank=True, default="", db_default="")
    points = models.FloatField(default=10)
    partial_grading = models.BooleanField(default=False, db_default=False)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar = [models.CheckConstraint(condition=models.Q(points__gte=0), name="bank_points_nonnegative")]


class LearningAssignment(models.Model):
    user = models.ForeignKey(User, on_delete=models.PROTECT)
    course = models.ForeignKey(Course, null=True, blank=True, on_delete=models.PROTECT)
    exam = models.ForeignKey(Exam, null=True, blank=True, on_delete=models.PROTECT)
    created_by = models.ForeignKey(
        User, related_name="issued_assignments", on_delete=models.PROTECT
    )
    due_at = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=1000, blank=True)
    assigned_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(
                    models.Q(course__isnull=False, exam__isnull=True)
                    | models.Q(course__isnull=True, exam__isnull=False)
                ),
                name="assignment_has_one_target",
            ),
            models.UniqueConstraint(
                fields=["user", "course"], name="unique_course_assignment"
            ),
            models.UniqueConstraint(
                fields=["user", "exam"], name="unique_exam_assignment"
            ),
        ]


class PracticeProgress(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE)
    version = models.UUIDField()
    revision = models.UUIDField(default=uuid.uuid4)
    answers = models.JSONField(default=dict)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=["user", "exam"], name="one_practice_record_per_user"),
        ]


class AttemptBudget(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE)
    identity = models.ForeignKey(Identity, on_delete=models.PROTECT)
    limit_override = models.PositiveSmallIntegerField(null=True, blank=True)
    # A grant belongs to one lifetime counter value, even across round resets.
    extra_after_used = models.PositiveIntegerField(null=True, blank=True)
    extra_starts_at = models.DateTimeField(null=True, blank=True)
    extra_ends_at = models.DateTimeField(null=True, blank=True)
    used = models.PositiveIntegerField(default=0)
    round_start_used = models.PositiveIntegerField(default=0)
    round_number = models.PositiveIntegerField(default=1)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["exam", "identity"], name="unique_attempt_budget"
            ),
            models.CheckConstraint(
                condition=models.Q(limit_override__gte=1)
                | models.Q(limit_override=None),
                name="positive_override",
            ),
        ]


class InvitationBatch(models.Model):
    # Client-generated request UUID makes retries atomic across API workers.
    id = models.UUIDField(primary_key=True, editable=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT)
    fingerprint = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)


class GeneralInvitation(models.Model):
    materials = models.CharField(max_length=8, choices=[*LINK_MATERIALS, ('none', 'Not shown')], default='set', db_default='none')
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="general_invitations")
    token_hash = models.CharField(max_length=64, unique=True)
    max_attempts = models.PositiveSmallIntegerField(default=1)
    own_rules = models.BooleanField(default=False, db_default=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    attempt_reset_minutes = models.PositiveIntegerField(default=0, db_default=0)
    retry_interval_minutes = models.PositiveIntegerField(default=0, db_default=0)
    revoked = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class TrainingLink(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='training_links')
    token_hash = models.CharField(max_length=64, unique=True)
    materials = models.CharField(max_length=8, choices=LINK_MATERIALS, default='set')
    max_attempts = models.PositiveSmallIntegerField(default=1)
    expires_at = models.DateTimeField()
    revoked = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class TrainingLinkVisitor(models.Model):
    link = models.ForeignKey(TrainingLink, on_delete=models.CASCADE, related_name='visitors')
    identity = models.ForeignKey(Identity, on_delete=models.PROTECT)
    email = models.EmailField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['link', 'identity'], name='unique_training_link_visitor')]


class Invitation(models.Model):
    training_link = models.ForeignKey(TrainingLink, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='invitations')
    general = models.ForeignKey(
        GeneralInvitation, null=True, blank=True, on_delete=models.PROTECT,
        related_name="invitations",
    )
    batch = models.ForeignKey(
        InvitationBatch,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="invitations",
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE)
    identity = models.ForeignKey(Identity, on_delete=models.PROTECT)
    token_hash = models.CharField(max_length=64, unique=True)
    max_attempts = models.PositiveSmallIntegerField(default=1)
    used = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()
    revoked = models.BooleanField(default=False)
    require_email_verification = models.BooleanField(default=False)
    verification_email = models.EmailField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(
            fields=['training_link', 'identity', 'exam'], condition=models.Q(training_link__isnull=False),
            name='unique_training_link_invitation',
        ), models.UniqueConstraint(
            fields=["general", "identity"], condition=models.Q(general__isnull=False),
            name="unique_general_invitation_identity",
        )]


class GuestEmailChallenge(models.Model):
    training_link = models.ForeignKey(TrainingLink, null=True, on_delete=models.CASCADE)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    invitation = models.ForeignKey(Invitation, null=True, on_delete=models.CASCADE)
    general = models.ForeignKey(GeneralInvitation, null=True, on_delete=models.CASCADE)
    email = models.EmailField(blank=True, default="", db_default="")
    digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    failures = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.CheckConstraint(
            condition=(models.Q(invitation__isnull=False, general__isnull=True, training_link__isnull=True)
                       | models.Q(invitation__isnull=True, general__isnull=False, training_link__isnull=True)
                       | models.Q(invitation__isnull=True, general__isnull=True, training_link__isnull=False)),
            name="guest_challenge_exactly_one_invitation",
        )]


class Attempt(models.Model):
    exam_version = models.ForeignKey('ExamVersion', null=True, blank=True, default=None, db_default=None, editable=False,
                                    on_delete=models.PROTECT, related_name='attempts')
    style = models.CharField(
        max_length=16, choices=[("internal", "Internal training exam"), ("standard", "Standard exam")],
        default="internal", db_default="internal",
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT)
    identity = models.ForeignKey(Identity, on_delete=models.PROTECT)
    invitation = models.ForeignKey(
        Invitation, null=True, blank=True, on_delete=models.PROTECT
    )
    number = models.PositiveIntegerField()
    run = models.CharField(max_length=32, blank=True, default="", db_default="")
    status = models.CharField(max_length=20, default="in_progress")
    # Freeze questions, solutions, weights, and pass threshold at start.
    snapshot = models.JSONField(default=list)
    pass_score = models.PositiveSmallIntegerField()
    answers = models.JSONField(default=dict)
    answer_revision = models.PositiveIntegerField(default=0)
    grading_revision = models.PositiveIntegerField(default=0)
    # Navigation is frozen at start; completed-review visibility remains live.
    allow_skip = models.BooleanField(default=True)
    unlocked_question_count = models.PositiveSmallIntegerField(default=1)
    manual_grades = models.JSONField(default=dict)
    score = models.FloatField(null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    # Set at start; untimed deadlines follow exam closing-time edits while running.
    # Monitor extensions/reopenings keep their own deadline; NO_TIME_LIMIT is untimed.
    deadline = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    graded_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    last_saved_at = models.DateTimeField(null=True, blank=True)
    extra_time_minutes = models.PositiveSmallIntegerField(default=0)
    reopen_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["exam", "identity", "number"], name="unique_attempt_number"
            ),
            models.CheckConstraint(
                condition=models.Q(
                    unlocked_question_count__gte=1, unlocked_question_count__lte=200
                ),
                name="bounded_unlocked_questions",
            ),
            models.CheckConstraint(
                condition=models.Q(extra_time_minutes__lte=1440),
                name="bounded_attempt_extra_time",
            ),
        ]


class AnswerFile(models.Model):
    """One replaceable submission per frozen question, optionally awaiting a phone upload."""
    attempt = models.ForeignKey(Attempt, related_name='answer_files', on_delete=models.CASCADE)
    question_id = models.PositiveBigIntegerField()
    name = models.CharField(max_length=120, blank=True)
    data = models.BinaryField(default=bytes)
    uploaded_at = models.DateTimeField(null=True)
    token_hash = models.CharField(max_length=64, null=True, unique=True)
    expires_at = models.DateTimeField(null=True)
    run = models.CharField(max_length=32, blank=True)
    reopen_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['attempt', 'question_id'], name='one_answer_file_per_question'),
        ]


class AttemptTimeExtension(models.Model):
    # The client retains this key across uncertain network outcomes.
    id = models.UUIDField(primary_key=True, editable=False)
    attempt = models.ForeignKey(Attempt, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    minutes = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=500)
    previous_deadline = models.DateTimeField()
    new_deadline = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(minutes__gte=1, minutes__lte=240),
                name="bounded_extension_minutes",
            ),
        ]


class AttemptReopening(models.Model):
    """An immutable copy of the withdrawn submission and its reopening grant."""

    id = models.UUIDField(primary_key=True, editable=False)
    attempt = models.ForeignKey(Attempt, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    minutes = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=500)
    previous_submission = models.JSONField()
    new_deadline = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(minutes__gte=1, minutes__lte=240),
                name="bounded_reopening_minutes",
            ),
        ]


class MarksImport(models.Model):
    """A reviewed plan and durable receipt for an atomic marks import."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT)
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    reason = models.CharField(max_length=500)
    status = models.CharField(max_length=12, default="preview")
    plan = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]


class ExamPreview(models.Model):
    """Private instructor trials, deliberately outside participant evidence."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE)
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    mode = models.CharField(
        max_length=20,
        choices=[("learner", "Learner simulation"), ("unrestricted", "Untimed test")],
    )
    status = models.CharField(max_length=20, default="in_progress")
    snapshot = models.JSONField(default=list)
    pass_score = models.PositiveSmallIntegerField()
    answers = models.JSONField(default=dict)
    answer_revision = models.PositiveIntegerField(default=0)
    allow_skip = models.BooleanField(default=True)
    unlocked_question_count = models.PositiveSmallIntegerField(default=1)
    manual_grades = models.JSONField(default=dict)
    score = models.FloatField(null=True, blank=True)
    passed = models.BooleanField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    # Learner previews use timing.NO_TIME_LIMIT when untimed; unrestricted use NULL.
    deadline = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(db_index=True)

    @property
    def number(self):
        return 1

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=models.Q(
                    unlocked_question_count__gte=1, unlocked_question_count__lte=200
                ),
                name="bounded_preview_unlocks",
            ),
            models.CheckConstraint(
                condition=models.Q(mode="learner", deadline__isnull=False)
                | models.Q(mode="unrestricted", deadline__isnull=True),
                name="valid_preview_timing",
            ),
        ]


class AuditEvent(models.Model):
    actor = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    target = models.CharField(max_length=200)
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class ProfileEmailChange(models.Model):
    """One short-lived, session-bound address change per account."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    current_email = models.EmailField(blank=True)
    new_email = models.EmailField()
    digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    failures = models.PositiveSmallIntegerField(default=0)


class EmailCode(models.Model):
    email = models.EmailField(unique=True)
    digest = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    failures = models.PositiveSmallIntegerField(default=0)


class AuthRate(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    count = models.PositiveIntegerField(default=0)
    window = models.DateTimeField()


class EmailQueueState(models.Model):
    """Singleton mailbox circuit state; active_email serializes queued sends."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    paused_until = models.DateTimeField(null=True, blank=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    accepted_total = models.PositiveBigIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)
    active_email = models.ForeignKey("OutboundEmail", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.CheckConstraint(condition=models.Q(id=1), name="single_email_queue_state")]


class OutboundEmail(models.Model):
    """Notification queue and delivery evidence; verification entries have no bodies."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        SENDING = "sending", "Sending"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        CANCELLED = "cancelled", "Cancelled"

    kind = models.CharField(max_length=40)
    recipient_user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="outbound_emails",
    )
    to_email = models.EmailField()
    subject = models.CharField(max_length=500, blank=True)
    body_text = models.TextField(blank=True)
    body_html = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=200, blank=True)
    # While sending this is the claim timestamp, for crash recovery.
    next_attempt_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="created_outbound_emails",
    )
    context = models.JSONField(default=dict)
    dedupe_key = models.CharField(max_length=200, unique=True, null=True, blank=True)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["status", "next_attempt_at", "id"], name="outbound_queue_idx"),
            models.Index(fields=["status", "sent_at"], name="outbound_accepted_idx"),
        ]


class CourseAssessment(models.Model):
    allow_before_session_end = models.BooleanField(default=True, db_default=False)
    RELEASES = (("immediate", "Immediate"), ("after_session", "After session"), ("after_completion", "After course completion"),
                ("required", "Required training"))
    release = models.CharField(max_length=16, default="immediate", db_default="immediate", choices=RELEASES)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='assessment_links')
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='assessment_links')
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering: ClassVar[list[str]] = ['created_at', 'id']
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['course', 'exam'], name='unique_course_assessment')]


class DefinitionVersionQuerySet(models.QuerySet):
    def update(self, **kwargs):
        # Account deletion may clear attribution, as it does for QuestionFigure.
        if kwargs != {'actor': None}:
            raise ValueError('Definition versions are immutable.')
        return super().update(**kwargs)

    def delete(self):
        raise ValueError('Definition versions cannot be deleted individually.')


class DefinitionVersion(models.Model):
    number = models.PositiveIntegerField()
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    actor = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    snapshot = models.JSONField()
    content_hash = models.CharField(max_length=64)
    # Baseline means first observed now; it does not reconstruct earlier edits.
    baseline = models.BooleanField(default=False)
    objects = models.Manager.from_queryset(DefinitionVersionQuerySet)()

    class Meta:
        abstract = True
        ordering: ClassVar[list[str]] = ['-number']

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError('Definition versions are immutable.')
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError('Definition versions cannot be deleted individually.')


class ExamVersion(DefinitionVersion):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='versions')

    class Meta(DefinitionVersion.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['exam', 'number'], name='unique_exam_version'),
                       models.CheckConstraint(condition=models.Q(number__gte=1), name='positive_exam_version')]


class CourseVersion(DefinitionVersion):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='versions')

    class Meta(DefinitionVersion.Meta):
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['course', 'number'], name='unique_course_version'),
                       models.CheckConstraint(condition=models.Q(number__gte=1), name='positive_course_version')]


# Cover ORM deletes (including cascades) and related-manager bulk writes.
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver


def sync_primary_exam_course(exam_id):
    primary = CourseAssessment.objects.filter(exam_id=exam_id).values_list('course_id', flat=True).first()
    Exam.objects.filter(pk=exam_id).update(course_id=primary)


@receiver(post_save, sender=CourseAssessment)
@receiver(post_delete, sender=CourseAssessment)
def assessment_primary_changed(sender, instance, **kwargs):
    sync_primary_exam_course(instance.exam_id)


@receiver(pre_delete, sender=Course)
def remember_course_assessments(sender, instance, **kwargs):
    instance._assessment_exam_ids = list(instance.assessment_links.values_list('exam_id', flat=True))


@receiver(post_delete, sender=Course)
def deleted_course_primary(sender, instance, **kwargs):
    for exam_id in getattr(instance, '_assessment_exam_ids', []):
        sync_primary_exam_course(exam_id)


@receiver(m2m_changed, sender=Exam.courses.through)
def assessment_many_changed(sender, instance, action, reverse, pk_set, **kwargs):
    if action == 'pre_clear' and reverse:
        instance._assessment_exam_ids = list(instance.assessment_links.values_list('exam_id', flat=True))
    if action in ('post_add', 'post_remove', 'post_clear'):
        ids = (pk_set if pk_set is not None else getattr(instance, '_assessment_exam_ids', [])) if reverse else [instance.pk]
        for exam_id in ids:
            sync_primary_exam_course(exam_id)


class TrainingRequest(models.Model):
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    request_id = models.UUIDField()
    response = models.JSONField(default=dict)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.UniqueConstraint(fields=['owner', 'request_id'], name='unique_training_request')]


class ReminderBatch(models.Model):
    session = models.ForeignKey(CourseSession, on_delete=models.CASCADE, related_name='reminder_batches')
    exam = models.ForeignKey(Exam, null=True, on_delete=models.CASCADE)
    kind = models.CharField(max_length=32)
    event_at = models.DateTimeField()
    event_end = models.DateTimeField(null=True)
    scheduled_at = models.DateTimeField()
    produced_at = models.DateTimeField(auto_now_add=True)
    key = models.CharField(max_length=180, unique=True)


class SystemSettings(models.Model):
    """One optional row; an absent row preserves deployment defaults."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    organization_name = models.CharField(max_length=80, blank=True)
    logo = models.BinaryField(default=bytes, blank=True)
    logo_hash = models.CharField(max_length=64, blank=True)
    logo_size = models.PositiveIntegerField(default=0)
    logo_width = models.PositiveSmallIntegerField(default=0)
    logo_height = models.PositiveSmallIntegerField(default=0)
    languages = models.JSONField(default=list, blank=True)
    sign_in_provider = models.CharField(max_length=10, default="none")
    sign_in_fields = models.JSONField(default=dict, blank=True)
    email_provider = models.CharField(max_length=10, default="off")
    email_fields = models.JSONField(default=dict, blank=True)
    options = models.JSONField(default=dict, blank=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.CheckConstraint(condition=models.Q(id=1), name="singleton_system_settings")]


class ResultsFolderAccount(models.Model):
    """Optional site-wide credentials, independent of SystemSettings."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    account = models.CharField(max_length=200)
    password = models.TextField(blank=True)  # runtime_settings.encrypt token, never plaintext
    refused = models.BooleanField(default=False)
    tested_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [models.CheckConstraint(condition=models.Q(id=1), name="singleton_results_folder_account")]


class PassedResultFolder(models.Model):
    exam = models.OneToOneField(Exam, on_delete=models.CASCADE, related_name="passed_result_folder")
    folder = models.CharField(max_length=400)
    content_hash = models.CharField(max_length=64, blank=True)
    file_name = models.CharField(max_length=100, blank=True)
    rows = models.PositiveIntegerField(default=0)
    written_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=16, blank=True)
    failures = models.PositiveIntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)


@receiver(pre_delete, sender=TrainingLink)
def revoke_deleted_training_link(sender, instance, using, **kwargs):
    Invitation.objects.using(using).filter(training_link=instance, revoked=False).update(revoked=True)


class TrainingLevel(models.Model):
    name = models.CharField(max_length=100)
    position = models.PositiveIntegerField(unique=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering: ClassVar = ['position']
        constraints: ClassVar = [
            models.UniqueConstraint(Lower('name'), name='unique_training_level_name'),
            models.CheckConstraint(condition=models.Q(position__gte=1), name='positive_training_position'),
        ]


class TrainingCohort(models.Model):
    name = models.CharField(max_length=100)
    level = models.ForeignKey(TrainingLevel, on_delete=models.PROTECT)
    supervisor = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name='led_cohorts')
    members = models.ManyToManyField(User, related_name='training_cohorts', blank=True)
    capacity = models.PositiveIntegerField()
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering: ClassVar = ['name', 'pk']
        constraints: ClassVar = [
            models.UniqueConstraint(Lower('name'), name='unique_training_cohort_name'),
            models.CheckConstraint(condition=models.Q(capacity__range=(1, 10000)), name='valid_cohort_capacity'),
        ]


class LearningProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='learning_profile')
    level = models.ForeignKey(TrainingLevel, null=True, on_delete=models.PROTECT)
    supervisor = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name='direct_reports')
    bio = models.CharField(max_length=1000, blank=True)
    goals = models.CharField(max_length=1000, blank=True)
    expertise = models.CharField(max_length=500, blank=True)
    office_hours = models.CharField(max_length=300, blank=True)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar = [
            models.CheckConstraint(condition=~models.Q(user=models.F('supervisor')), name='no_self_supervision'),
        ]


class PreservedAnswerFile(models.Model):
    """Read-only evidence from the submission withdrawn by a reopening."""
    reopening = models.ForeignKey(AttemptReopening, on_delete=models.CASCADE)
    question_id = models.PositiveBigIntegerField()
    name = models.CharField(max_length=120)
    data = models.BinaryField()

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['reopening', 'question_id'], name='one_preserved_file_per_question'),
        ]


class LegacyQuestionSet(models.Model):
    """A reusable, owner-scoped draw instruction. The exam still stores its own question copies."""
    owner = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=60)
    draw = models.PositiveSmallIntegerField()
    points = models.FloatField()
    bank_ids = models.JSONField()


class LegacyQuestionSource(models.Model):
    question = models.OneToOneField(Question, on_delete=models.CASCADE, related_name='legacy_source')
    bank = models.ForeignKey(BankQuestion, on_delete=models.CASCADE)
    pool = models.ForeignKey(LegacyQuestionSet, null=True, on_delete=models.SET_NULL)


class LegacySitting(models.Model):
    """Stable numeric handle for clients that cannot represent a UUID in the legacy URL."""
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE)
    course = models.ForeignKey(Course, null=True, on_delete=models.SET_NULL)


class LegacyAnswer(models.Model):
    sitting = models.ForeignKey(LegacySitting, on_delete=models.CASCADE)
    # References a frozen snapshot entry, not a mutable authored question.
    question_id = models.PositiveBigIntegerField()

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=['sitting', 'question_id'], name='unique_legacy_answer'),
        ]


class TrainingCost(models.Model):
    key = models.UUIDField(unique=True)
    course = models.ForeignKey(Course, null=True, on_delete=models.SET_NULL)
    title = models.CharField(max_length=200)
    date = models.DateField()
    currency = models.CharField(max_length=3, choices=[('USD', 'USD'), ('TWD', 'TWD')])
    kind = models.CharField(max_length=7, choices=[('expense', 'Expense'), ('income', 'Income')])
    cents = models.PositiveBigIntegerField()
    description = models.CharField(max_length=180)
    voided_at = models.DateTimeField(null=True)

    class Meta:
        indexes: ClassVar = [models.Index(fields=['currency', 'voided_at', '-date', '-id'])]
        constraints: ClassVar = [
            models.CheckConstraint(condition=models.Q(cents__gt=0), name='positive_training_cost'),
        ]


class ProgramJob(models.Model):
    """A replaceable work item. Attempt sources and hidden tests remain on their frozen owner."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, null=True)
    preview = models.ForeignKey(ExamPreview, on_delete=models.CASCADE, null=True)
    practice = models.ForeignKey(PracticeProgress, on_delete=models.CASCADE, null=True)
    bank = models.ForeignKey(BankQuestion, on_delete=models.CASCADE, null=True)
    author = models.ForeignKey(User, on_delete=models.CASCADE, null=True)
    bank_source = models.TextField(blank=True)
    question_id = models.PositiveBigIntegerField()
    signature = models.CharField(max_length=64)
    status = models.CharField(max_length=10, default='queued')
    tries = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)
    result = models.JSONField(default=dict)

    class Meta:
        constraints: ClassVar = [
            models.UniqueConstraint(fields=[target, 'question_id'], name=f'one_program_per_{target}')
            for target in ('attempt', 'preview', 'practice')
        ] + [
            models.UniqueConstraint(fields=['bank', 'author'], name='one_program_per_author_bank'),
            models.CheckConstraint(condition=(
                models.Q(attempt__isnull=False, preview=None, practice=None, bank=None, author=None) |
                models.Q(attempt=None, preview__isnull=False, practice=None, bank=None, author=None) |
                models.Q(attempt=None, preview=None, practice__isnull=False, bank=None, author=None) |
                models.Q(attempt=None, preview=None, practice=None, bank__isnull=False, author__isnull=False)
            ), name='one_program_source'),
        ]
        indexes: ClassVar = [models.Index(fields=['status', 'available_at'], name='program_jobs_due')]
