"""Read-only result exports, scoped exclusively by result permission.

The spreadsheet report is deliberately distinct from the invariant IBM i format.
Neither export calls reporting helpers that finalize attempts or attendance.
"""
import csv
import io
import unicodedata
from datetime import timezone as datetime_timezone

from django.core.exceptions import ValidationError as InvalidEmail
from django.core.validators import validate_email
from django.db import connection, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from .access import has_results, scope_q
from .i18n import translate
from .models import Attempt, Exam
from .runtime_settings import option


REPORT_COLUMNS = (
    "Exam", "Participant", "Attempts", "Status", "Score", "Passed", "Submitted at", "Department",
    "Exam ID", "Exam version", "Employee ID", "Employee e-mail",
)
PASSED_COLUMNS = ("Exam", "Participant", "Passed", "Department", "Exam ID", "Employee ID", "Employee e-mail")


def collect_passed_summary(user, exam_id=None):
    """One current graded pass per exam/employee, latest passing submission.

    Do not silently discard unmatchable employees or guess across identity types.
    This seven-column summary is not a result-replication or revocation feed.
    """
    if not has_results(user):
        raise PermissionDenied()
    exams = Exam.objects.filter(scope_q(user, "results"))
    if exam_id is not None:
        get_object_or_404(exams.only("pk"), pk=exam_id)
        exams = exams.filter(pk=exam_id)
    return _passed_summary(exams)


def collect_exam_passed_summary(exam):
    """The same invariant summary for a scheduler-owned exam, without user scopes."""
    return _passed_summary(Exam.objects.filter(pk=exam.pk))


def _passed_summary(exams):
    attempts = Attempt.objects.filter(exam_id__in=exams.values("pk"), status="graded", passed=True,
                                      submitted_at__isnull=False).select_related("exam", "identity__user", "invitation").only(
        "id", "exam__id", "exam__title", "submitted_at",
        "identity__id", "identity__label", "identity__user__id", "identity__user__employee_id",
        "identity__user__department", "identity__user__email", "invitation__id", "invitation__identity_id",
        "invitation__exam_id", "invitation__verification_email",
    ).order_by("exam_id", "-submitted_at", "pk")
    selected, email_keys, id_emails = {}, set(), set()
    invalid = False
    for attempt in attempts.iterator(chunk_size=500):
        employee_id, email, kind, value, status = employee_identity(attempt)
        if status != "ready":
            invalid = True
            continue
        key = (attempt.exam_id, kind, value.casefold() if kind == "email" else value)
        if email:
            (email_keys if kind == "email" else id_emails).add((attempt.exam_id, email.casefold()))
        row = dict(zip(PASSED_COLUMNS, (
            attempt.exam.title, attempt.identity.label, "True",
            attempt.identity.user.department if attempt.identity.user else "External participant",
            attempt.exam.record_id, employee_id, email,
        )))
        if key not in selected:
            selected[key] = (attempt.submitted_at, row)
        elif selected[key][0] == attempt.submitted_at and selected[key][1] != row:
            invalid = True
    if invalid or email_keys & id_emails:
        raise serializers.ValidationError({"detail": translate(
            "Cannot export passed results: resolve missing or conflicting employee IDs and e-mail addresses in the CSV report first."
        )})
    return [selected[key][1] for key in sorted(selected)]


class ExportFilters(serializers.Serializer):
    exam = serializers.IntegerField(min_value=1, required=False)
    format = serializers.ChoiceField(choices=("csv", "ibmi"), default="csv")

    def validate_format(self, value):
        if value == 'ibmi' and not option('as400_results'):
            self.fields['format'].fail('invalid_choice', input=value)
        return value


