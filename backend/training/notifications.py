"""Transactional notification snapshots and bounded, non-duplicating delivery."""
import logging
from datetime import timedelta
from time import monotonic, sleep
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import connection, transaction
from django.utils import timezone

from .email_layout import description_excerpt, render_email
from .mail import (
    RECIPIENT_DOMAIN_REASON,
    GraphMailError,
    RecipientDomainError,
    check_recipient_domains,
    mail_subject,
)
from .models import EmailQueueState, OutboundEmail
from .runtime_settings import from_email, mail_enabled, organization

logger = logging.getLogger("training.notifications")
UNKNOWN = "delivery result unknown"
VERIFICATION_KINDS = {"sign_in_code", "guest_verification", "profile_email_code"}
SAFE_GRAPH_ERRORS = {
    "Graph mail authentication failed.",
    "Message sender differs from the configured Graph mailbox.",
    "Graph mail transport failed.",
    "Graph mail was not accepted.",
}


def sanitized_error(error):
    """Allowlist, never truncate arbitrary provider/exception text into the log."""
    if isinstance(error, RecipientDomainError):
        return RECIPIENT_DOMAIN_REASON
    if isinstance(error, GraphMailError):
        if isinstance(error.status_code, int) and 100 <= error.status_code <= 599:
            return f"Graph mail request failed (HTTP {error.status_code})."
        if str(error) in SAFE_GRAPH_ERRORS:
            return str(error)
    if isinstance(error, ImproperlyConfigured):
        return "Email configuration is incomplete."
    return UNKNOWN


def _valid_zone(value):
    try:
        return ZoneInfo(value) if value else None
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None


def format_time(value, time_zone=None, venue_zone=None):
    def display(zone):
        local = value.astimezone(zone)
        return local.strftime("%a, %b ") + str(local.day) + local.strftime(", %Y, ") + local.strftime("%I:%M %p").lstrip("0") + f" ({local:%Z})"
    return parallel_times(display, value, time_zone, venue_zone)


def parallel_times(display, start, time_zone=None, venue_zone=None, end=None):
    # Mail cannot detect a device live: use only its saved zone, never infer it from the venue.
    venue, recipient = _valid_zone(venue_zone), _valid_zone(time_zone)
    primary = venue or recipient or ZoneInfo(settings.NOTIFICATION_TIME_ZONE)
    zones = [primary]
    if venue and recipient and any(value.astimezone(venue).utcoffset() != value.astimezone(recipient).utcoffset()
                                  for value in (start, end or start)):
        zones.append(recipient)
    return '\n'.join(display(zone) for zone in zones)


NEW_EVENTS = {
    'You are registered': 'Your registration is confirmed. View or update your registration in My Training.',
    'Session changed': 'Your session details have been updated. Review the revised schedule and location.',
    'Registration cancelled': 'Your registration has been cancelled. Select another session if required.',
    'Request received': 'Your registration request is pending approval. You will receive an email when a decision is made.',
    'Session tomorrow': 'Your training session is scheduled for tomorrow.',
    'Your quiz is ready': 'The exam is now available. Review the exam details before you begin.',
    'Quiz reminder': 'Please complete the exam.',
}


def next_step(event, target, *, session=None, note=""):
    if event in NEW_EVENTS:
        return NEW_EVENTS[event]
    if event == "New training assigned":
        if target._meta.model_name != "course":
            return "An exam has been assigned to you. Review the exam details before you begin."
        if target.delivery_mode == "scheduled":
            return "Register for a training session." + (
                " Registration is subject to organizer approval." if target.requires_approval else "")
        if target.requires_approval:
            return "Submit an enrollment request. Approval is required before you can access the training."
        return "Training has been assigned to you. Open the course to begin."
    if event in {"Session registration confirmed", "Enrollment approved"}:
        if session:
            return "Your registration is confirmed. Session details are available in My Training."
        return "Your enrollment has been approved. Open the course to view availability."
    if event in {"Enrollment rejected", "Enrollment removed"}:
        sentence = ("Your enrollment request was not approved." if event == "Enrollment rejected"
                    else "Your enrollment has been cancelled.")
        return sentence + (" Review the organizer's note below." if note
                           else " Contact the organizer for further information.")
    if event == "Session cancelled":
        return "This session has been cancelled. Check available sessions to register for an alternative."
    if event == "Session rescheduled":
        return "Your session has been rescheduled. Review the updated date and time."
    return "View the training details."


