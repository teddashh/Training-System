import secrets
from datetime import timedelta
from typing import ClassVar

from django.db import transaction
from django.db.models import (
    Avg,
    Case,
    Count,
    IntegerField,
    Prefetch,
    Q,
    Value,
    When,
)
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework import viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .access import (
    AdminOnly,
    has_courses,
    has_exams,
    manages_course,
    manages_exam,
    people_access,
    require_exam,
    require_results,
    role_access,
    scope,
    scope_q,
    system_admin,
)
from .course_sessions import course_queryset
from .directory_pages import DirectoryPagination, directory_page
from .enrollments import (
    check_learning_access,
    enroll,
    enrollment_data,
    roster,
)
from .enrollments import review as review_course_enrollment
from .general_invitations import (
    check_general,
    general_info,
    mailbox_limit,
    pending_general,
    personal_for_general,
)
from .i18n import translate
from .models import (
    Attempt,
    AttemptBudget,
    Course,
    Enrollment,
    Exam,
    GeneralInvitation,
    GuestEmailChallenge,
    Invitation,
    Question,
    User,
)
from .programs import safe_question
from .runtime_settings import (
    from_email,
    mail_enabled,
    option,
    verification_brand,
    verification_heading,
)
from .serializers import (
    CourseSerializer,
    ExamSerializer,
    UserSerializer,
)
from .services import (
    apply_manual_grades,
    audit,
    check_invite,
    finalize,
    hash_token,
    identity_for_user,
    next_attempt_at,
    public_attempt,
    public_start_attempt,
    record_answers,
    run_gate,
    start_attempt,
)


class DuplicateEnabled(IsAuthenticated):
    def has_permission(self, request, view):
        if not option('duplicate'):
            raise NotFound()
        return super().has_permission(request, view)


class Users(viewsets.ModelViewSet):
    permission_classes: ClassVar[list[type]] = [AdminOnly]
    queryset = User.objects.all().order_by("id")
    serializer_class = UserSerializer
    http_method_names: ClassVar[list[str]] = ["get", "post", "patch", "head", "options"]

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        # Read local access decisions after any in-flight directory write completes.
        get_object_or_404(self.get_queryset().select_for_update(), pk=kwargs['pk'])
        return super().update(request, *args, **kwargs)

    def get_queryset(self):
        from .people import filter_people
        qs = super().get_queryset()
        return filter_people(qs, self.request.query_params) if self.action == 'list' else qs

    def list(self, request, *args, **kwargs):
        from .people import departments
        rows, pagination = directory_page(self.get_queryset(), request.query_params)
        return Response({**pagination, 'results': self.get_serializer(rows, many=True).data,
                         'departments': departments()})

    @transaction.atomic
    def perform_create(self, serializer):
        user = serializer.save()
        identity_for_user(user)
        audit(self.request.user, "user.created", user.id)

    @transaction.atomic
    def perform_update(self, serializer):
        user = serializer.instance
        if user.id == self.request.user.id and (
            not role_access(serializer.validated_data.get("role", user.role))["system_admin"]
            or serializer.validated_data.get("is_active") is False
        ):
            raise ValidationError(
                translate(
                    "You cannot disable yourself or remove your own administrator role."
                )
            )
        serializer.save()
        audit(self.request.user, "user.updated", user.id)


