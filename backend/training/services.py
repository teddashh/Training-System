import hashlib
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F, FilteredRelation, Max, Q, Value
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from . import judge, programs
from .i18n import translate
from .models import (
    Attempt,
    AttemptBudget,
    AuditEvent,
    CourseAssessment,
    Enrollment,
    Exam,
    Identity,
    Invitation,
    LearningAssignment,
    User,
)
from .question_rules import choice_credit, numeric_matches, text_matches, valid_points
from .runtime_settings import option
from .timing import NO_TIME_LIMIT, public_deadline


def audit(actor, action, target, detail=None):
    AuditEvent.objects.create(
        actor=actor if actor and actor.is_authenticated else None,
        action=action,
        target=str(target),
        detail=detail or {},
    )
    from .versioning import capture_audited_change
    capture_audited_change(actor, action, target, detail or {})


def find_user(identifier):
    identifier = str(identifier).strip()
    if not identifier:
        return None
    return User.objects.filter(
        Q(email__iexact=identifier)
        | Q(username__iexact=identifier)
        | Q(employee_id__iexact=identifier)
    ).first()


def identity_for_user(user):
    identity = Identity.objects.filter(user=user).first()
    if identity:
        return identity
    keys = [f"account:{user.username.casefold()}"]
    if user.employee_id:
        keys.append(f"account:{user.employee_id.casefold()}")
    if user.email:
        keys.insert(0, f"email:{user.email.casefold()}")
    matches = list(Identity.objects.filter(key__in=keys))
    if len(matches) > 1:
        raise ValidationError(
            translate(
                "This account has multiple historical guest identities. Ask an administrator to merge the assessment records first."
            )
        )
    if matches:
        identity = matches[0]
        if identity.user_id not in (None, user.id):
            raise ValidationError(
                translate(
                    "This participant identity is already linked to another account."
                )
            )
        identity.user = user
        identity.save(update_fields=["user"])
        return identity
    return Identity.objects.create(
        key=keys[0], user=user, label=user.display_name or user.username
    )


def resolve_identity(key):
    key = str(key).strip().casefold()
    if not key or len(key) > 254:
        raise ValidationError(translate("Provide a valid email or account."))
    user = find_user(key)
    if user:
        return identity_for_user(user)
    if "@" in key:
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.core.validators import validate_email

        try:
            validate_email(key)
        except DjangoValidationError:
            raise ValidationError(translate("Invalid email format."))
    identity, _ = Identity.objects.get_or_create(
        key=("email:" if "@" in key else "account:") + key, defaults={"label": key}
    )
    return identity


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def check_invite(invitation):
    # A verified visitor keeps access to their sitting/results after closing,
    # like an account holder. Entry and new starts check the window separately.
    if invitation.general_id and invitation.general.revoked:
        raise PermissionDenied(translate("This invitation is expired or disabled."))
    if invitation.training_link_id:
        from .training_links import check_training
        check_training(invitation.training_link)
        if not invitation.training_link.course.assessment_links.filter(exam_id=invitation.exam_id).exists():
            raise PermissionDenied(translate("This invitation is expired or disabled."))
    if invitation.identity.user_id and not invitation.identity.user.is_active:
        raise PermissionDenied(translate("This participant account is disabled."))
    if invitation.revoked or (not invitation.general_id and invitation.expires_at <= timezone.now()):
        raise PermissionDenied(translate("This invitation is expired or disabled."))


def require_guest_eligible(exam):
    if exam.assessment_links.filter(release='required').exists():
        raise PermissionDenied(translate('Sign in and complete the required course before taking this exam.'))


def unmet_requirements(user, now):
    # Start with all mandatory links so an absent seat, hidden course or
    # second unmet requirement cannot disappear in an enrollment join.
    completed = Enrollment.objects.filter(
        user=user, status='approved', completed_at__isnull=False, course__published=True,
    ).filter(Q(course__release_at=None) | Q(course__release_at__lte=now))
    return CourseAssessment.objects.filter(release='required').exclude(
        course_id__in=completed.values('course_id'),
    ).order_by()