# Event keys remain stable; only recipient-facing wording changes.
SESSION_MAIL = {
    # event: (subject prefix, lead, button, may carry the course description)
    'You are registered': ('Registration confirmed', 'Your registration is confirmed.', 'View session', True),
    'Session registration confirmed': ('Registration confirmed', 'Your registration is confirmed.', 'View session', True),
    'Enrollment approved': ('Registration approved', 'Your registration has been approved.', 'View session', True),
    'Request received': ('Registration pending approval', 'Your registration request is pending approval. You will receive an email when a decision is made.',
                         'View registration', False),
    'Session changed': ('Session updated', 'Your session details have been updated. Review the revised schedule and location below.', 'View session', False),
    'Session rescheduled': ('Session rescheduled', 'Your session has been rescheduled. Review the updated date and time below.', 'View session', False),
    'Registration cancelled': ('Registration cancelled', 'Your registration has been cancelled.', 'Select a session', False),
    'Session cancelled': ('Session cancelled', 'This session has been cancelled. Check available sessions to register for an alternative.', 'Select a session', False),
    'Session tomorrow': ('Session reminder', 'Your training session is scheduled for tomorrow.', 'View session', False),
}
QUIZ_MAIL = {'Your quiz is ready': ('Exam available', 'The exam is now available. Review the exam details before you begin.'),
             'Quiz reminder': ('Exam reminder', 'Please complete the exam.')}


def _local(value, time_zone=None):
    return value.astimezone(_valid_zone(time_zone) or ZoneInfo(settings.NOTIFICATION_TIME_ZONE))


def subject_time(value, time_zone=None, venue_zone=None):
    # Keep each date when venue and recipient fall on different calendar days.
    return parallel_times(lambda zone: format_time_subject(value, zone), value, time_zone, venue_zone).replace('\n', ' / ')


def format_time_subject(value, zone):
    local = value.astimezone(zone)
    return local.strftime("%a %b ") + str(local.day) + local.strftime(", %Y, ") + local.strftime("%I:%M %p").lstrip("0") + f" ({local:%Z})"


def session_when(session, time_zone=None, *, onsite=True):
    from .i18n import format_when
    return parallel_times(lambda zone: format_when(session.starts_at, session.ends_at, zone, "en", zone_parentheses=True),
                          session.starts_at, time_zone, session.time_zone if onsite else None, session.ends_at)


def session_where(course, session):
    if course.venue == "online":
        return "Online"
    return (session.location or "").strip() or "Online"


def one_line(value):
    return " ".join(str(value).split())


def session_content(event, course, session, *, note="", approved=False, old_session=None,
                    first=True, many_sessions=False, time_zone=None):
    prefix, lead, button_label, describes = SESSION_MAIL[event]
    title = course.title
    venue_zone = session.time_zone if course.venue == 'onsite' else None
    if event == 'Session tomorrow' and _local(session.starts_at, venue_zone or time_zone).date() == _local(timezone.now(), venue_zone or time_zone).date():
        # Produced on the day itself (a late batch or a session added at short notice).
        prefix, lead = 'Session reminder', 'Your training session is scheduled for today.'
    if event == 'Session tomorrow':
        subject = f"{prefix}: {title}, {subject_time(session.starts_at, time_zone=time_zone, venue_zone=venue_zone)}"
    elif event in {'Session changed', 'Session rescheduled'} and (event == 'Session rescheduled' or not old_session or
                                  (old_session.starts_at, old_session.ends_at) != (session.starts_at, session.ends_at)):
        subject = f"{prefix}: {title}, now {subject_time(session.starts_at, time_zone=time_zone, venue_zone=venue_zone)}"
    else:
        subject = f"{prefix}: {title}, {subject_time(session.starts_at, time_zone=time_zone, venue_zone=venue_zone)}"
    facts = []
    if many_sessions and session.title:
        facts.append(("Session", session.title))
    when, where = session_when(session, time_zone, onsite=course.venue == 'onsite'), session_where(course, session)
    if old_session:
        timing = (old_session.starts_at, old_session.ends_at) != (session.starts_at, session.ends_at)
        moved = session_where(course, old_session) != where
        def describe(item):
            if not timing and not moved:
                return item.title
            return ", ".join(([session_when(item, time_zone, onsite=course.venue == 'onsite')] if timing else []) + ([session_where(course, item)] if moved else []))
        facts.extend([("Previous details", describe(old_session)), ("Updated details", describe(session))])
        if not timing:
            facts.append(("Date and time", when))
        if not moved:
            facts.append(("Location", where))
    else:
        facts.extend([("Date and time", when), ("Location", where)])
    if approved and session.meeting_url:
        facts.append(("Meeting link", session.meeting_url))
    route = f"/courses?course={course.pk}&action=register"
    url = settings.APP_ORIGIN + settings.APP_BASE_PATH + route
    text, html = render_email(
        title=title, next_step=lead, facts=facts, note=note if event == 'Enrollment approved' else "",
        description=description_excerpt(course.description, 300) if describes and first else "",
        url=url, button_label=button_label, instruction_first=True,
    )
    return one_line(subject)[:500], text, html