class Courses(viewsets.ModelViewSet):
    serializer_class = CourseSerializer
    pagination_class = DirectoryPagination
    http_method_names: ClassVar[list[str]] = ["get", "post", "patch", "delete", "head", "options"]

    @action(detail=True, methods=['post'], permission_classes=[DuplicateEnabled])
    def duplicate(self, request, pk=None):
        from .duplication import copied_files, duplicate_course, file_failure
        # Keep cleanup outside atomic: commit/serialization failures also remove files.
        try:
            with copied_files() as paths, transaction.atomic():
                get_object_or_404(Course.objects.select_for_update(), pk=pk)
                source = self.get_object()
                if not manages_course(request.user, source) or not has_courses(request.user):
                    raise PermissionDenied()
                exams = {exam.pk: exam for exam in Exam.objects.select_for_update(no_key=True, of=('self',)).filter(
                    assessment_links__course=source).order_by('pk')}
                if any(not manages_exam(request.user, exam) or not has_exams(request.user) for exam in exams.values()):
                    raise PermissionDenied(translate('You must be able to edit every linked exam to duplicate this course.'))
                course, copied = duplicate_course(source, exams, request.user, paths)
                return Response({**self.get_serializer(course).data, 'copied_exams': copied}, status=201)
        except OSError:
            raise file_failure()

    @action(detail=True, methods=['get'], url_path='deletion-preview')
    def deletion_preview(self, request, pk=None):
        from .lifecycle import deletion_preview
        return Response(deletion_preview(request.user, Course, pk))

    def destroy(self, request, pk=None):
        from .lifecycle import delete_training
        delete_training(request.user, Course, pk, request.data)
        return Response(status=204)

    @action(detail=True, methods=['post'], url_path='cancel-training')
    def cancel_training(self, request, pk=None):
        from .lifecycle import cancel_training
        return Response(cancel_training(request.user, pk, request.data))

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = response.get("Cache-Control", "no-store")
        return response

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        from .admission import lock_policy_edit
        lock_policy_edit(request, kwargs["pk"])
        # Serialize policy changes with admissions, completions and SCORM writes.
        get_object_or_404(Course.objects.select_for_update(), pk=kwargs["pk"])
        return super().update(request, *args, **kwargs)

    def get_queryset(self):
        # Roster reads refresh the whole authorized course once, inside roster().
        qs = course_queryset(self.request.user, refresh_completion=self.action not in ('enrollments', 'duplicate')).order_by("-created_at", "-pk")
        if self.action == 'list':
            term = self.request.query_params.get('search', '').strip()[:200]
            if term:
                lookup = Q(title__icontains=term) | Q(description__icontains=term) | Q(category__icontains=term)
                if term.upper().startswith('TRN-') and term[4:].isdecimal() and len(term) <= 22:
                    lookup |= Q(pk=int(term[4:]))
                qs = qs.filter(lookup)
        visible = Q(published=True) & (Q(release_at__isnull=True) | Q(release_at__lte=timezone.now()))
        if scope(self.request.user, 'courses') == 'all':
            return qs
        from .admission import has_link, visible_courses
        permitted = visible_courses(self.request.user)
        pk = self.kwargs.get('pk')
        if pk and pk in self.request.session.get('course_grants', {}):
            target = Course.objects.only('registration_key').filter(pk=pk).first()
            if target and has_link(self.request, target):
                permitted |= Q(pk=pk)
        return qs.filter((visible & permitted) | scope_q(self.request.user, 'courses'))

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        from .admission import lock_policy_edit
        lock_policy_edit(request)
        return super().create(request, *args, **kwargs)

    @action(detail=True, methods=['get'], permission_classes=[DuplicateEnabled])
    def portable(self, request, pk=None):
        from .portable_courses import export_course
        return export_course(request, pk)

    @action(detail=False, methods=['post'], permission_classes=[DuplicateEnabled])
    def restore(self, request):
        from .portable_courses import restore_course
        return restore_course(request)

    @action(detail=True, methods=['get', 'post'])
    def lessons(self, request, pk=None):
        from .lessons import lessons
        return lessons(request, pk)

    @action(detail=True, methods=['post'], url_path=r'lessons/(?P<lesson_id>\d+)/activity')
    def lesson_activity(self, request, pk=None, lesson_id=None):
        from .lesson_activity import activity
        return activity(request, pk, lesson_id)

    @action(detail=True, methods=['get'], url_path=r'lessons/(?P<lesson_id>\d+)/statistics')
    def lesson_statistics(self, request, pk=None, lesson_id=None):
        from .lesson_activity import statistics
        return statistics(request, pk, lesson_id)

    @action(detail=False, methods=['get'])
    def teaching(self, request):
        from .teaching import assignments
        return Response(assignments(request.user))

    @action(detail=True, methods=['get'], url_path='teaching-options')
    def teaching_options(self, request, pk=None):
        from .teaching import candidates
        return Response(candidates(request.user, pk, request.query_params))

    @action(detail=True, methods=['get', 'post'], url_path='teaching-team')
    def teaching_team(self, request, pk=None):
        from .teaching import change_team, managed_course, team
        if request.method == 'POST':
            return Response(change_team(request.user, pk, request.data))
        return Response(team(managed_course(request.user, pk)))

    @action(detail=False, methods=['get'], url_path='prerequisite-options')
    def prerequisite_options(self, request):
        if not has_courses(request.user):
            raise PermissionDenied()
        published = Q(published=True, hidden=False) & (Q(release_at__isnull=True) | Q(release_at__lte=timezone.now()))
        rows = Course.objects.filter(published | scope_q(request.user, 'courses')).order_by('title', 'id')
        return Response(list(rows.values('id', 'title')))

    @action(detail=False, methods=['get'])
    def mine(self, request):
        from .models import LearningAssignment
        mine = Enrollment.objects.filter(user=request.user).filter(
            ~Q(status__in=['cancelled', 'rejected']) | Q(progress__gt=0) | Q(progress_known=False) | Q(completed_at__isnull=False)
        ).values('course_id')
        assigned = LearningAssignment.objects.filter(user=request.user, cancelled_at=None).values('course_id')
        # Personal learning follows publication even for organizers. Keep the underlying
        # enrollment/assignment history so republishing restores the same progress.
        rows = course_queryset(request.user).filter(published=True).filter(Q(pk__in=mine) | Q(pk__in=assigned)).order_by('title')
        return Response(self.get_serializer(rows, many=True).data)

    @transaction.atomic
    def perform_create(self, serializer):
        if not has_courses(self.request.user):
            raise PermissionDenied()
        course = serializer.save(owner=self.request.user)
        audit(self.request.user, "course.created", course.id)

    def perform_update(self, serializer):
        if not manages_course(self.request.user, serializer.instance):
            raise PermissionDenied()
        changed = [key for key, value in serializer.validated_data.items()
                   if getattr(serializer.instance, key) != value]
        serializer.save()
        audit(self.request.user, "course.updated", serializer.instance.id, {'fields': changed})
        serializer.instance.__dict__.pop('current_version_number', None)

    @action(detail=True, methods=['get', 'post', 'patch'], url_path='assessments')
    @transaction.atomic
    def assessments(self, request, pk=None):
        course = get_object_or_404(Course.objects.select_for_update(), pk=pk)
        if not manages_course(request.user, course):
            raise PermissionDenied()
        if request.method in ('POST', 'PATCH'):
            from rest_framework import serializers

            from .models import CourseAssessment

            class LinkInput(serializers.Serializer):
                exam = serializers.IntegerField(min_value=1)
                attach = serializers.BooleanField(default=True)
                release = serializers.ChoiceField(choices=CourseAssessment.RELEASES, required=False)
                allow_before_session_end = serializers.BooleanField(required=False)
                publish = serializers.BooleanField(default=False)
            form = LinkInput(data=request.data)
            if request.method == 'PATCH':
                form.fields.pop('attach')
                form.fields.pop('publish')
            form.is_valid(raise_exception=True)
            if request.method == 'PATCH' and not any(key in form.validated_data for key in ('release', 'allow_before_session_end')):
                raise ValidationError({'release': [form.fields['release'].error_messages['required']]})
            from .assessments import check_requirement_change, require_release
            require_release(course, form.validated_data.get('release'))
            exam = get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=form.validated_data['exam'])
            attach = form.validated_data.get('attach', True)
            if request.method == 'PATCH':
                link = get_object_or_404(CourseAssessment, course=course, exam=exam)
                link.exam = exam
                check_requirement_change(request.user, link, form.validated_data.get('release'))
                changed = []
                for field in ('release', 'allow_before_session_end'):
                    if field in form.validated_data and getattr(link, field) != form.validated_data[field]:
                        setattr(link, field, form.validated_data[field])
                        changed.append(field)
                if changed:
                    link.save(update_fields=changed)
                    audit(request.user, 'course.assessment_release', course.pk,
                          {'exam': exam.pk, 'release': link.release, 'allow_before_session_end': link.allow_before_session_end})
            elif attach:
                from .assessments import attach_quiz
                attach_quiz(request.user, course, exam, release=form.validated_data.get('release'),
                            publish=form.validated_data.get('publish', False),
                            allow_before_session_end=form.validated_data.get('allow_before_session_end'))
            elif request.method == 'POST':
                if exam.assessment_links.filter(release='required').exists():
                    raise ValidationError(translate('This required exam must stay linked to its course.'))
                deleted, _ = CourseAssessment.objects.filter(course=course, exam=exam).delete()
                if deleted:
                    audit(request.user, 'course.assessment_detached', course.pk, {'exam': exam.pk})
        from .assessments import exam_queryset, option, requirement_history
        from .services import exam_audience_sets
        membership = exam_audience_sets(request.user, refresh_completion=False)
        linked, available = [], []
        for exam in requirement_history(exam_queryset(request.user)).order_by('title', 'id'):
            linked_here = any(link.course_id == course.pk for link in exam.assessment_links.all())
            if not linked_here and any(link.release == 'required' for link in exam.assessment_links.all()):
                continue
            if not linked_here and exam.audience == 'invitation' and not manages_exam(request.user, exam):
                continue
            (linked if linked_here else available).append(option(exam, request.user, course.pk, membership))
        order = {exam_id: index for index, exam_id in enumerate(course.assessment_links.values_list('exam_id', flat=True))}
        linked.sort(key=lambda row: order[row['id']])
        return Response({'linked': linked, 'available': available})

    @action(detail=True, methods=['post'], url_path='registration-link')
    def registration_link(self, request, pk=None):
        from .registration import registration_link
        return registration_link(request.user, pk, request.data)

    @action(detail=True, methods=["post"])
    def enroll(self, request, pk=None):
        course = self.get_object()
        row = enroll(request.user, course.pk, request.data, request=request)
        return Response(enrollment_data(row))

    @action(detail=True, methods=["get"])
    def enrollments(self, request, pk=None):
        return Response(roster(request.user, self.get_object(), request.query_params))

    @action(detail=True, methods=['get', 'post'])
    def sessions(self, request, pk=None):
        from .course_sessions import save_session, visible_sessions
        course = self.get_object()
        if request.method == 'GET':
            return Response(visible_sessions(request.user, course))
        return Response(save_session(request.user, course.pk, request.data), status=201)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'sessions/(?P<session_id>\d+)')
    def session_detail(self, request, pk=None, session_id=None):
        from .course_sessions import delete_session, save_session
        self.get_object()
        if request.method == 'DELETE':
            delete_session(request.user, pk, session_id)
            return Response(status=204)
        return Response(save_session(request.user, pk, request.data, session_id))

    @action(detail=True, methods=['post'], url_path='cancel-registration')
    def cancel_registration(self, request, pk=None):
        from .course_sessions import cancel_registration
        self.get_object()
        return Response(cancel_registration(request.user, pk, request.data))

    @action(
        detail=True,
        methods=["post"],
        url_path=r"enrollments/(?P<enrollment_id>\d+)/review",
    )
    def review_enrollment(self, request, pk=None, enrollment_id=None):
        self.get_object()
        return review_course_enrollment(request.user, pk, enrollment_id, request.data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def content(self, request, pk=None):
        course = self.get_object()
        check_learning_access(request.user, course)
        from .material_timing import lessons_state
        data = self.get_serializer(course).data
        if lessons_state(course, request.user) == 'open' and not course.packages.exists():
            data['has_lessons'] = course.lessons.filter(published=True).exists()
            if not data['has_lessons'] and not course.blocks:
                return Response(data)
            from .attendance import record_content_access
            from .course_grades import module_summary, native_modules
            from .enrollments import user_enrollment
            record_content_access(request.user, course)
            data['modules'] = module_summary(native_modules(course.blocks), user_enrollment(request.user, course))
        return Response(data)

    @action(detail=True, methods=['get', 'post'])
    def announcements(self, request, pk=None):
        from .course_communication import announcements
        return announcements(request, pk)

    @action(detail=False, methods=['get', 'post'])
    def inbox(self, request):
        from .course_communication import inbox
        return inbox(request)

    @action(detail=True, methods=['get', 'post'])
    def discussion(self, request, pk=None):
        from .course_communication import discussion
        return discussion(request, pk)

    @action(detail=True, methods=['get', 'post'])
    def grades(self, request, pk=None):
        from .course_grades import grade_report
        return grade_report(request, pk)

    @action(detail=True, methods=['get', 'post'], url_path=r'sessions/(?P<session_id>\d+)/attendance')
    def attendance(self, request, pk=None, session_id=None):
        from .attendance import attendance_data, mark_attendance, session_for_manager
        if request.method == 'POST':
            return Response(mark_attendance(request.user, pk, session_id, request.data))
        session = session_for_manager(request.user, pk, session_id, allow_teaching=True)
        return Response(attendance_data(session, request.user))

    @action(detail=True, methods=['get'], url_path=r'sessions/(?P<session_id>\d+)/export')
    def session_export(self, request, pk=None, session_id=None):
        from .session_exports import session_export
        return session_export(request, pk, session_id)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def complete(self, request, pk=None):
        self.get_object()
        course = get_object_or_404(Course.objects.select_for_update(), pk=pk)
        check_learning_access(request.user, course)
        from .material_timing import lessons_state
        if lessons_state(course, request.user) != 'open':
            raise PermissionDenied(translate('Lessons are not available now.'))
        if course.packages.exists() or not course.blocks:
            raise ValidationError(
                translate(
                    "SCORM completion must be reported by the player. Empty content cannot be completed."
                )
            )
        from .course_grades import complete_modules
        return Response(complete_modules(course, request.user, request.data))


class Exams(viewsets.ModelViewSet):
    serializer_class = ExamSerializer
    http_method_names: ClassVar[list[str]] = ["get", "post", "patch", "delete", "head", "options"]

    @action(detail=True, methods=['post'], permission_classes=[DuplicateEnabled])
    @transaction.atomic
    def duplicate(self, request, pk=None):
        from .duplication import duplicate_exam
        get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=pk)
        source = self.get_object()
        require_exam(request.user, source)
        if not has_exams(request.user):
            raise PermissionDenied()
        return Response(self.get_serializer(duplicate_exam(source, request.user)).data, status=201)

    @action(detail=True, methods=['get'], url_path='deletion-preview')
    def deletion_preview(self, request, pk=None):
        from .lifecycle import deletion_preview
        return Response(deletion_preview(request.user, Exam, pk))

    def destroy(self, request, pk=None):
        from .lifecycle import delete_training
        delete_training(request.user, Exam, pk, request.data)
        return Response(status=204)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        # Validate the linked course against a fresh row, serialized with course-side linking.
        from .versioning import check_exam_link_courses, lock_exam_link_courses
        changing_links = 'courses' in request.data or 'course' in request.data
        if changing_links:
            requested = request.data.get('courses', [])
            requested = list(requested) if isinstance(requested, (list, tuple)) else []
            requested.append(request.data.get('course'))
            locked_ids = lock_exam_link_courses(kwargs['pk'], requested)
        exam = get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=kwargs['pk'])
        if changing_links:
            check_exam_link_courses(exam, locked_ids)
        return super().update(request, *args, **kwargs)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['audience_sets'] = self.audience_sets()
        return context

    def audience_sets(self):
        from .services import exam_audience_sets
        if not hasattr(self, '_audience_sets'):
            self._audience_sets = exam_audience_sets(self.request.user, refresh_completion=self.action != 'duplicate')
        return self._audience_sets

    def get_queryset(self):
        from .assessments import exam_queryset
        if self.action == 'start':
            qs = Exam.objects.all()
        else:
            qs = exam_queryset(self.request.user)
            # Only management responses can serialize questions/answers.
            if has_exams(self.request.user):
                qs = qs.prefetch_related('allowed_users', 'allowed_groups', Prefetch(
                    'questions', queryset=Question.objects.select_related('figure').defer('figure__data')))
        qs = qs.order_by('-created_at')
        if scope(self.request.user, 'exams') == 'all':
            return qs
        membership = self.audience_sets()
        from .services import visible_exam
        candidates = Exam.objects.filter(published=True).only('id', 'audience', 'allowed_departments')
        if 'pk' in self.kwargs:
            try:
                candidates = candidates.filter(pk=self.kwargs['pk'])
            except (ValueError, TypeError, OverflowError):
                return qs.none()
        permitted = [exam.pk for exam in candidates if visible_exam(exam, self.request.user, membership)]
        return qs.filter(Q(pk__in=permitted) | scope_q(self.request.user, 'exams'))

    @action(detail=False, methods=['get'], url_path='link-options')
    def link_options(self, request):
        if request.query_params.get('quizzes') == '1':
            if not has_courses(request.user):
                raise PermissionDenied()
            qs = Exam.objects.annotate(question_count=Count('questions'),
                fixed_count=Count('questions', filter=Q(questions__pool=''))).exclude(audience='invitation').filter(
                Q(published=True) | (Q(owner=request.user, published=False, question_count__gt=0) if has_exams(request.user) else Q(pk__in=[])))
            # Picker capability: these quizzes would wait if early access is turned off (drafts become course-only).
            # The organizer's own quizzes come first: in a long company list those are the ones they are looking for.
            qs = qs.annotate(other=Case(When(owner=request.user, then=Value(0)), default=Value(1), output_field=IntegerField()))
            return Response([{'id': row.pk, 'title': row.title, 'audience': row.audience, 'published': row.published,
                              'starts_at': row.starts_at, 'ends_at': row.ends_at, 'question_count': row.paper_size(),
                              'gated': row.audience == 'course' or (not row.published and row.audience == 'all')}
                             for row in qs.order_by('other', 'title', 'id')])
        if not has_exams(request.user):
            raise PermissionDenied()
        qs = Course.objects.all()
        if scope(request.user, 'exams') != 'all':
            qs = qs.filter(scope_q(request.user, 'courses'))
        return Response(list(qs.order_by('title', 'id').values('id', 'title', 'published')))

    @action(detail=False, methods=["get"], url_path="audience-options")
    def audience_options(self, request):
        if not people_access(request.user):
            raise PermissionDenied()
        from .people import departments, filter_audience_people
        rows, pagination = directory_page(filter_audience_people(User.objects.filter(is_active=True), request.query_params, request.user)
                                       .order_by('display_name', 'id'), request.query_params)
        return Response({**pagination, 'people': list(rows.values('id', 'display_name', 'username', 'department')),
                         'departments': departments(active_only=True)})

    @transaction.atomic
    def perform_create(self, serializer):
        if not has_exams(self.request.user):
            raise PermissionDenied()
        from .versioning import capture_exam_link_versions, lock_exam_link_courses
        requested = [course.pk for course in serializer.validated_data.get('courses', [])]
        if serializer.validated_data.get('course'):
            requested.append(serializer.validated_data['course'].pk)
        lock_exam_link_courses(None, requested)
        exam = serializer.save(owner=self.request.user)
        audit(self.request.user, "exam.created", exam.id)
        capture_exam_link_versions(exam, self.request.user)

    @transaction.atomic
    def perform_update(self, serializer):
        exam = Exam.objects.select_for_update(no_key=True).get(pk=serializer.instance.pk)
        require_exam(self.request.user, exam)
        previous_style = exam.style
        exam = serializer.save()
        detail = getattr(exam, "_deadline_change_detail", None)
        if previous_style != exam.style:
            detail = {**(detail or {}), "style": exam.style, "old_style": previous_style}
        audit(self.request.user, "exam.updated", exam.id, detail)
        exam.__dict__.pop('current_version_number', None)
        from .versioning import capture_exam_link_versions
        capture_exam_link_versions(exam, self.request.user)

    @action(detail=True, methods=["get", "post"])
    def practice(self, request, pk=None):
        from .practice import practice
        return practice(request, pk)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        exam = self.get_object()
        return Response(
            public_start_attempt(start_attempt(exam.id, identity_for_user(request.user), request=request)),
            headers={"Cache-Control": "no-store"},
        )

    @action(detail=True, methods=["get", "post"])
    def budget(self, request, pk=None):
        exam = self.get_object()
        if request.method == 'GET':
            data = self.get_serializer(exam).data
            from .services import exam_opens_for
            data['starts_at'] = exam_opens_for(exam, request.user, self.audience_sets())
            return Response({key: data[key] for key in (
                'id', 'starts_at', 'ends_at', 'available_to_me', 'attempts_remaining',
                'active_attempt_id', 'next_attempt_at', 'next_round_at', 'server_time')})
        require_exam(request.user, exam)
        from .attempt_rounds import change_budget
        return Response(change_budget(request.user, exam.pk, request.data))