def exam_audience_sets(user, *, refresh_completion=True):
    """Request-local, bounded queries; future grants are visible but cannot start."""
    result = {key: set() for key in ('assignments', 'groups', 'people', 'participation', 'blocked_required')}
    result['participation_opens'] = {}
    result['immediate_participation'] = set()
    if not user or not user.is_authenticated or not user.is_active:
        return result
    if refresh_completion:
        from .attendance import complete_ended_sessions
        complete_ended_sessions(Enrollment.objects.filter(user=user))
    now = timezone.now()
    # Fetch each type of membership in one round trip. Deduplication belongs
    # to the sets below, so the database need not sort the combined rows.
    sources = {
        'assignments': LearningAssignment.objects.filter(user=user, cancelled_at=None, exam__isnull=False),
        'groups': Exam.allowed_groups.through.objects.filter(traininggroup__memberships__user=user),
        'people': Exam.allowed_users.through.objects.filter(user=user),
    }
    rows = [source.order_by().values_list('exam_id', Value(key)) for key, source in sources.items()]
    for exam_id, key in rows[0].union(*rows[1:], all=True):
        result[key].add(exam_id)
    # Keep mandatory links even when this learner has no approved seat.
    # Filtering inside the join keeps other learners' enrollments out of the rows.
    links = CourseAssessment.objects.alias(seat=FilteredRelation('course__enrollments', condition=Q(
        course__enrollments__user=user, course__enrollments__status='approved',
    ))).filter(Q(release='required') | Q(seat__isnull=False)).order_by()
    for (exam_id, release, end, cancelled, attendance, mode, allow_before_session_end,
         completed, published, release_at, audience) in links.values_list(
            'exam_id', 'release', 'seat__session__ends_at', 'seat__session__cancelled',
            'seat__attendance', 'course__delivery_mode', 'allow_before_session_end',
            'seat__completed_at', 'course__published', 'course__release_at', 'exam__audience'):
        released = published and (release_at is None or release_at <= now)
        if release == 'required' and (completed is None or not released):
            result['blocked_required'].add(exam_id)
            continue
        if not released or audience == 'invitation':
            continue
        if release == 'after_completion' and completed is None:
            continue
        # "After the session" only exists for scheduled courses; otherwise the link acts as immediate.
        if release in ('immediate', 'after_completion', 'required') or mode != 'scheduled' or allow_before_session_end:
            result['participation'].add(exam_id)
            result['immediate_participation'].add(exam_id)
        # Same eligibility as on-site automatic completion: an active ended session,
        # approved enrollment, and no Absent mark. Present does not open a quiz early.
        elif end is not None and cancelled is False and attendance != 'absent':
            previous = result['participation_opens'].get(exam_id)
            result['participation_opens'][exam_id] = min(previous, end) if previous else end
            if end <= now:
                result['participation'].add(exam_id)
    # Multiple links may arrive in any order. A missing prerequisite wins
    # over a separate immediate grant or a future session opening.
    for blocked in result['blocked_required']:
        result['participation'].discard(blocked)
        result['immediate_participation'].discard(blocked)
        result['participation_opens'].pop(blocked, None)
    return result


def exam_opens_for(exam, user, membership=None):
    """The earliest independent grant wins; the exam's own window still applies."""
    membership = membership if membership is not None else exam_audience_sets(user)
    independent = {**membership, 'participation': membership.get('immediate_participation', set())}
    if in_exam_audience(exam, user, independent):
        return exam.starts_at
    end = membership.get('participation_opens', {}).get(exam.pk)
    return max(exam.starts_at, end) if exam.starts_at and end else end or exam.starts_at


def visible_exam(exam, user, membership=None):
    membership = membership if membership is not None else exam_audience_sets(user)
    return in_exam_audience(exam, user, membership) or exam.pk in membership.get('participation_opens', {})