def quiz_content(event, exam, time_zone=None):
    prefix, lead = QUIZ_MAIL[event]
    facts = []
    if exam.duration_minutes > 0:
        facts.append(("Time limit", f"{exam.duration_minutes} min"))
    if exam.questions_per_attempt:
        facts.append(("Questions", str(exam.questions_per_attempt)))
    if exam.pass_score is not None:
        facts.append(("Passing score", f"{exam.pass_score}%"))
    if exam.ends_at:
        facts.append(("Exam closes", format_time(exam.ends_at, time_zone)))
        if event == "Quiz reminder":
            lead = "Please complete the exam before the closing date."
    subject = f"{prefix}: {exam.title}" + (f", closes {subject_time(exam.ends_at, time_zone=time_zone)}" if exam.ends_at else "")
    url = settings.APP_ORIGIN + settings.APP_BASE_PATH + f"/exams?exam={exam.pk}&action=start"
    text, html = render_email(title=exam.title, next_step=lead, facts=facts, url=url,
                              button_label="Open exam", instruction_first=True)
    return one_line(subject)[:500], text, html


def message_content(event, target, *, actor=None, due_at=None, note="", session=None, approved=False, old_session=None,
                    first=True, many_sessions=False, time_zone=None):
    is_course = target._meta.model_name == "course"
    if is_course and session and session.starts_at and session.ends_at and event in SESSION_MAIL:
        return session_content(event, target, session, note=note, approved=approved, old_session=old_session,
                               first=first, many_sessions=many_sessions, time_zone=time_zone)
    if not is_course and event in QUIZ_MAIL:
        return quiz_content(event, target, time_zone)
    title = target.title
    subject = (f"{organization()['title']}: {event} - {title}").replace("\r", " ").replace("\n", " ")[:500]
    is_course = target._meta.model_name == "course"
    scheduled = is_course and target.delivery_mode == "scheduled"
    facts = []
    if actor:
        actor_label = "By"
        if event == "New training assigned":
            actor_label = "Assigned by"
        elif event in {"Enrollment approved", "Enrollment rejected", "Enrollment removed"}:
            actor_label = "Reviewed by"
        elif event in {"Session cancelled", "Session rescheduled"}:
            actor_label = "Updated by"
        facts.append((actor_label, actor.display_name or actor.username))
    if due_at:
        facts.append(("Due", format_time(due_at, time_zone)))
    if session:
        venue_zone = session.time_zone if is_course and target.venue == 'onsite' else None
        for label, value in (("Session", session.title), ("Starts", session.starts_at),
                             ("Ends", session.ends_at), ("Location", session.location)):
            if value:
                facts.append((label, format_time(value, time_zone, venue_zone) if label in {"Starts", "Ends"} else value))
        if approved and session.meeting_url:
            facts.append(("Meeting link", session.meeting_url))
    if old_session:
        venue_zone = old_session.time_zone if is_course and target.venue == 'onsite' else None
        facts.extend([('Previous session', old_session.title), ('Previous start', format_time(old_session.starts_at, time_zone, venue_zone)),
                      ('Previous end', format_time(old_session.ends_at, time_zone, venue_zone)), ('Previous location', old_session.location)])
    if is_course:
        course_format = "Self-paced"
        if scheduled:
            course_format = "On-site sessions" if target.venue == "onsite" else "Scheduled online sessions"
        facts.append(("Format", course_format))
        if target.duration_minutes > 0:
            facts.append(("Duration", f"About {target.duration_minutes} min"))
        if target.category:
            facts.append(("Category", target.category))
    else:
        # Scalar fields only: never count related questions once per recipient.
        if target.duration_minutes > 0:
            facts.append(("Time limit", f"{target.duration_minutes} min"))
        if target.questions_per_attempt:
            facts.append(("Questions", str(target.questions_per_attempt)))
        if target.pass_score is not None:
            facts.append(("Passing score", f"{target.pass_score}%"))
    # Numeric learner destinations only; no capabilities or redirect parameters.
    route = f"/courses?course={target.pk}" if is_course else f"/exams?exam={target.pk}"
    if scheduled:
        route += "&action=register"
    if event in {'Your quiz is ready', 'Quiz reminder'}:
        route += '&action=start'
    url = settings.APP_ORIGIN + settings.APP_BASE_PATH + route
    if scheduled and event in {"New training assigned", "Session cancelled", "Registration cancelled"}:
        button_label = "Select a session"
    elif session and event in {"Session registration confirmed", "Enrollment approved", "Session rescheduled", "You are registered", "Session changed", "Session tomorrow", "Request received"}:
        button_label = "View session"
    elif not is_course:
        button_label = "Open exam"
    else:
        button_label = "Open training"
    if event in {'Your quiz is ready', 'Quiz reminder'}:
        button_label = 'Open exam'
    text, html = render_email(
        title=title, event=event, next_step=next_step(event, target, session=session, note=note),
        facts=facts, note=note, description=description_excerpt(target.description),
        description_label="About this training" if is_course else "About this exam",
        url=url, button_label=button_label, instruction_first=event in NEW_EVENTS,
    )
    return subject, text, html


