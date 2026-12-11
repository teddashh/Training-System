"""Only verified guest capabilities can reach these private material routes."""
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny

from .course_sessions import released
from .materials import file_response, material_rows
from .models import CourseMaterial
from .training_links import check_training, session_visitor


def material_scope(request, invitation=None):
    from .views import session_invite
    if invitation is None and request is not None and not request.session.get('guest_invitation') and request.session.get('guest_training_visitor'):
        visitor = session_visitor(request)
        return [(visitor.link.course, visitor.identity, visitor.link.materials)]
    inv = invitation or (session_invite(request) if request is not None else None)
    if inv is None:
        return []
    if inv.training_link_id:
        check_training(inv.training_link)
        return [(inv.training_link.course, inv.identity, inv.training_link.materials)]
    if inv.general_id and inv.general.materials != 'none':
        from .invitation_rules import general_rules
        closing = general_rules(inv.general).ends_at
        if inv.revoked or inv.general.revoked or (closing and closing <= timezone.now()):
            return []
        return [(link.course, inv.identity, inv.general.materials)
                for link in inv.exam.assessment_links.select_related('course') if released(link.course)]
    if not inv.general_id:
        # A personal exam invitation also admits its recipient to the published
        # training's materials, always following each material's release rule.
        return [(link.course, inv.identity, 'set')
                for link in inv.exam.assessment_links.select_related('course') if released(link.course)]
    return []


def guest_rows(request, invitation):
    return [row for course, identity, override in material_scope(request, invitation)
            if course.delivery_mode == 'scheduled'
            for row in material_rows(course, identity=identity, override=override, guest=True)]


def guest_file(request, material_id, viewer=False, check_only=False, stream=False):
    scope = material_scope(request)
    row = get_object_or_404(CourseMaterial.objects.select_related('course'), pk=material_id,
                           course_id__in=[course.pk for course, _, _ in scope if course.delivery_mode == 'scheduled'])
    _, identity, override = next(item for item in scope if item[0].pk == row.course_id)
    return file_response(request, row, identity=identity, override=override,
                         viewer=viewer, check_only=check_only, stream=stream)


@never_cache
@csrf_protect
@api_view(['GET'])
@permission_classes([AllowAny])
def download(request, material_id):
    return guest_file(request, material_id)


@never_cache
@csrf_protect
@api_view(['GET'])
@permission_classes([AllowAny])
def view(request, material_id):
    return guest_file(request, material_id, viewer=True)


@never_cache
@csrf_protect
@api_view(['GET'])
@permission_classes([AllowAny])
def view_status(request, material_id):
    return guest_file(request, material_id, viewer=True, check_only=True)


@never_cache
@csrf_protect
@api_view(['GET'])
@permission_classes([AllowAny])
def stream(request, material_id):
    return guest_file(request, material_id, stream=True)