def in_exam_audience(exam, user, membership=None):
    """Independent grants never override a required lesson."""
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if exam.audience == 'all' and membership is None:
        # Preserve automatic attendance completion without building four unused access sets.
        from .attendance import complete_ended_sessions
        complete_ended_sessions(Enrollment.objects.filter(user=user))
        return not unmet_requirements(user, timezone.now()).filter(exam=exam).exists()
    membership = membership if membership is not None else exam_audience_sets(user)
    if exam.pk in membership['blocked_required']:
        return False
    if exam.audience == 'all' or exam.pk in membership['assignments'] or exam.pk in membership['participation']:
        return True
    if exam.audience == 'course':
        return False
    if exam.audience == 'employees':
        return user.employment == 'employee'
    if exam.audience == 'contractors':
        return user.employment == 'contractor'
    if exam.audience == 'departments':
        return bool(user.department) and user.department in exam.allowed_departments
    if exam.audience == 'groups':
        return exam.pk in membership['groups']
    if exam.audience == 'people':
        return exam.pk in membership['people']
    return False


def next_attempt_at(rules, last_started_at):
    """Spacing uses the newest submitted, reopened or standard attempt start."""
    if not last_started_at or not rules.retry_interval_minutes:
        return None
    return last_started_at + timedelta(minutes=rules.retry_interval_minutes)


def start_attempt(exam_id, identity, invitation=None, *, request=None):
    with transaction.atomic():
        try:
            return _start_attempt(exam_id, identity, invitation, request=request)
        except PermissionDenied as exc:
            denial = exc
    raise denial


def _start_attempt(exam_id, identity, invitation=None, *, request=None):
    # Lock the exam first, including first-ever budgets. PostgreSQL serializes
    # account and guest starts, even when two workers race on an absent budget.
    # The exam row is the mutex of starts, reopenings and exam edits. It is taken
    # without the key (FOR NO KEY UPDATE) everywhere: a submission updates its
    # attempt twice in one transaction, so PostgreSQL rechecks the row's foreign
    # keys at COMMIT with a key-share lock on the exam. A full row lock here,
    # held while waiting for that attempt, would deadlock with the submission.
    exam = Exam.objects.select_for_update(no_key=True).get(pk=exam_id)
    now = timezone.now()
    if not exam.published:
        raise PermissionDenied(translate("This exam is not open or has ended."))
    active = (
        Attempt.objects.select_for_update()
        .filter(exam=exam, identity=identity, status="in_progress")
        .first()
    )
    if exam.seb_mode != "off":
        from .seb import require_seb
        require_seb(request, exam, restarting=active)
    if active:
        active.exam = exam
        active.identity = identity
    # Re-read access after waiting for a submitting attempt. Standard starts take
    # the budget lock before locking and rechecking the invitation below.
    now = timezone.now()
    if invitation:
        invitation = Invitation.objects.get(pk=invitation.pk)
        check_invite(invitation)
        if invitation.exam_id != exam.id or invitation.identity_id != identity.id:
            raise PermissionDenied(
                translate("This invitation does not apply to this exam.")
            )
        # A historical invitation can resume only its original sitting. A
        # verified mailbox alone is not proof of account course completion.
        if not (active and active.invitation_id == invitation.pk and active.deadline > now
                and (active.reopen_count or active.style == 'standard')):
            require_guest_eligible(exam)
    from .invitation_rules import invitation_rules
    rules = invitation_rules(invitation) if invitation else exam
    if active and (active.reopen_count or active.style == "standard"):
        if active.deadline > now:
            return active
        finalize(active)
        active = None
    if (rules.starts_at and now < rules.starts_at) or (
        rules.ends_at and now >= rules.ends_at
        and not (active and exam.style == "internal" and active.deadline > now)
    ):
        raise PermissionDenied(translate("This exam is not open or has ended."))
    if not invitation and not in_exam_audience(exam, identity.user):
        raise PermissionDenied(translate("You are not assigned to this exam."))
    if active and exam.style == "internal":
        if invitation and not invitation.general_id and invitation.used >= invitation.max_attempts:
            raise PermissionDenied(translate("This invitation has no remaining attempts."))
        return restart_sitting(active, exam, invitation, now)
    budget, _ = AttemptBudget.objects.select_for_update().get_or_create(exam=exam, identity=identity)
    if invitation and exam.style == "standard":
        invitation = Invitation.objects.select_for_update().get(pk=invitation.pk)
        check_invite(invitation)
    from .attempt_rounds import round_status
    allowance = round_status(exam, budget, now, rules=rules)
    if allowance['next_round_at'] and not allowance['renew_ready']:
        raise PermissionDenied({
            'code': 'round_wait',
            'detail': translate('Your next round of attempts is not available yet.'),
            'next_attempt_at': allowance['next_round_at'].isoformat(),
            'server_time': now.isoformat(),
        })
    if allowance['attempts_remaining'] <= 0:
        raise PermissionDenied(
            translate("This participant has reached the exam attempt limit.")
        )
    if invitation and not invitation.general_id and invitation.used >= invitation.max_attempts:
        raise PermissionDenied(translate("This invitation has no remaining attempts."))
    last_started_at = (
        Attempt.objects.filter(exam=exam, identity=identity)
        .exclude(status="in_progress", reopen_count=0, style="internal")
        .order_by("-number")
        .values_list("started_at", flat=True)
        .first()
    )
    eligible_at = next_attempt_at(rules, last_started_at)
    if eligible_at and now < eligible_at:
        raise PermissionDenied(
            {
                "code": "retry_wait",
                "detail": translate(
                    "The waiting period for your next attempt has not ended."
                ),
                "next_attempt_at": eligible_at.isoformat(),
                "server_time": now.isoformat(),
            }
        )
    questions = question_snapshot(exam)
    deadline = start_deadline(exam, now, rules=rules)
    if allowance['renew_ready']:
        budget.round_start_used = budget.used
        budget.round_number += 1
        audit(identity.user, 'attempt.round_renewed', budget.pk,
              {'exam': exam.pk, 'round': budget.round_number, 'prior_attempts': budget.used})
    budget.save(update_fields=["round_start_used", "round_number"])
    if exam.style == "standard":
        AttemptBudget.objects.filter(pk=budget.pk).update(used=F("used") + 1)
        if invitation:
            Invitation.objects.filter(pk=invitation.pk).update(used=F("used") + 1)
    if active:
        return restart_sitting(active, exam, invitation, now, snapshot=questions)
    number = (Attempt.objects.filter(exam=exam, identity=identity)
              .aggregate(highest=Max("number"))["highest"] or 0) + 1
    from .versioning import capture_exam_version
    attempt = Attempt.objects.create(
        exam=exam,
        exam_version=capture_exam_version(exam),
        identity=identity,
        invitation=invitation,
        number=number,
        style=exam.style,
        run=secrets.token_hex(16) if exam.style == "internal" else "",
        snapshot=questions,
        pass_score=exam.pass_score,
        allow_skip=exam.allow_skip,
        deadline=deadline,
        last_seen_at=now,
    )
    audit(
        identity.user,
        "attempt.started",
        attempt.id,
        {"exam": exam.id, "number": number},
    )
    return attempt