def enqueue(*, kind, user, target, event, dedupe_key, actor=None, context=None, expires_at=None, **content):
    """Call inside the event transaction. No delivery happens here."""
    if not mail_enabled() or not settings.EMAIL_NOTIFICATIONS_ENABLED or not user.is_active or not user.email.strip():
        return False
    if content.get('session'):
        session = content['session']
        content['approved'] = session.enrollments.filter(user=user, status='approved').exists()
        if target._meta.model_name == 'course' and event in SESSION_MAIL:
            content['many_sessions'] = target.sessions.filter(cancelled=False).count() > 1
            # The description travels only in the first mail a person gets for this course.
            content['first'] = SESSION_MAIL[event][3] and not OutboundEmail.objects.filter(
                recipient_user=user, context__course_id=target.pk).exists()
    subject, body_text, body_html = message_content(event, target, actor=actor, time_zone=user.time_zone or None, **content)
    explicit_expiry = expires_at
    expires_at = expires_at or timezone.now() + timedelta(days=7)
    if content.get("session") and explicit_expiry is None:
        expires_at = min(expires_at, content["session"].ends_at)
    _, created = OutboundEmail.objects.get_or_create(dedupe_key=dedupe_key, defaults={
        "kind": kind, "recipient_user": user, "to_email": user.email.strip(),
        "subject": subject, "body_text": body_text, "body_html": body_html,
        "created_by": actor, "context": context or {},
        "expires_at": expires_at,
    })
    return created


def enrollment_notification(row, actor, event):
    return enqueue(
        kind={'You are registered': 'registered', 'Request received': 'request_received',
              'Registration cancelled': 'registration_cancelled'}.get(event, 'enrollment_' + row.status),
        user=row.user, target=row.course, event=event,
        actor=actor, note=row.review_note if actor else "", session=row.session,
        expires_at=(timezone.now() + timedelta(days=7) if event == 'You are registered'
                    and row.session and row.session.ends_at <= timezone.now() else None),
        dedupe_key=f"enrollment:{row.pk}:{row.revision}",
        context={"course_id": row.course_id, "enrollment_id": row.pk,
                 **({"session_id": row.session_id} if row.session_id else {})},
    )


def record_verification(kind, to_email, *, user=None, error=None):
    """Best-effort metadata only; logging must not change authentication behavior."""
    if error:
        logger.warning("verification failure kind=%s exception=%s error=%s",
                       kind, type(error).__name__, sanitized_error(error))
    try:
        # Savepoint also protects an enclosing transaction if evidence cannot be saved.
        with transaction.atomic():
            record_outcome(error)
            OutboundEmail.objects.create(
                kind=kind, recipient_user=user, to_email=to_email, attempts=1,
                status="cancelled" if isinstance(error, RecipientDomainError) else "failed" if error else "sent",
                last_error=outcome_error(error) if error else "",
                sent_at=None if error else timezone.now(),
            )
    except Exception:  # noqa: BLE001 - Evidence storage must not change the authentication response.
        logger.warning("verification evidence unavailable id=none kind=%s", kind)