def session_invite(request):
    inv = get_object_or_404(
        Invitation.objects.select_related("exam", "identity"),
        pk=request.session.get("guest_invitation"),
    )
    check_invite(inv)
    if inv.require_email_verification and request.session.get(
        "guest_verified_invitation"
    ) != str(inv.pk):
        raise PermissionDenied(
            translate("Verify the recipient email before accessing this exam.")
        )
    return inv


@csrf_protect
@api_view(["POST"])
@permission_classes([AllowAny])
def guest_exchange(request):
    from .training_links import clear_guest
    clear_guest(request)
    token_hash = hash_token(str(request.data.get("token", "")))
    inv = Invitation.objects.select_related("exam", "identity").filter(token_hash=token_hash).first()
    link = None
    if inv:
        check_invite(inv)
    else:
        link = GeneralInvitation.objects.select_related("exam").filter(token_hash=token_hash).first()
        if not link:
            raise PermissionDenied(translate("This invitation link is invalid."))
        check_general(link)
    if link:
        request.session["guest_pending_general"] = str(link.pk)
        return Response(general_info(link))
    if inv.require_email_verification:
        if not mail_enabled():
            raise ValidationError(translate("Email is off."))
        request.session["guest_pending_invitation"] = str(inv.id)
        return Response(verification_info(inv))
    request.session["guest_invitation"] = str(inv.id)
    return Response(guest_info(inv, request))


