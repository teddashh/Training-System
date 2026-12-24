"""Mailbox-proven training links, with invitations scoped to each link and quiz."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .access import manages_course
from .course_sessions import released
from .general_invitations import identity_for_email
from .i18n import translate
from .material_timing import effective, phase, state
from .materials import material_data
from .models import (
    LINK_MATERIALS,
    Course,
    Exam,
    Invitation,
    TrainingLink,
    TrainingLinkVisitor,
)
from .runtime_settings import mail_enabled
from .services import audit, check_invite, hash_token, require_guest_eligible

GUEST_KEYS = ('guest_invitation', 'guest_pending_invitation', 'guest_pending_general',
              'guest_verified_invitation', 'guest_challenge', 'guest_pending_training', 'guest_training_visitor')


def clear_guest(request):
    request.session.cycle_key()
    for key in GUEST_KEYS:
        request.session.pop(key, None)


def training_token(link):
    return salted_hmac('training.link.v1', str(link.pk), algorithm='sha256').hexdigest()


def check_training(link):
    if link.revoked or link.expires_at <= timezone.now() or not released(link.course):
        raise PermissionDenied(translate('This invitation link is invalid.'))


def check_training_verification(link):
    check_training(link)
    if not mail_enabled():
        raise PermissionDenied(translate('This invitation link is invalid.'))


def training_pending_info(link):
    check_training_verification(link)
    return {'email_required': True, 'kind': 'training', 'title': link.course.title}


def pending_training(request):
    link = TrainingLink.objects.select_related('course').filter(pk=request.session.get('guest_pending_training')).first()
    if not link:
        raise PermissionDenied(translate('This invitation link is invalid.'))
    check_training_verification(link)
    return link


def locked_training(link_id, *, require_mail=False):
    link = TrainingLink.objects.select_for_update(of=('self',)).select_related('course').filter(pk=link_id).first()
    if not link:
        raise PermissionDenied(translate('This invitation link is invalid.'))
    if require_mail:
        check_training_verification(link)
    else:
        check_training(link)
    return link


def session_visitor(request):
    visitor = get_object_or_404(TrainingLinkVisitor.objects.select_related('link__course', 'identity'),
                                pk=request.session.get('guest_training_visitor'))
    check_training(visitor.link)
    if visitor.identity.user_id and not visitor.identity.user.is_active:
        raise PermissionDenied(translate('This participant account is disabled.'))
    return visitor


def visitor_for_training(link, email):
    identity = identity_for_email(email)
    if identity.user_id and not identity.user.is_active:
        raise PermissionDenied(translate('This participant account is disabled.'))
    visitor, created = TrainingLinkVisitor.objects.get_or_create(link=link, identity=identity, defaults={'email': email})
    if created:
        audit(None, 'training_link.visited', link.pk, {'visitor': visitor.pk})
    return visitor


def invitation_for_training(visitor, exam_id):
    check_training(visitor.link)
    # Callers restrict exams to published quizzes still linked to this course.
    inv = Invitation.objects.select_related('exam', 'identity').filter(
        training_link_id=visitor.link_id, identity=visitor.identity, exam_id=exam_id,
    ).first()
    if inv:
        return inv
    with transaction.atomic():
        # Keep the quiz-start lock order when creating an invitation: exam -> link.
        exam = get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=exam_id)
        link = locked_training(visitor.link_id)
        if not exam.published or not link.course.assessment_links.filter(exam=exam).exists():
            raise PermissionDenied()
        require_guest_eligible(exam)
        inv, created = Invitation.objects.get_or_create(
            training_link=link, identity=visitor.identity, exam=exam,
            defaults={'max_attempts': link.max_attempts, 'expires_at': link.expires_at,
                      'created_by_id': link.created_by_id, 'require_email_verification': True,
                      'verification_email': visitor.email, 'token_hash': hash_token(secrets.token_urlsafe(32))},
        )
        if created:
            audit(None, 'invitation.created', inv.pk, {'exam': exam.pk, 'training_link': str(link.pk)})
        return inv


def training_payload(request, visitor):
    from .views import guest_info
    link, course = visitor.link, visitor.link.course
    check_training(link)
    rows = list(course.materials.all()) if course.delivery_mode == 'scheduled' else []
    timing = effective(course.content_timing, link.materials)
    current = phase(course, visitor.identity, timings=[timing, *[effective(row.timing, link.materials) for row in rows]])
    lesson_state = state(timing, current)
    interactive = course.packages.exists()
    if not course.blocks and not interactive:
        lesson_state = 'none'
    materials = [material_data(row, manager=False, current_phase=current, override=link.materials, guest=True) for row in rows]
    quizzes = []
    available = course.assessment_links.filter(exam__published=True).exclude(exam__assessment_links__release='required')
    for exam_id in available.values_list('exam_id', flat=True):
        inv = invitation_for_training(visitor, exam_id)
        if inv.revoked or inv.expires_at <= timezone.now():
            continue
        quizzes.append(guest_info(inv, request, include_materials=False))
    return {'kind': 'training', 'title': course.title, 'description': course.description,
            'recipient': visitor.email, 'expires_at': link.expires_at, 'server_time': timezone.now(),
            'lessons': {'state': lesson_state, 'blocks': course.blocks if lesson_state == 'open' else [],
                        'interactive': interactive},
            'materials': [row for row in materials if row['state'] != 'closed'], 'quizzes': quizzes}


class TrainingLinkInput(serializers.Serializer):
    materials = serializers.ChoiceField(choices=LINK_MATERIALS, default='set')
    max_attempts = serializers.IntegerField(min_value=1, max_value=100, default=1)
    days = serializers.IntegerField(min_value=1, max_value=365, default=90)


def link_data(link):
    status = 'revoked' if link.revoked else 'expired' if link.expires_at <= timezone.now() else 'active'
    return {'id': str(link.pk), 'materials': link.materials, 'max_attempts': link.max_attempts,
            'expires_at': link.expires_at, 'revoked': link.revoked, 'created_at': link.created_at,
            'state': status, 'participants': link.participants,
            'url': settings.APP_ORIGIN + settings.APP_BASE_PATH + '/join#' + training_token(link) if status == 'active' else None}


@api_view(['GET', 'POST'])
@transaction.atomic
def links(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    if not manages_course(request.user, course):
        raise PermissionDenied()
    if request.method == 'GET':
        rows = course.training_links.annotate(participants=Count('visitors')).order_by('-created_at', '-id')[:50]
        return Response([link_data(row) for row in rows], headers={'Cache-Control': 'no-store'})
    form = TrainingLinkInput(data=request.data)
    form.is_valid(raise_exception=True)
    if not mail_enabled():
        raise ValidationError(translate('Email is off.'))
    data = form.validated_data
    link = TrainingLink(course=course, materials=data['materials'], max_attempts=data['max_attempts'],
                        expires_at=timezone.now() + timedelta(days=data['days']), created_by=request.user)
    link.token_hash = hash_token(training_token(link))
    link.save()
    link.participants = 0
    audit(request.user, 'training_link.created', link.pk, {'course': course.pk})
    return Response(link_data(link), status=201, headers={'Cache-Control': 'no-store'})


@api_view(['POST'])
@transaction.atomic
def revoke(request, course_id, link_id):
    link = get_object_or_404(TrainingLink.objects.select_for_update(), pk=link_id, course_id=course_id)
    if not manages_course(request.user, link.course):
        raise PermissionDenied()
    already = link.revoked
    link.revoked = True
    link.save(update_fields=['revoked'])
    count = link.invitations.filter(revoked=False).update(revoked=True)
    if not already or count:
        audit(request.user, 'training_link.revoked', link.pk, {'course': course_id, 'invitations': count})
    return Response({'ok': True})


@never_cache
@csrf_protect
@api_view(['POST'])
@permission_classes([AllowAny])
def exchange(request):
    clear_guest(request)
    link = TrainingLink.objects.select_related('course').filter(token_hash=hash_token(str(request.data.get('token', '')))).first()
    if not link:
        raise PermissionDenied(translate('This invitation link is invalid.'))
    check_training_verification(link)
    request.session['guest_pending_training'] = str(link.pk)
    return Response(training_pending_info(link))


@never_cache
@csrf_protect
@api_view(['GET'])
@permission_classes([AllowAny])
def training(request):
    if request.session.get('guest_pending_training'):
        return Response(training_pending_info(pending_training(request)))
    return Response(training_payload(request, session_visitor(request)))


@never_cache
@csrf_protect
@api_view(['POST'])
@permission_classes([AllowAny])
def quiz(request):
    from .views import guest_info
    visitor = session_visitor(request)
    class Input(serializers.Serializer):
        exam = serializers.IntegerField(min_value=1)
    form = Input(data=request.data)
    form.is_valid(raise_exception=True)
    exam_id = form.validated_data['exam']
    if not visitor.link.course.assessment_links.filter(exam_id=exam_id, exam__published=True).exists():
        raise PermissionDenied()
    inv = invitation_for_training(visitor, exam_id)
    check_invite(inv)
    data = guest_info(inv, request)
    request.session['guest_invitation'] = str(inv.pk)
    request.session['guest_verified_invitation'] = str(inv.pk)
    return Response(data)