def locked(queryset):
    if connection.features.has_select_for_update_skip_locked:
        return queryset.select_for_update(skip_locked=True)
    return queryset.select_for_update()


def queue_state_locked():
    # Call only inside atomic(); the singleton is created lazily, including after flush.
    EmailQueueState.objects.get_or_create(pk=1)
    return EmailQueueState.objects.select_for_update().get(pk=1)


def recover_stale():
    with transaction.atomic():
        state = queue_state_locked()
        stale = locked(OutboundEmail.objects.filter(
            status="sending", next_attempt_at__lt=timezone.now() - timedelta(minutes=15),
        )).order_by("id")[:settings.EMAIL_QUEUE_BATCH]
        for row in stale:
            row.status, row.last_error = "failed", UNKNOWN
            row.save(update_fields=["status", "last_error"])
            logger.warning("delivery failure id=%s kind=%s", row.pk, row.kind)
        if state.active_email_id and not OutboundEmail.objects.filter(
            pk=state.active_email_id, status="sending",
        ).exists():
            state.active_email = None
            state.save(update_fields=["active_email"])


def accepted_last_day():
    return OutboundEmail.objects.filter(
        status="sent", sent_at__gt=timezone.now() - timedelta(hours=24),
    ).count()


def daily_budget():
    if not settings.EMAIL_DAILY_LIMIT:
        return None
    with transaction.atomic():
        state = queue_state_locked()
        # Acceptance writers hold this same lock until their log row is committed.
        return accepted_last_day(), state.accepted_total


def course_mail_enabled(user, course):
    from .access import can_assign
    return can_assign(user, course) and settings.EMAIL_NOTIFICATIONS_ENABLED and mail_enabled()


def queue_announcement(notice, attendees):
    """Render once for a frozen audience. Delivery still uses the ordinary queue worker."""
    url = settings.APP_ORIGIN + settings.APP_BASE_PATH + '/my-training?inbox=1'
    facts = [('Session', notice.session.title)] if notice.session_id else []
    subject = one_line(f'{notice.course.title} — {notice.subject}')[:500]
    body_text, body_html = render_email(
        title=notice.course.title, next_step=notice.subject, facts=facts, note=notice.body,
        url=url, button_label='Open inbox',
    )
    expires = timezone.now() + timedelta(days=7)
    outgoing = [
        OutboundEmail(
            kind='course_announcement', subject=subject, body_text=body_text, body_html=body_html,
            recipient_user_id=row.user_id, to_email=row.user.email.strip(), created_by=notice.author,
            expires_at=expires, dedupe_key=f'announcement:{notice.pk}:{row.pk}',
            context={'announcement_id': notice.pk, 'course_id': notice.course_id,
                     'session_id': notice.session_id, 'enrollment_id': row.pk},
        )
        for row in attendees if row.user.email.strip()
    ]
    OutboundEmail.objects.bulk_create(outgoing, batch_size=200)
    return len(outgoing)


def _current_announcement(mail):
    from .access import can_assign
    from .course_communication import receipts
    if not mail.recipient_user_id or not mail.created_by_id:
        return False
    receipt = receipts(mail.recipient_user_id).select_related(
        'announcement__course', 'announcement__author', 'enrollment__user',
    ).filter(
        announcement_id=mail.context.get('announcement_id'), enrollment_id=mail.context.get('enrollment_id'),
        announcement__course_id=mail.context.get('course_id'), announcement__email=True,
        announcement__session_id=mail.context.get('session_id'), announcement__author_id=mail.created_by_id,
    ).first()
    return bool(receipt and receipt.enrollment.user.email.strip() == mail.to_email
                and can_assign(receipt.announcement.author, receipt.announcement.course))


