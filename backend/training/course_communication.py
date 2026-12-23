"""Announcements and discussion are private to currently authorized participants."""
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import manages_course
from .course_grades import native_modules
from .course_sessions import released
from .enrollments import can_learn
from .i18n import translate
from .material_timing import lessons_state
from .models import AnnouncementReceipt, Course, CourseAnnouncement, DiscussionPost
from .notifications import course_mail_enabled, queue_announcement
from .services import audit

PAGE_SIZE = 30
MAX_ID = 2**63 - 1
AUTHOR_FIELDS = ('author__display_name', 'author__first_name', 'author__last_name')
# Never join full course documents or user accounts into a page of messages.
NOTICE_FIELDS = (
    'id', 'subject', 'body', 'created_at', 'hidden', 'course__title', 'session__title', *AUTHOR_FIELDS,
)


class PostInput(serializers.Serializer):
    anonymous = serializers.BooleanField(default=False)
    body = serializers.CharField(max_length=5000)


class TopicInput(PostInput):
    module = serializers.CharField(max_length=24, default='', allow_blank=True)
    subject = serializers.CharField(max_length=160)


class ReplyInput(PostInput):
    parent = serializers.IntegerField(min_value=1, max_value=MAX_ID)


class Selected(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=MAX_ID)


class Moderation(Selected):
    hidden = serializers.BooleanField()


def _input(data, forms):
    if not isinstance(data, dict) or not isinstance(data.get('action'), str) or data['action'] not in forms:
        raise ValidationError(translate('Invalid request.'))
    form = forms[data['action']](data=data)
    if set(data) - set(form.fields) - {'action'}:
        raise ValidationError(translate('Invalid request.'))
    form.is_valid(raise_exception=True)
    return data['action'], form.validated_data


def _id(value):
    return serializers.IntegerField(min_value=1, max_value=MAX_ID).run_validation(value)


def _member(request):
    user = request.user
    if not user.is_active or request.session.get('guest_invitation'):
        raise PermissionDenied()
    return user


def _audience(course):
    rows = course.enrollments.filter(status='approved', user__is_active=True)
    if course.delivery_mode == 'scheduled':
        return rows.filter(session__course=course, session__cancelled=False)
    return rows.filter(session__isnull=True)


def _course(request, pk):
    user = _member(request)
    courses = Course.objects.select_for_update() if request.method == 'POST' else Course.objects
    course = get_object_or_404(courses, pk=_id(pk))
    if manages_course(user, course):
        return course, True, None
    row = _audience(course).filter(user=user).select_related('session').first()
    if not released(course) or not row:
        raise PermissionDenied()
    return course, False, row


def _author(user):
    return user.display_name or user.get_full_name() or translate('Participant')


def _page(rows, before, key='pk'):
    if before is not None:
        rows = rows.filter(**{key + '__lt': _id(before)})
    page = list(rows.order_by('-' + key)[:PAGE_SIZE + 1])
    return page[:PAGE_SIZE], getattr(page[PAGE_SIZE - 1], key) if len(page) > PAGE_SIZE else None


def _post(post):
    return {
        'id': post.pk, 'subject': post.subject, 'body': post.body,
        'author': None if post.anonymous else _author(post.author),
        'anonymous': post.anonymous, 'hidden': post.hidden, 'created_at': post.created_at,
        'replies': getattr(post, 'reply_count', 0),
    }