def restart_sitting(active, exam, invitation, now, *, snapshot=None):
    """Reset an internal sitting; standard conversion admission/charge happened above."""
    from .invitation_rules import invitation_rules
    rules = invitation_rules(invitation) if invitation else exam
    discarded = len(active.answers)
    active.answer_files.all().delete()
    from .versioning import capture_exam_version
    active.exam_version = capture_exam_version(exam)
    active.invitation = invitation
    programs.discard_edits(active, {})
    active.answers = {}
    active.snapshot = question_snapshot(exam) if snapshot is None else snapshot
    active.pass_score = exam.pass_score
    active.allow_skip = exam.allow_skip
    active.unlocked_question_count = 1
    active.answer_revision += 1
    active.started_at = active.last_seen_at = now
    active.last_saved_at = None
    active.style = exam.style
    active.run = secrets.token_hex(16) if active.style == "internal" else ""
    if not (rules.ends_at and now >= rules.ends_at):
        active.deadline = start_deadline(exam, now, active.extra_time_minutes, rules=rules)
    active.save()
    audit(active.identity.user, "attempt.restarted", active.pk,
          {"exam": exam.pk, "number": active.number, "discarded_answers": discarded,
           **({"style": "standard"} if active.style == "standard" else {})})
    return active


def start_deadline(exam, now, extra_minutes=0, *, rules=None):
    deadline = (now + timedelta(minutes=exam.duration_minutes)
                if exam.duration_minutes else NO_TIME_LIMIT)
    closing = (rules or exam).ends_at
    if closing:
        deadline = min(deadline, closing)
    return (deadline + timedelta(minutes=extra_minutes)
            if deadline != NO_TIME_LIMIT else deadline)