def valid_queued_notice(mail):
    from .course_sessions import released
    from .models import Enrollment, LearningAssignment
    if mail.kind == 'course_announcement':
        return _current_announcement(mail)
    if mail.kind == 'assignment' and mail.context.get('assignment_id'):
        return LearningAssignment.objects.filter(pk=mail.context['assignment_id'], cancelled_at__isnull=True).exists()
    statuses = {'registered': ('approved',), 'enrollment_approved': ('approved',),
                'request_received': ('pending',), 'session_changed': ('approved', 'pending'),
                'session_rescheduled': ('approved', 'pending'), 'session_cancelled': ('approved', 'pending')}
    if mail.kind not in statuses or 'enrollment_id' not in mail.context:
        return True
    row = Enrollment.objects.select_related('course', 'session').filter(pk=mail.context['enrollment_id']).first()
    if not row or row.status not in statuses[mail.kind]:
        return False
    session_id = mail.context.get('session_id')
    if mail.kind in ('session_changed', 'session_rescheduled', 'session_cancelled') and not session_id:
        return False
    if session_id and (row.session_id != session_id or not row.session or
                       row.session.cancelled != (mail.kind == 'session_cancelled')):
        return False
    # Nobody can register before release, so a notice for a course that is no longer open has no reader.
    return mail.kind in ('session_rescheduled', 'session_cancelled') or released(row.course)


def stale_reason(row):
    """Why a queued message should no longer go out, or ''. A day-before reminder gets its current content."""
    if row.kind in {'session_tomorrow', 'quiz_ready', 'quiz_reminder'}:
        from .reminders import valid_queued_reminder
        if not valid_queued_reminder(row):
            return 'Reminder no longer applies.'
    if not valid_queued_notice(row):
        return 'Notice no longer applies.'
    if row.kind == 'session_tomorrow':
        from .models import Enrollment
        # The reminder shows the place and meeting link as they are now, not as they were when queued.
        enrollment = Enrollment.objects.select_related('course', 'session').filter(
            pk=row.context.get('enrollment_id')).first()
        if enrollment and enrollment.session:
            row.subject, row.body_text, row.body_html = message_content(
                'Session tomorrow', enrollment.course, session=enrollment.session, approved=True,
                many_sessions=enrollment.course.sessions.filter(cancelled=False).count() > 1)
    return ''


def claim_next(budget=None):
    with transaction.atomic():
        state = queue_state_locked()
        if state.active_email_id or (state.paused_until and state.paused_until > timezone.now()):
            return None
        row = locked(OutboundEmail.objects.filter(
            status="queued", next_attempt_at__lte=timezone.now(),
        )).order_by("next_attempt_at", "id").first()
        if row is None:
            return None
        reason = ""
        if row.expires_at and row.expires_at <= timezone.now():
            reason = "Expired before delivery."
        elif not row.recipient_user_id:
            reason = "Recipient account no longer exists."
        elif not row.recipient_user.is_active:
            reason = "Recipient account is inactive."
        elif row.kind in VERIFICATION_KINDS or not row.body_text:
            reason = "Message cannot be queued."
        if not reason:
            try:
                check_recipient_domains([row.to_email])
            except RecipientDomainError:
                reason = RECIPIENT_DOMAIN_REASON
        if not reason:
            try:
                # In a savepoint: one message that cannot be checked must not stop the ones behind it.
                with transaction.atomic():
                    reason = stale_reason(row)
            except Exception:
                logger.exception("Queued mail %s could not be checked", row.pk)
                row.next_attempt_at = timezone.now() + timedelta(minutes=15)
                row.last_error = "Could not be checked; it will be tried again."
                row.save(update_fields=["next_attempt_at", "last_error"])
                return row
        if reason:
            row.status, row.last_error = "cancelled", reason
        else:
            if budget is not None:
                count, baseline = budget
                if count + state.accepted_total - baseline >= settings.EMAIL_DAILY_LIMIT:
                    return None
            row.status = "sending"
            row.attempts += 1
            row.next_attempt_at = timezone.now()
            state.active_email = row
            state.save(update_fields=["active_email"])
        row.save(update_fields=["status", "attempts", "next_attempt_at", "last_error", "subject", "body_text", "body_html"])
        return row


def mailbox_failure(error):
    code = error.status_code if isinstance(error, GraphMailError) else None
    return code in (401, 403, 404, 429, 503) or isinstance(error, ImproperlyConfigured) or (
        isinstance(error, GraphMailError) and str(error) in {
            "Graph mail authentication failed.",
            "Message sender differs from the configured Graph mailbox.",
        }
    )