def verification_info(inv):
    if not mail_enabled():
        raise ValidationError(translate("Email is off."))
    local, domain = inv.verification_email.rsplit("@", 1)
    return {
        "verification_required": True,
        "email_hint": local[:1] + "***@" + domain,
        "title": inv.exam.title,
        "style": inv.exam.style,
    }


def pending_invite(request):
    inv = get_object_or_404(
        Invitation.objects.select_related("exam", "identity"),
        pk=request.session.get("guest_pending_invitation"),
    )
    check_invite(inv)
    if not inv.require_email_verification:
        raise PermissionDenied()
    return inv


def make_guest_challenge(request, email, **binding):
    """Both guest paths use the same expiring, session-bound challenge and mail."""
    from django.conf import settings
    from django.core.mail import send_mail

    from .mail import RecipientDomainError, mail_subject, recipient_domain_detail
    from .notifications import record_verification

    old = request.session.pop("guest_challenge", None)
    if old:
        GuestEmailChallenge.objects.filter(pk=old, **binding).delete()
    GuestEmailChallenge.objects.filter(expires_at__lt=timezone.now()).delete()
    challenge = GuestEmailChallenge(
        **binding, email=email if "general" in binding or "training_link" in binding else "",
        expires_at=timezone.now() + timedelta(minutes=10),
    )
    code = f"{secrets.randbelow(1000000):06d}"
    challenge.digest = hash_token(settings.SECRET_KEY + str(challenge.pk) + code)
    challenge.save()
    request.session["guest_challenge"] = str(challenge.pk)
    try:
        send_mail(
            mail_subject(translate("{organization} training verification", organization=verification_brand(), locale="en")
            if 'training_link' in binding else
            translate("{organization} exam verification", organization=verification_brand(), locale="en")),
            verification_heading() + "Your verification code: "
            + code + "\n" + "Valid for 10 minutes.",
            from_email(), [email],
        )
    except Exception as error:  # noqa: BLE001 - Remove the challenge on every delivery failure.
        challenge.delete()
        request.session.pop("guest_challenge", None)
        record_verification("guest_verification", email, error=error)
        if isinstance(error, RecipientDomainError):
            raise PermissionDenied(recipient_domain_detail())
        return False
    record_verification("guest_verification", email)
    return True