@transaction.atomic
def discussion(request, pk):
    course, manage, enrollment = _course(request, pk)
    modules = []
    if (course.blocks and not course.packages.exists() and (manage or can_learn(request.user, course, enrollment))
            and lessons_state(course, request.user) == 'open'):
        modules = native_modules(course.blocks)
    allowed = {'', *(module['id'] for module in modules)}
    posts = DiscussionPost.objects.filter(course=course, module__in=allowed).select_related('author').only(
        'id', 'module', 'subject', 'body', 'created_at', 'anonymous', 'hidden', *AUTHOR_FIELDS,
    )
    if not manage:
        posts = posts.filter(hidden=False)
    topics = posts.filter(parent__isnull=True)
    if request.method == 'POST':
        action, data = _input(request.data, {'post': TopicInput, 'reply': ReplyInput, 'moderate': Moderation})
        if action == 'moderate':
            if not manage:
                raise PermissionDenied()
            post = get_object_or_404(posts, pk=data['id'])
            if post.hidden != data['hidden']:
                post.hidden = data['hidden']
                post.save(update_fields=['hidden'])
                audit(request.user, 'discussion.moderated', post.pk, {'course': course.pk, 'hidden': post.hidden})
            return Response(_post(post))
        if not released(course):
            raise PermissionDenied()
        if action == 'reply':
            parent = get_object_or_404(topics, pk=data.pop('parent'), hidden=False)
            data.update(module=parent.module, parent=parent)
        elif data['module'] not in allowed:
            raise ValidationError(translate('This section changed. Open the course again.'))
        post = DiscussionPost.objects.create(course=course, author=request.user, **data)
        audit(request.user, 'discussion.posted', post.pk, {'course': course.pk, 'anonymous': post.anonymous})
        return Response(_post(post), status=201)

    module = request.query_params.get('module', '')
    if module not in allowed:
        raise ValidationError(translate('This section changed. Open the course again.'))
    thread = None
    if 'thread' in request.query_params:
        thread = get_object_or_404(topics, pk=_id(request.query_params['thread']))
        if 'module' in request.query_params and module != thread.module:
            raise ValidationError(translate('This section changed. Open the course again.'))
        rows = posts.filter(parent=thread, module=thread.module)
    else:
        rows = topics.filter(module=module).annotate(
            reply_count=Count('replies', filter=None if manage else Q(replies__hidden=False)),
        )
    page, cursor = _page(rows, request.query_params.get('before'))
    return Response({
        'manage': manage, 'modules': modules, 'thread': _post(thread) if thread else None,
        'items': [_post(post) for post in page], 'next': cursor,
    })


class Publish(serializers.Serializer):
    email = serializers.BooleanField(default=False)
    request_id = serializers.UUIDField()
    subject = serializers.CharField(max_length=160)
    body = serializers.CharField(max_length=5000)
    session = serializers.IntegerField(min_value=1, max_value=MAX_ID, allow_null=True, default=None)

    def validate_subject(self, value):
        if not value.isprintable():
            raise ValidationError(translate('Invalid request.'))
        return value


class MarkRead(Selected):
    read = serializers.BooleanField()


def receipts(user):
    """Both the original audience and current admission must match at every read."""
    return AnnouncementReceipt.objects.filter(
        enrollment__user=user, enrollment__user__is_active=True, enrollment__status='approved',
        enrollment__course_id=F('announcement__course_id'),
        announcement__hidden=False, announcement__course__published=True,
    ).filter(
        Q(announcement__course__release_at__isnull=True) | Q(announcement__course__release_at__lte=timezone.now()),
    ).filter(
        Q(announcement__course__delivery_mode='self_paced', enrollment__session__isnull=True)
        | Q(announcement__course__delivery_mode='scheduled', enrollment__session__cancelled=False,
            enrollment__session__course_id=F('announcement__course_id')),
    ).filter(
        Q(announcement__session__isnull=True) | Q(announcement__session_id=F('enrollment__session_id')),
    )


def _notice(notice, read):
    return {
        'id': notice.pk, 'subject': notice.subject, 'body': notice.body,
        'course': notice.course_id, 'course_title': notice.course.title,
        'author': _author(notice.author), 'created_at': notice.created_at,
        'hidden': notice.hidden, 'session': notice.session.title if notice.session_id else '', 'read': read,
    }


def _receipt_page(rows, before):
    rows = rows.select_related('announcement__author', 'announcement__course', 'announcement__session').only(
        'read_at', *('announcement__' + key for key in NOTICE_FIELDS),
    )
    page, cursor = _page(rows, before, 'announcement_id')
    return {'items': [_notice(row.announcement, row.read_at is not None) for row in page], 'next': cursor}