def outcome_error(error):
    if isinstance(error, RecipientDomainError):
        return sanitized_error(error)
    if mailbox_failure(error):
        return sanitized_error(error)
    code = error.status_code if isinstance(error, GraphMailError) else None
    if type(code) is int and 100 <= code <= 599:
        return f"{UNKNOWN} (HTTP {code})."
    return UNKNOWN


def record_outcome(error=None, *, completed_id=None):
    """Persist mailbox health for all send paths, independent of process lifetime."""
    if isinstance(error, RecipientDomainError):
        # Release an existing claim without creating state or changing health.
        if completed_id:
            with transaction.atomic():
                state = locked(EmailQueueState.objects.filter(pk=1)).first()
                if state and state.active_email_id == completed_id:
                    state.active_email = None
                    state.save(update_fields=["active_email"])
        return
    with transaction.atomic():
        state = queue_state_locked()
        if completed_id and state.active_email_id == completed_id:
            state.active_email = None
        if error is None:
            state.accepted_total += 1
            state.consecutive_failures = 0
            state.paused_until, state.last_error = None, ""
        else:
            state.consecutive_failures += 1
            seconds = min(15, 2 ** min(state.consecutive_failures - 1, 4)) * 60
            if isinstance(error, GraphMailError) and error.status_code in (429, 503) and error.retry_after:
                seconds = max(60, min(3600, error.retry_after))
            state.paused_until = timezone.now() + timedelta(seconds=seconds)
            state.last_error = outcome_error(error)
        state.save()


def send_message(row, transport):
    if not mail_enabled():
        raise GraphMailError("Email is off.")
    check_recipient_domains([row.to_email])
    transport.open()
    message = EmailMultiAlternatives(mail_subject(row.subject), row.body_text, from_email(), [row.to_email], connection=transport)
    if row.body_html:
        message.attach_alternative(row.body_html, "text/html")
    if message.send(fail_silently=False) != 1:
        raise GraphMailError(UNKNOWN)


def deliver(row, transport):
    """Claims commit before I/O. Transport failures end the batch; policy refusals do not."""
    # A publication can be withdrawn or a learner reassigned after claim.
    # Release the claim without recording a delivery or a mailbox failure.
    if row.kind == 'course_announcement' and not valid_queued_notice(row):
        with transaction.atomic():
            state = queue_state_locked()
            if state.active_email_id == row.pk:
                state.active_email = None
                state.save(update_fields=['active_email'])
            row.status, row.last_error = 'cancelled', 'Notice no longer applies.'
            row.save(update_fields=['status', 'last_error'])
        return False
    failure = None
    try:
        send_message(row, transport)
    except Exception as error:  # noqa: BLE001 - Persist the delivery outcome even for an unexpected backend failure.
        failure = error
        row.status = "cancelled" if isinstance(error, RecipientDomainError) else "queued" if mailbox_failure(error) else "failed"
        row.last_error = outcome_error(error)
        logger.warning("delivery failure id=%s kind=%s", row.pk, row.kind)
    else:
        row.status, row.last_error, row.sent_at = "sent", "", timezone.now()
    with transaction.atomic():
        # State is always locked before mail rows, including claim/recovery paths.
        record_outcome(failure, completed_id=row.pk)
        row.save(update_fields=["status", "last_error", "sent_at"])
    return failure is not None and not isinstance(failure, RecipientDomainError)


def deliver_queued():
    if not mail_enabled() or not settings.EMAIL_NOTIFICATIONS_ENABLED:
        return 0
    started = monotonic()
    recover_stale()
    OutboundEmail.objects.filter(status="queued", expires_at__lte=timezone.now()).update(
        status="cancelled", last_error="Expired before delivery.",
    )
    budget = daily_budget()
    count = 0
    transport = get_connection(fail_silently=False)
    try:
        while count < settings.EMAIL_QUEUE_BATCH and monotonic() - started < 30:
            if not mail_enabled():
                break
            row = claim_next(budget)
            if row is None:
                break
            if row.status != "sending":
                continue
            count += 1
            if deliver(row, transport):
                break
            sleep(0.2)
    finally:
        transport.close()
    return count


def session_changed(row, actor, old_session):
    return enqueue(kind='session_changed', user=row.user, target=row.course, event='Session changed',
                   actor=actor, session=row.session, old_session=old_session,
                   dedupe_key=f'enrollment:{row.pk}:{row.revision}',
                   context={'course_id': row.course_id, 'session_id': row.session_id, 'enrollment_id': row.pk})