def check_guest_code(request, **binding):
    """Caller owns the transaction; failed entries must commit their counter."""
    from django.conf import settings

    challenge = GuestEmailChallenge.objects.select_for_update().filter(
        pk=request.session.get("guest_challenge"), **binding,
    ).first()
    if not challenge or challenge.expires_at <= timezone.now() or challenge.failures >= 5:
        return None
    digest = hash_token(settings.SECRET_KEY + str(challenge.pk) + str(request.data.get("code", "")))
    if secrets.compare_digest(challenge.digest, digest):
        return challenge
    challenge.failures += 1
    challenge.save(update_fields=["failures"])
    return None


@csrf_protect
@api_view(["POST"])
@permission_classes([AllowAny])
def guest_email_request(request):
    if not mail_enabled():
        raise ValidationError(translate("Email is off."))
    from django.core.exceptions import ValidationError as InvalidEmail
    from django.core.validators import validate_email

    from .auth_views import rate_limit

    training = bool(request.session.get('guest_pending_training'))
    general = bool(request.session.get("guest_pending_general"))
    if general or training:
        from .training_links import pending_training
        link = pending_training(request) if training else pending_general(request)
        binding = {'training_link' if training else 'general': link}
        email = str(request.data.get("email", "")).strip().casefold()
        try:
            if len(email) > 254:
                raise InvalidEmail("")
            validate_email(email)
        except InvalidEmail:
            raise ValidationError(translate("Invalid email format."))
        # A restricted installation says so as soon as the address is entered: no code is made, nothing is logged.
        from .mail import (
            RecipientDomainError,
            check_recipient_domains,
            recipient_domain_detail,
        )
        try:
            check_recipient_domains([email])
        except RecipientDomainError:
            raise ValidationError(recipient_domain_detail())
        rate_limit(request, f"general:{link.pk}:{email}")
        mailbox_limit(email)
        sent = make_guest_challenge(request, email, **binding)
    else:
        inv = pending_invite(request)
        rate_limit(request, "guest:" + str(inv.pk))
        sent = make_guest_challenge(request, inv.verification_email, invitation=inv)
    if not sent:
        return Response({"detail": translate(
            "Email delivery failed. Please try again or contact the organizer."
        )}, status=503)
    return Response({"detail": translate(
        "A verification code has been sent to {email}.", email=email,
    ) if general or training else translate("A verification code has been sent to the invited recipient.")})


