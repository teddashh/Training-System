import functools
from typing import ClassVar

from django.conf import settings
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.db import transaction
from django.http import HttpResponseRedirect

from .access import system_admin
from .admin_forms import AttemptAdminForm, DirectoryUserChangeForm
from .brand import BRAND
from .i18n import translate
from .models import (
    Attempt,
    AttemptBudget,
    AuditEvent,
    Course,
    Exam,
    Invitation,
    Question,
    User,
)


def has_system_admin_permission(request):
    return request.user.is_active and request.user.is_staff and system_admin(request.user)


admin.site.has_permission = has_system_admin_permission


_password_login = admin.site.login


@functools.wraps(_password_login)
def login_unless_passwords_are_off(request, extra_context=None):
    # With password sign-in off, people sign in through the application instead.
    if not settings.PASSWORD_SIGN_IN:
        return HttpResponseRedirect(settings.APP_BASE_PATH + "/")
    return _password_login(request, extra_context)


admin.site.login = login_unless_passwords_are_off
admin.site.site_header = translate("{organization} data maintenance", organization=BRAND["organization"], locale="en")
admin.site.site_title = translate("{organization} administration", organization=BRAND["organization"], locale="en")
admin.site.index_title = "Advanced data tools"
admin.site.site_url = settings.APP_BASE_PATH + "/manage"


@admin.register(User)
class EnterpriseUserAdmin(UserAdmin):
    form = DirectoryUserChangeForm

    def get_form(self, request, obj=None, **kwargs):
        base = super().get_form(request, obj, **kwargs)
        class ActorForm(base):
            actor = request.user
        return ActorForm

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if not change:
            return super().save_model(request, obj, form, change)
        current = User.objects.select_for_update().get(pk=obj.pk)
        changed = form.admin_changed_fields
        fields = []
        for field in obj._meta.concrete_fields:
            if field.name in changed and field.editable and not field.primary_key:
                setattr(current, field.attname, getattr(obj, field.attname))
                fields.append(field.name)
        if 'is_active' in fields:
            current.directory_disabled_at = None
            fields.append('directory_disabled_at')
        if fields:
            current.save(update_fields=fields)
        # Keep the form and related-save hooks attached to the current values.
        for field in obj._meta.concrete_fields:
            setattr(obj, field.attname, getattr(current, field.attname))

    fieldsets = UserAdmin.fieldsets + (
        (
            "Enterprise",
            {
                "fields": (
                    "display_name",
                    "employee_id",
                    "department",
                    "employment",
                    "role",
                    "entra_subject",
                    "edit_snapshot",
                )
            },
        ),
    )


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    form = AttemptAdminForm


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        if change:
            Course.objects.select_for_update().get(pk=obj.pk)
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        from .services import audit
        audit(request.user, 'course.updated' if change else 'course.created', form.instance.pk)


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        if change:
            Exam.objects.select_for_update(no_key=True).get(pk=obj.pk)
        elif obj.course_id:
            Course.objects.select_for_update().get(pk=obj.course_id)
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        from .services import audit
        from .versioning import capture_course_version
        audit(request.user, 'exam.updated' if change else 'exam.created', form.instance.pk)
        if not change and form.instance.course_id:
            capture_course_version(form.instance.course_id, request.user)

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        from .models import CourseAssessment
        from .versioning import capture_course_version, check_exam_link_courses
        exam_ids = list(queryset.values_list('pk', flat=True))
        course_ids = set(CourseAssessment.objects.filter(exam_id__in=exam_ids).values_list('course_id', flat=True))
        list(Course.objects.select_for_update().filter(pk__in=course_ids).order_by('pk'))
        for exam in Exam.objects.select_for_update(no_key=True).filter(pk__in=exam_ids).order_by('pk'):
            check_exam_link_courses(exam, course_ids)
        super().delete_queryset(request, queryset)
        for course_id in sorted(course_ids):
            capture_course_version(course_id, request.user)

    def delete_model(self, request, obj):
        self.delete_queryset(request, Exam.objects.filter(pk=obj.pk))


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    def save_model(self, request, obj, form, change):
        ids = {obj.exam_id}
        if change:
            ids.add(Question.objects.get(pk=obj.pk).exam_id)
        list(Exam.objects.select_for_update(no_key=True).filter(pk__in=ids).order_by('pk'))
        if change and Question.objects.get(pk=obj.pk).exam_id not in ids:
            from .versioning import DefinitionConflict
            raise DefinitionConflict()
        obj._version_exam_ids = ids
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        from .services import audit
        for exam_id in sorted(form.instance._version_exam_ids):
            audit(request.user, 'exam.updated', exam_id, {'source': 'question_admin'})

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        ids = set(queryset.values_list('exam_id', flat=True))
        list(Exam.objects.select_for_update(no_key=True).filter(pk__in=ids).order_by('pk'))
        if not set(queryset.values_list('exam_id', flat=True)).issubset(ids):
            from .versioning import DefinitionConflict
            raise DefinitionConflict()
        super().delete_queryset(request, queryset)
        from .services import audit
        for exam_id in sorted(ids):
            audit(request.user, 'exam.updated', exam_id, {'source': 'question_admin'})

    def delete_model(self, request, obj):
        self.delete_queryset(request, Question.objects.filter(pk=obj.pk))


for model in [AttemptBudget, Invitation]:
    admin.site.register(model)


@admin.register(AuditEvent)
class AuditAdmin(admin.ModelAdmin):
    readonly_fields: ClassVar[list[str]] = ["actor", "action", "target", "detail", "created_at"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