def utc(value):
    return value.astimezone(datetime_timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z") if value else ""


def text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def spreadsheet_cell(value):
    value = str(value) if value is not None else ""
    probe = value
    while probe and (probe[0].isspace() or unicodedata.category(probe[0]) in ("Cc", "Cf")):
        probe = probe[1:]
    if (value and unicodedata.category(value[0]) in ("Cc", "Cf")) or probe.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def machine_cell(value):
    # CPYFRMIMPF receives exactly one physical record per CSV row. Identifiers
    # are validated separately; display text controls become spaces explicitly.
    return "".join(" " if unicodedata.category(char) == "Cc" else char for char in text(value))


def csv_bytes(columns, rows, *, spreadsheet=False):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
    writer.writerow([translate(column) for column in columns] if spreadsheet else columns)
    transform = spreadsheet_cell if spreadsheet else machine_cell
    for row in rows:
        writer.writerow([transform(row.get(key)) for key in columns])
    return ("\ufeff" if spreadsheet else "").encode("utf-8") + output.getvalue().encode("utf-8")


def person_email(attempt):
    """Actual account or bound invitation address; never parse identity keys."""
    user = attempt.identity.user
    value = user.email if user else ""
    if user is None and attempt.invitation_id:
        invitation = attempt.invitation
        if invitation.identity_id == attempt.identity_id and invitation.exam_id == attempt.exam_id:
            value = invitation.verification_email
    if (not value or len(value) > 254 or value != value.strip()
            or any(unicodedata.category(char).startswith("C") for char in value)):
        return ""
    try:
        validate_email(value)
    except InvalidEmail:
        return ""
    return value


def employee_identity(attempt):
    user = attempt.identity.user
    email = person_email(attempt)
    value = user.employee_id if user else None
    if value is None or not value.strip():
        if email:
            return "", email, "email", email, "ready"
        return "", "", "", "", "external_identity" if user is None else "missing_employee_id_and_email"
    # Do not silently trim or rewrite an authoritative identifier. A mapping
    # reviewer must resolve unsuitable values instead of inventing a match.
    if (len(value) > 64 or value != value.strip()
            or any(unicodedata.category(char).startswith("C") for char in value)):
        return "", email, "", "", "invalid_employee_id"
    return value, email, "employee_id", value, "ready"


def collect_export(user, exam_id=None):
    """Existing twelve-column report; result scopes and submission rules unchanged."""
    if not has_results(user):
        raise PermissionDenied()
    exams = Exam.objects.filter(scope_q(user, "results"))
    if exam_id is not None:
        get_object_or_404(exams.only("pk"), pk=exam_id)
        exams = exams.filter(pk=exam_id)
    attempts = Attempt.objects.filter(exam_id__in=exams.values("pk"),
        status__in=("pending_review", "graded"), submitted_at__isnull=False
    ).select_related("exam", "exam_version", "identity__user", "invitation").only(
        "id", "exam__id", "exam__title", "exam_version__number", "number", "status", "score", "passed",
        "started_at", "submitted_at", "identity__id", "identity__label", "identity__user__id",
        "identity__user__employee_id", "identity__user__department", "identity__user__email",
        "invitation__id", "invitation__identity_id", "invitation__exam_id", "invitation__verification_email",
    ).order_by("exam_id", "started_at", "pk")
    return [{
        "Exam": a.exam.title, "Participant": a.identity.label, "Attempts": a.number,
        "Status": a.status, "Score": a.score if a.status == "graded" else None,
        "Passed": a.passed if a.status == "graded" else None, "Submitted at": a.submitted_at,
        "Department": a.identity.user.department if a.identity.user else translate("External participant"),
        "Exam ID": a.exam.record_id, "Exam version": a.exam_version.number if a.exam_version else translate("Unknown"),
        "Employee ID": a.identity.user.employee_id if a.identity.user else "", "Employee e-mail": person_email(a),
    } for a in attempts.iterator(chunk_size=500)]


class ExportNegotiation(DefaultContentNegotiation):
    def filter_renderers(self, renderers, format):
        # ?format is this download contract. DRF still renders validation errors
        # as JSON; otherwise it rejects csv/ibmi before reaching the serializer.
        return renderers


class ExamExports(APIView):
    permission_classes = [IsAuthenticated]
    content_negotiation_class = ExportNegotiation

    def get(self, request):
        filters = ExportFilters(data=request.query_params)
        filters.is_valid(raise_exception=True)
        values = filters.validated_data
        # PostgreSQL uses one consistent, explicitly read-only snapshot across
        # catalogs, versions and results. Nested test transactions stay intact.
        nested = connection.in_atomic_block
        with transaction.atomic():
            exported_at = utc(timezone.now())
            if connection.vendor == "postgresql" and not nested:
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    cursor.execute("SELECT statement_timestamp()")
                    exported_at = utc(cursor.fetchone()[0])
            if values["format"] == "ibmi":
                report = collect_passed_summary(request.user, values.get("exam"))
            else:
                report = collect_export(request.user, values.get("exam"))
        ibmi = values["format"] == "ibmi"
        body = csv_bytes(PASSED_COLUMNS, report) if ibmi else csv_bytes(REPORT_COLUMNS, report, spreadsheet=True)
        filename = f"exam-{values['exam']}" if values.get("exam") else "all-exams"
        if ibmi:
            filename += "-passed-as400"
        response = HttpResponse(body, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
        response["X-Export-Row-Count"] = str(len(report))
        response["X-Exported-At"] = exported_at
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response


export_exams = ExamExports.as_view()