@csrf_protect
@api_view(["POST"])
@permission_classes([AllowAny])
def guest_email_verify(request):
    if not mail_enabled():
        raise ValidationError(translate("Email is off."))
    from .auth_views import rate_limit

    training = bool(request.session.get('guest_pending_training'))
    general = bool(request.session.get("guest_pending_general"))
    if general or training:
        from .training_links import pending_training
        link = pending_training(request) if training else pending_general(request)
        binding = {'training_link' if training else 'general': link}
        email = GuestEmailChallenge.objects.filter(
            pk=request.session.get("guest_challenge"), **binding,
        ).values_list("email", flat=True).first() or ""
        rate_limit(request, f"general:{link.pk}:{email}")
    else:
        inv = pending_invite(request)
        rate_limit(request, "guest:" + str(inv.pk))
    with transaction.atomic():
        if training:
            from .training_links import locked_training, visitor_for_training
            link = locked_training(link.pk, require_mail=True)
            challenge = check_guest_code(request, training_link=link)
            if challenge:
                visitor = visitor_for_training(link, challenge.email)
        elif general:
            # Same first lock as start_attempt. Revoke needs general -> invitations
            # and never acquires an exam lock, so it cannot reverse this order.
            Exam.objects.select_for_update(no_key=True).get(pk=link.exam_id)
            link = GeneralInvitation.objects.select_for_update().get(pk=link.pk)
            check_general(link)
            challenge = check_guest_code(request, general=link)
            if challenge:
                inv = personal_for_general(link, challenge.email)
                check_invite(inv)
        else:
            challenge = check_guest_code(request, invitation=inv)
        if challenge:
            challenge.delete()
    if not challenge:
        raise ValidationError(translate("The code is invalid, already used or expired."))
    request.session.cycle_key()
    request.session.pop("guest_pending_invitation", None)
    request.session.pop("guest_pending_general", None)
    request.session.pop("guest_challenge", None)
    request.session.pop('guest_pending_training', None)
    if training:
        from .training_links import training_payload
        request.session['guest_training_visitor'] = visitor.pk
        return Response(training_payload(request, visitor))
    request.session["guest_invitation"] = str(inv.pk)
    request.session["guest_verified_invitation"] = str(inv.pk)
    audit(None, "invitation.email_verified", inv.pk)
    return Response(guest_info(inv, request))