def pool_members(rules, names, sample):
    """Validate both editor writes and persisted papers before any attempt charge."""
    if not isinstance(rules, list) or len(rules) > 200:
        raise ValidationError(translate('Invalid question pool settings.'))
    if rules and sample is not None:
        raise ValidationError(translate('Clear Questions per attempt before using named pools.'))
    members = {}
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {'name', 'count', 'points'}:
            raise ValidationError(translate('Invalid question pool settings.'))
        name = rule['name']
        if (not isinstance(name, str) or not 1 <= len(name) <= 60 or name != name.strip()
                or not name.isprintable() or name.casefold() in seen):
            raise ValidationError(translate('Give each pool a different name, up to 60 characters.'))
        if (not valid_points(rule['points'], 1000) or
                type(rule['count']) is not int or not 1 <= rule['count'] <= 200):
            raise ValidationError(translate('Use a positive whole draw count and 0.01 to 1000 points per question, with at most two decimal places.'))
        members[name] = []
        seen.add(name.casefold())
    for index, name in enumerate(names):
        if name:
            if name not in members:
                raise ValidationError(translate('Assign every question to an existing pool or mark it fixed.'))
            members[name].append(index)
    if any(rule['count'] > len(members[rule['name']]) for rule in rules):
        raise ValidationError(translate('A pool cannot draw more questions than it contains.'))
    return members


def question_snapshot(exam):
    """Freeze one randomized paper for participant and instructor trials alike."""
    fields = ("id", "description", "type", "options", "solution",
              "answer_tolerances", "answer_matching", "grading_guide", "points")
    questions, names = [], []
    for question in exam.questions.select_related("figure").defer("figure__data"):
        row = {field: getattr(question, field) for field in fields}
        if question.partial_grading:
            row["partial_grading"] = True
        if question.points == int(question.points):
            row["points"] = int(question.points)
        if question.allow_file_upload and question.type == "essay":
            row["allow_file_upload"] = True
        if attachments := [item for item in question.attachments if not item["hidden"]]:
            row["attachments"] = attachments
        if question.explanation:
            row["explanation"] = question.explanation
        figure = question.figure
        row["figure"] = ({"key": figure.key, "width": figure.width, "height": figure.height,
                          "alt": question.figure_alt, "caption": question.figure_caption}
                         if figure else None)
        questions.append(row)
        names.append(question.pool)
    if not questions:
        raise ValidationError(translate("This exam has no questions yet."))
    random = secrets.SystemRandom()
    if exam.question_pools != [] or any(names):
        members = pool_members(exam.question_pools, names, exam.questions_per_attempt)
        selected = {i for i, name in enumerate(names) if not name}
        for rule in exam.question_pools:
            for i in random.sample(members[rule['name']], rule['count']):
                questions[i]['points'] = rule['points']
                selected.add(i)
        questions = [row for i, row in enumerate(questions) if i in selected]
    elif exam.questions_per_attempt is not None:
        if not 1 <= exam.questions_per_attempt <= len(questions):
            raise ValidationError(
                translate(
                    "Questions per attempt must be between 1 and the question pool size."
                )
            )
        selected = set(random.sample(range(len(questions)), exam.questions_per_attempt))
        questions = [q for index, q in enumerate(questions) if index in selected]
    if exam.shuffle_questions:
        random.shuffle(questions)
    for question in questions:
        if question["type"] == "code":
            question["solution"] = [programs.configured_spec(question["solution"])]
        if question["type"] == "ordering" or (
            exam.shuffle_options and question["type"] in ("single", "multiple")
        ):
            order = list(range(len(question["options"])))
            random.shuffle(order)
            question["options"] = [question["options"][i] for i in order]
            question["solution"] = [order.index(i) for i in question["solution"]]
    return questions


