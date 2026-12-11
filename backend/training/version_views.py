"""Definition history metadata; authored content is never returned by this endpoint."""
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from .access import has_courses, has_exams, scope_q
from .models import Course, Exam
from .versioning import history_metadata


@api_view(["GET"])
def version_history(request, pk, kind):
    model, resource, allowed = (
        (Exam, "exams", has_exams(request.user)) if kind == "exam"
        else (Course, "courses", has_courses(request.user))
    )
    if not allowed:
        raise PermissionDenied()
    entity = get_object_or_404(model.objects.filter(scope_q(request.user, resource)), pk=pk)
    versions = history_metadata(entity)
    return Response({
        "record_id": entity.record_id,
        "current_version": versions[0]["number"] if versions else None,
        "versions": versions,
    }, headers={"Cache-Control": "no-store"})