def guest_info(inv, request=None, *, include_materials=True):
    from .guest_materials import guest_rows
    from .invitation_rules import invitation_rules
    rules = invitation_rules(inv)
    required = inv.exam.assessment_links.filter(release='required').exists()
    history = Attempt.objects.filter(exam=inv.exam, identity=inv.identity)
    if required:
        history = history.filter(invitation=inv)
    budget = None if required else AttemptBudget.objects.filter(exam=inv.exam, identity=inv.identity).first()
    from .attempt_rounds import round_status
    now = timezone.now()
    attempts = list(history.only(
        'id', 'number', 'status', 'reopen_count', 'style', 'deadline', 'started_at', 'graded_at', 'score', 'passed',
    ).order_by('number'))
    if required and not attempts:
        raise PermissionDenied(translate('Sign in and complete the required course before taking this exam.'))
    allowance = round_status(inv.exam, budget, now, history=attempts, rules=rules)
    remaining = 0 if required else allowance['attempts_remaining']
    submitted = [a for a in attempts if a.status != 'in_progress' or a.reopen_count or a.style == 'standard']
    last_started_at = submitted[-1].started_at if submitted else None
    active = next((a for a in reversed(attempts) if a.status == 'in_progress' and (a.reopen_count > 0 or a.style == 'standard') and a.deadline > now), None)
    results = [a for a in submitted if a.status != 'in_progress' or a.deadline <= now]
    last = results[-1] if results else None
    eligible = next_attempt_at(rules, last_started_at)
    if allowance['next_round_at']:
        eligible = max(eligible, allowance['next_round_at']) if eligible else allowance['next_round_at']
    if inv.general_id and rules.starts_at:
        eligible = max(eligible, rules.starts_at) if eligible else rules.starts_at
    invitation_remaining = None if inv.general_id else max(0, inv.max_attempts - inv.used)
    return {
        "exam_id": inv.exam_id,
        **({"seb_required": True} if inv.exam.seb_mode != "off" else {}),
        "title": inv.exam.title,
        "style": inv.exam.style,
        "description": inv.exam.description,
        "duration_minutes": inv.exam.duration_minutes,
        "starts_at": rules.starts_at,
        "ends_at": rules.ends_at,
        "retry_interval_minutes": rules.retry_interval_minutes,
        "attempt_reset_minutes": rules.attempt_reset_minutes,
        "effective_attempt_limit": allowance['effective_attempt_limit'],
        "round_attempts_used": allowance['round_attempts_used'],
        "round_number": allowance['round_number'],
        "next_round_at": allowance['next_round_at'],
        "extra_expires_at": allowance['extra_expires_at'],
        "round_awaiting_grading": allowance['round_awaiting_grading'],
        "allow_skip": inv.exam.allow_skip,
        "allow_response_review": inv.exam.allow_response_review,
        "next_attempt_at": None if required else eligible,
        "server_time": now,
        "active_attempt_id": str(active.pk) if active else None,
        "last_result": {'id': str(last.pk), 'status': last.status, 'style': last.style,
                        'score': last.score if last.status == 'graded' else None,
                        'passed': last.passed if last.status == 'graded' else None} if last else None,
        "has_passed": any(a.status == 'graded' and a.passed is True for a in attempts),
        "remaining": remaining if inv.general_id else min(remaining, invitation_remaining),
        "invitation_remaining": 0 if required else invitation_remaining,
        "recipient": inv.identity.label,
        "general": bool(inv.general_id),
        "materials": guest_rows(request, inv) if include_materials else [],
        "training": bool(inv.training_link_id and request is not None and
                         request.session.get('guest_training_visitor') and
                         inv.training_link.visitors.filter(pk=request.session['guest_training_visitor'], identity=inv.identity).exists()),
        "expires_at": rules.ends_at if inv.general_id else inv.expires_at,
    }


@never_cache
@csrf_protect
@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def guest_exam(request):
    if (request.method == "GET" and request.session.get("guest_pending_general")
            and not request.session.get("guest_invitation")):
        return Response(general_info(pending_general(request)))
    if request.method == "GET" and request.session.get("guest_pending_invitation"):
        return Response(verification_info(pending_invite(request)))
    inv = session_invite(request)
    if request.method == "GET":
        return Response(guest_info(inv, request))
    return Response(public_start_attempt(start_attempt(inv.exam_id, inv.identity, inv, request=request)))


@never_cache
@csrf_protect
@api_view(["POST"])
@permission_classes([AllowAny])
def guest_end(request):
    request.session.flush()
    return Response({"ok": True})


def accessible_attempt(request, attempt):
    # Existing owned attempts retain admission. Guest sessions still require a live invitation.
    if not request.user.is_authenticated or attempt.identity.user_id != request.user.id:
        inv = session_invite(request)
        if inv.identity_id != attempt.identity_id or inv.exam_id != attempt.exam_id:
            raise PermissionDenied()
        if inv.pk != attempt.invitation_id:
            from .services import require_guest_eligible
            require_guest_eligible(attempt.exam)
    if attempt.status == "in_progress" and attempt.exam.seb_mode != "off":
        from .seb import require_seb
        require_seb(request, attempt.exam, attempt=attempt)


@never_cache
@csrf_protect
@api_view(["GET", "PATCH", "POST"])
@permission_classes([AllowAny])
def attempt_detail(request, pk):
    with transaction.atomic():
        attempt = get_object_or_404(
            Attempt.objects.select_for_update(of=("self",)).select_related(
                "identity", "exam"
            ),
            pk=pk,
        )
        accessible_attempt(request, attempt)
        blocked = run_gate(request, attempt)
        if blocked is not None:
            return blocked
        if request.method != "GET" and attempt.status == "in_progress":
            conflict = save_attempt_answers(
                attempt, request.data.get("answers", attempt.answers), request.data.get("answer_revision"),
                submitting=request.method == "POST",
            )
            if conflict is not None:
                return conflict
        return Response(public_attempt(attempt))