def question_points(question, answer, manual_grade=None):
    """One grading rule shared by attempt scoring and reporting."""
    if manual_grade is not None and manual_grade.get("points") is not None:
        return manual_grade["points"]
    if question["type"] == "code":
        return None if answer_provided(answer) else 0
    if question["type"] == "essay":
        return None
    if question["type"] in ("integer", "numeric"):
        return question["points"] if numeric_matches(question, answer) else 0
    if question["type"] == "ordering":
        return (
            question["points"]
            if (
                isinstance(answer, list)
                and all(type(value) is int for value in answer)
                and answer == question["solution"]
            )
            else 0
        )
    if question["type"] in ("single", "multiple"):
        submitted = (
            answer
            if isinstance(answer, list)
            else [answer]
            if answer is not None
            else []
        )
        selected = {str(value) for value in submitted}
        correct = {str(value) for value in question["solution"]}
        if selected == correct:
            return question["points"]
        if question["type"] == "multiple" and question.get("partial_grading"):
            return choice_credit(question, selected, correct)
    elif question["type"] == "short":
        return question["points"] if text_matches(question, answer) else 0
    return 0


def grade(attempt):
    earned, total, pending = 0, 0, False
    for question in attempt.snapshot:
        total += question["points"]
        key = str(question["id"])
        points = question_points(
            question, attempt.answers.get(key), attempt.manual_grades.get(key)
        )
        if points is None:
            pending = True
        else:
            earned += points
    attempt.score = round(earned / total * 100, 2) if total else 0
    attempt.status = "pending_review" if pending else "graded"
    attempt.passed = None if pending else attempt.score >= attempt.pass_score
    if isinstance(attempt, Attempt):
        attempt.graded_at = None if pending else timezone.now()


@transaction.atomic
def finalize(attempt):
    # Keep direct/service callers safe too; endpoint callers already own this
    # lock. Only the first transition out of in_progress may charge anything.
    if isinstance(attempt, Attempt):
        current = Attempt.objects.select_for_update().get(pk=attempt.pk)
        if current.status != "in_progress":
            attempt.refresh_from_db()
            return attempt
        attempt.reopen_count = current.reopen_count
        attempt.style = current.style
    if attempt.status != "in_progress":
        return attempt
    if isinstance(attempt, Attempt) and attempt.reopen_count == 0 and attempt.style == "internal":
        budget, _ = AttemptBudget.objects.get_or_create(
            exam_id=attempt.exam_id, identity_id=attempt.identity_id,
        )
        budget = AttemptBudget.objects.select_for_update().get(pk=budget.pk)
        AttemptBudget.objects.filter(pk=budget.pk).update(used=F("used") + 1)
        if attempt.invitation_id:
            Invitation.objects.select_for_update().get(pk=attempt.invitation_id)
            Invitation.objects.filter(pk=attempt.invitation_id).update(used=F("used") + 1)
    programs.submit_programs(attempt)
    grade(attempt)
    attempt.submitted_at = timezone.now()
    attempt.save()
    audit(
        attempt.identity.user, "attempt.submitted", attempt.id, {"score": attempt.score}
    )
    return attempt


def finalize_if_expired(attempt):
    """Recheck under the caller's row lock, including after any lock wait."""
    if (attempt.status == "in_progress" and (attempt.reopen_count > 0 or attempt.style == "standard")
            and attempt.deadline <= timezone.now()):
        finalize(attempt)
        return True
    return False


def run_gate(request, attempt):
    """Caller holds the attempt lock. Unsubmitted internal runs expire without grading."""
    from rest_framework.response import Response

    if attempt.status != "in_progress" or attempt.reopen_count or attempt.style == "standard":
        finalize_if_expired(attempt)
        return None
    current = request.headers.get("X-Attempt-Run")
    matches = bool(attempt.run) and current == attempt.run
    late = (timezone.now() - attempt.deadline).total_seconds()
    if not matches or late >= 0:
        if request.method == "GET":
            return Response({"id": str(attempt.pk), "exam_id": attempt.exam_id,
                             "title": attempt.exam.title,
                             "status": "in_progress", "left": True,
                             **({"code": "run_expired"} if matches and late >= 0 else {})})
        code, detail = (
            ("run_ended", translate("This quiz was left or started again. Start it again to continue."))
            if not matches else
            ("run_expired", translate("Time is up. Nothing was submitted and no attempt was used. Start again from the beginning."))
        )
        return Response({"code": code, "detail": detail}, status=409)
    return None