@transaction.atomic
def inbox(request):
    user = _member(request)
    rows = receipts(user)
    if request.method == 'POST':
        form = MarkRead(data=request.data)
        form.is_valid(raise_exception=True)
        pk, read = form.validated_data['id'], form.validated_data['read']
        if not rows.filter(announcement_id=pk).update(read_at=timezone.now() if read else None):
            from django.http import Http404
            raise Http404
        return Response({'id': pk, 'read': read})
    if request.query_params.get('summary') == '1':
        return Response(rows.aggregate(
            unread=Count('pk', filter=Q(read_at__isnull=True)), latest=Max('announcement_id'), total=Count('pk'),
        ))
    unread = rows.filter(read_at__isnull=True)
    selection = unread if request.query_params.get('unread') == '1' else rows
    return Response({**_receipt_page(selection, request.query_params.get('before')), 'unread': unread.count()})


def _publish(user, course, data):
    if not released(course):
        raise PermissionDenied()
    session_id = data.pop('session')
    session = get_object_or_404(course.sessions, pk=session_id, cancelled=False) if session_id else None
    # The same course lock serializes retries with admission and publication changes.
    previous = CourseAnnouncement.objects.filter(course=course, author=user, request_id=data['request_id']).first()
    if previous:
        if (previous.session_id != session_id or previous.hidden
                or any(getattr(previous, key) != value for key, value in data.items())):
            return Response({'detail': translate('This announcement request changed. Review it and try again.')}, status=409)
        return Response({'count': previous.receipts.count(), 'queued': previous.queued})
    audience = _audience(course).only('pk', 'user_id')
    if data['email']:
        if not course_mail_enabled(user, course):
            raise PermissionDenied()
        audience = audience.select_related('user').only('pk', 'user_id', 'user__email')
    if session:
        audience = audience.filter(session=session)
    attendees = list(audience.order_by('pk'))
    if not attendees:
        raise ValidationError(translate('There are no approved participants in this audience.'))
    notice = CourseAnnouncement.objects.create(course=course, author=user, session=session, **data)
    AnnouncementReceipt.objects.bulk_create(
        AnnouncementReceipt(announcement=notice, enrollment=row) for row in attendees
    )
    if notice.email:
        notice.queued = queue_announcement(notice, attendees)
        notice.save(update_fields=['queued'])
    audit(user, 'announcement.published', notice.pk, {
        'course': course.pk, 'session': session_id, 'count': len(attendees), 'queued': notice.queued,
    })
    return Response({'count': len(attendees), 'queued': notice.queued}, status=201)


@transaction.atomic
def announcements(request, pk):
    course, manage, _ = _course(request, pk)
    if request.method == 'POST':
        if not manage:
            raise PermissionDenied()
        action, data = _input(request.data, {'publish': Publish, 'withdraw': Selected})
        if action == 'publish':
            return _publish(request.user, course, data)
        notice = get_object_or_404(CourseAnnouncement, course=course, pk=data['id'])
        if not notice.hidden:
            notice.hidden = True
            notice.save(update_fields=['hidden'])
            audit(request.user, 'announcement.withdrawn', notice.pk, {'course': course.pk})
        return Response({'id': notice.pk, 'hidden': True})

    before = request.query_params.get('before')
    result = {'manage': manage, 'can_email': False, 'sessions': []}
    if manage:
        result['can_email'] = course_mail_enabled(request.user, course)
        rows = CourseAnnouncement.objects.filter(course=course).select_related('course', 'session', 'author').only(
            *NOTICE_FIELDS,
        )
        page, cursor = _page(rows, before)
        result.update(items=[_notice(row, True) for row in page], next=cursor)
        if course.delivery_mode == 'scheduled':
            result['sessions'] = list(course.sessions.filter(cancelled=False).order_by('starts_at', 'id').values('id', 'title'))
    else:
        result.update(_receipt_page(receipts(request.user).filter(announcement__course=course), before))
    return Response(result)