def save_attempt_answers(attempt, answers, revision, *, submitting):
    """Both APIs hold the row lock and pass access and run checks before writing."""
    if attempt.reopen_count and revision is None:
        return Response(
            {
                "detail": translate(
                    "Reload this reopened attempt before continuing."
                ),
                "code": "answer_conflict",
            },
            status=409,
        )
    if revision is not None:
        if type(revision) is not int or revision < 0:
            raise ValidationError(translate("Invalid answer revision."))
        if revision != attempt.answer_revision:
            return Response(
                {
                    "detail": translate(
                        "This attempt was updated in another window. Reload saved answers before continuing."
                    ),
                    "code": "answer_conflict",
                },
                status=409,
            )
    record_answers(attempt, answers, submitting=submitting)
    if submitting:
        finalize(attempt)
    return None


def scoped_attempts(user):
    qs = Attempt.objects.select_related("exam", "identity", "identity__user").order_by(
        "-started_at"
    )
    if scope(user, 'results') == 'all':
        return qs
    return qs.filter(Q(identity__user=user) | scope_q(user, 'results', 'exam__'))


@never_cache
@api_view(["GET", "POST"])
def review(request, pk):
    with transaction.atomic():
        attempt = get_object_or_404(
            Attempt.objects.select_for_update(of=("self",)).select_related(
                "exam", "identity"
            ),
            pk=pk,
        )
        require_results(request.user, attempt.exam)
        if attempt.status not in ("pending_review", "graded"):
            raise ValidationError(translate("This attempt has not been submitted."))
        if request.method == "POST":
            grading_revision = request.data.get("grading_revision")
            if (attempt.grading_revision or grading_revision is not None) and (
                type(grading_revision) is not int
                or grading_revision != attempt.grading_revision
            ):
                return Response(
                    {
                        "detail": translate(
                            "The grades have changed. Reopen the review before saving."
                        ),
                        "code": "grading_conflict",
                    },
                    status=409,
                )
            revision = request.data.get("answer_revision")
            if (attempt.reopen_count or revision is not None) and (
                type(revision) is not int or revision != attempt.answer_revision
            ):
                return Response(
                    {
                        "detail": translate(
                            "This submission has changed. Reopen the review before grading."
                        )
                    },
                    status=409,
                )
            marks = request.data.get("grades", {})
            apply_manual_grades(attempt, marks)
            audit(request.user, "attempt.reviewed", attempt.id, {"grades": marks})
        return Response(
            {
                **public_attempt(attempt, for_review=True),
                "questions": [safe_question(q) for q in attempt.snapshot],
                "person": attempt.identity.label,
            }
        )


@api_view(["GET"])
def dashboard(request):
    user = request.user
    try:
        days = min(365, max(1, int(request.query_params.get("days", "30"))))
    except ValueError:
        raise ValidationError(translate("Invalid date range."))
    since = timezone.now() - timedelta(days=days)
    # R-none users retain personal Overview scores; scoped_attempts excludes other people.
    attempts = scoped_attempts(user).filter(started_at__gte=since)
    # Admission requests are not learning activity. Retain prior learning evidence
    # after access removal, including completed assignments and dashboard totals.
    enrollments = Enrollment.objects.filter(Q(status="approved") | Q(progress__gt=0))
    people = User.objects.filter(is_active=True)
    courses = Course.objects.all()
    if scope(user, 'courses') != 'all':
        enrollments = enrollments.filter(Q(user=user) | scope_q(user, 'courses', 'course__'))
        from .admission import visible_courses
        courses = courses.filter(scope_q(user, 'courses')) if has_courses(user) else courses.filter(visible_courses(user), published=True)
    if not system_admin(user):
        people = people.filter(Q(pk=user.pk) | Q(pk__in=enrollments.values('user_id'))
                               | Q(pk__in=attempts.values('identity__user_id')))
    department = request.query_params.get("department")
    if department:
        attempts = attempts.filter(identity__user__department=department)
        enrollments = enrollments.filter(user__department=department)
        people = people.filter(department=department)
    from .attendance import complete_ended_sessions
    complete_ended_sessions(enrollments)
    graded = attempts.filter(status="graded")
    count = graded.count()
    completed = enrollments.filter(progress=100).count()
    total = enrollments.count()
    trend = list(
        graded.order_by()
        .annotate(day=TruncDate("submitted_at"))
        .values("day")
        .annotate(count=Count("id"), average=Avg("score"))
        .order_by("day")
    )
    depts = list(
        enrollments.order_by()
        .values("user__department")
        .annotate(total=Count("id"), completed=Count("id", filter=Q(progress=100)))
        .order_by("user__department")
    )
    distribution = [
        graded.filter(score__gte=lo, score__lt=hi).count()
        for lo, hi in [(0, 60), (60, 70), (70, 80), (80, 90), (90, 101)]
    ]
    return Response(
        {
            "people": people.count(),
            "courses": courses.count(),
            "completion": (completed * 200 + total) // (2 * total) if total else 0,
            "enrollments": total,
            "completed": completed,
            "pass_rate": (graded.filter(passed=True).count() * 200 + count) // (2 * count)
            if count
            else 0,
            "average_score": round(
                graded.aggregate(value=Avg("score"))["value"] or 0, 1
            ),
            "graded_count": count,
            "pending": attempts.filter(status="pending_review").count(),
            "trend": trend,
            "departments": depts,
            "distribution": distribution,
            "employee_count": people.filter(employment="employee").count(),
            "contractor_count": people.filter(employment="contractor").count(),
            "days": days,
        }
    )


@api_view(["GET"])
def audit_log(request):
    if not system_admin(request.user):
        raise PermissionDenied()
    from .administration import activity_rows

    return Response(activity_rows())