def public_start_attempt(attempt):
    return {**public_attempt(attempt), "run": attempt.run if attempt.style == "internal" and not attempt.reopen_count else ""}


def validate_answers(answers, snapshot):
    if not isinstance(answers, dict) or len(answers) > len(snapshot):
        raise ValidationError(translate("Invalid answer format."))
    valid = {str(q["id"]): q for q in snapshot}
    for key, value in answers.items():
        if key not in valid:
            raise ValidationError(
                translate("The answers contain questions outside this attempt.")
            )
        q = valid[key]
        if q["type"] == "code":
            if value != "":
                judge.validate_source(value)
        elif q["type"] in ("integer", "numeric"):
            # Preserve incomplete input (e.g. '-' or '1e') during autosave.
            # Invalid numeric expressions receive zero credit when submitted.
            if not isinstance(value, str) or len(value) > 128:
                raise ValidationError(
                    translate("Numeric answers must be text of at most 128 characters.")
                )
        elif q["type"] in ("short", "essay"):
            if not isinstance(value, str) or len(value) > 20000:
                raise ValidationError(
                    translate("The text answer exceeds the length limit.")
                )
        else:
            values = value if isinstance(value, list) else [value]
            if q["type"] == "single" and len(values) > 1:
                raise ValidationError(
                    translate("Select only one answer for a single-choice question.")
                )
            if any(
                type(v) is not int or v < 0 or v >= len(q["options"]) for v in values
            ):
                raise ValidationError(translate("This option does not exist."))
            if q["type"] == "ordering" and (
                not isinstance(value, list)
                or (value and sorted(value) != list(range(len(q["options"]))))
            ):
                raise ValidationError(
                    translate(
                        "An ordering answer must contain every item exactly once."
                    )
                )
    return answers


def answer_provided(value):
    # Presence is separate from correctness. Invalid numeric drafts still grade
    # as zero; a selection at index zero must count as an answer.
    return (
        bool(value.strip())
        if isinstance(value, str)
        else bool(value)
        if isinstance(value, list)
        else type(value) is int
    )


def available_question_count(attempt):
    return (
        len(attempt.snapshot)
        if attempt.allow_skip
        else min(attempt.unlocked_question_count, len(attempt.snapshot))
    )


def submitted_files(attempt, questions):
    ids = [q['id'] for q in questions if q.get('allow_file_upload') and q['type'] == 'essay']
    if not isinstance(attempt, Attempt) or not ids:
        return {}
    rows = attempt.answer_files.filter(question_id__in=ids, uploaded_at__isnull=False)
    return {str(qid): {'name': name, 'uploaded_at': saved_at}
            for qid, name, saved_at in rows.values_list('question_id', 'name', 'uploaded_at')}


def record_answers(attempt, answers, *, submitting=False):
    """Caller holds the attempt lock. Validate before changing any saved state."""
    available = available_question_count(attempt)
    answers = validate_answers(answers, attempt.snapshot[:available])
    files = submitted_files(attempt, attempt.snapshot[:available]) if not attempt.allow_skip else {}

    def answered(question):
        key = str(question["id"])
        return key in files or answer_provided(answers.get(key))

    if (
        submitting
        and not attempt.allow_skip
        and any(
            not answered(question)
            for question in attempt.snapshot
        )
    ):
        raise ValidationError(
            {
                "code": "answers_required",
                "detail": translate(
                    "Answer every question before submitting this exam."
                ),
            }
        )
    programs.discard_edits(attempt, answers)
    attempt.answers = answers
    attempt.answer_revision += 1
    if not attempt.allow_skip and all(
        answered(question)
        for question in attempt.snapshot[:available]
    ):
        attempt.unlocked_question_count = min(available + 1, len(attempt.snapshot))
    fields = ["answers", "answer_revision", "unlocked_question_count"]
    if isinstance(attempt, Attempt):
        attempt.last_saved_at = attempt.last_seen_at = timezone.now()
        fields += ["last_saved_at", "last_seen_at"]
    attempt.save(update_fields=fields)


def public_attempt(attempt, *, for_review=False):
    active = attempt.status == "in_progress"
    review_available = not active and (for_review or attempt.exam.allow_response_review)
    visible = active or review_available
    questions = (
        attempt.snapshot
        if not active
        else attempt.snapshot[: available_question_count(attempt)]
    )
    question_results = {
        str(q['id']): ('pending' if points is None else 'correct' if points == q['points']
                      else 'incorrect' if points == 0 else 'partial')
        for q in attempt.snapshot
        for points in [question_points(q, attempt.answers.get(str(q['id'])),
                                       attempt.manual_grades.get(str(q['id'])))]
    } if review_available else {}
    answers = attempt.answers if visible else {}
    manual_grades = attempt.manual_grades if visible else {}
    if review_available and not for_review:
        if not option('review_all_questions'):
            question_results = {
                key: result for key, result in question_results.items()
                if result in ('incorrect', 'partial')
            }
        questions = [
            {**q, "position": position}
            for position, q in enumerate(attempt.snapshot, 1)
            if str(q['id']) in question_results
        ]
        answers = {key: value for key, value in answers.items() if key in question_results}
        manual_grades = {
            key: value for key, value in manual_grades.items() if key in question_results
        }
    programming = {}
    if any(q["type"] == "code" for q in attempt.snapshot):
        programming = {
            "programs_pending": attempt.status == "pending_review" and any(
                q["type"] == "code" and answer_provided(attempt.answers.get(str(q["id"])))
                and attempt.manual_grades.get(str(q["id"]), {}).get("points") is None
                for q in attempt.snapshot
            ),
            "code_results": programs.code_results(attempt, questions, answers) if visible else {},
        }
    private_fields = {"solution", "answer_tolerances", "answer_matching", "grading_guide"}
    if not review_available or attempt.status != "graded":
        private_fields.add("explanation")
    return {
        "id": str(attempt.id),
        "exam_id": attempt.exam_id,
        "title": attempt.exam.title,
        "number": attempt.number,
        **({"style": attempt.style} if isinstance(attempt, Attempt) else {}),
        **({"seb_required": True} if active and isinstance(attempt, Attempt)
           and attempt.exam.seb_mode != "off" else {}),
        "status": attempt.status,
        "deadline": public_deadline(attempt.deadline),
        "extra_time_minutes": getattr(attempt, "extra_time_minutes", 0),
        "server_time": timezone.now(),
        "allow_skip": attempt.allow_skip,
        "review_available": review_available,
        "question_results": question_results,
        "question_count": len(attempt.snapshot),
        **programming,
        "answers": answers,
        **({"answer_files": submitted_files(attempt, questions), "reopen_count": attempt.reopen_count}
           if visible and isinstance(attempt, Attempt) and any(q.get("allow_file_upload") for q in questions)
           else {}),
        "answer_revision": attempt.answer_revision,
        "grading_revision": getattr(attempt, "grading_revision", 0),
        "questions": [
            {
                k: v
                for k, v in programs.safe_question(q).items()
                if k not in private_fields
            }
            for q in questions
        ]
        if visible
        else [],
        "score": attempt.score if attempt.status == "graded" else None,
        "passed": attempt.passed,
        "pass_score": attempt.pass_score,
        "manual_grades": manual_grades,
    }


def apply_manual_grades(attempt, marks):
    if not isinstance(marks, dict):
        raise ValidationError(translate("Invalid grading format."))
    essay = {str(q["id"]): q for q in attempt.snapshot if q["type"] == "essay"}
    for key, mark in marks.items():
        if (
            key not in essay
            or not isinstance(mark, dict)
            or type(mark.get("points")) not in (int, float)
            or not 0 <= mark["points"] <= essay[key]["points"]
            or len(str(mark.get("feedback", ""))) > 5000
        ):
            raise ValidationError(
                translate(
                    "The written-response score exceeds its points or the question does not exist."
                )
            )
    attempt.manual_grades.update(
        {
            key: {"points": mark["points"], "feedback": str(mark.get("feedback", ""))}
            for key, mark in marks.items()
        }
    )
    if isinstance(attempt, Attempt):
        attempt.grading_revision += 1
    grade(attempt)
    attempt.save()
