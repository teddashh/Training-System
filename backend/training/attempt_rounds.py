"""Read-only allowance calculation; renewal is committed by the locked start path."""

from datetime import timedelta

from django.utils import timezone

from .models import Attempt


def round_status(exam, budget, now=None, history=None, *, rules=None):
    now = now or timezone.now()
    rules = rules or exam
    limit = (budget.limit_override if budget else None) or rules.max_attempts
    used = budget.used - budget.round_start_used if budget else 0
    number = budget.round_number if budget else 1
    renew_at = None
    awaiting_grading = False
    if budget and used >= limit and rules.attempt_reset_minutes:
        submitted = ([a for a in history if a.status != 'in_progress' or a.reopen_count or a.style == 'standard']
                     if history is not None else list(Attempt.objects.filter(
                         exam=exam, identity_id=budget.identity_id,
                     ).exclude(status='in_progress', reopen_count=0, style='internal').order_by('number')))
        attempts = submitted[budget.round_start_used:]
        awaiting_grading = any(a.status in ('in_progress', 'pending_review') for a in attempts)
        if (len(attempts) == used and attempts
                and all(a.status == 'graded' and a.passed is False and a.graded_at for a in attempts)
                and not (any(a.passed for a in history) if history is not None else Attempt.objects.filter(exam=exam, identity_id=budget.identity_id, passed=True).exists())):
            renew_at = max(a.graded_at for a in attempts) + timedelta(minutes=rules.attempt_reset_minutes)
    ready = bool(renew_at and now >= renew_at)
    # A normal renewal takes priority. The existing countdown refreshes the
    # preflight at whichever entitlement becomes usable first.
    extra_expires_at = None
    if (not ready and budget and used >= limit and budget.extra_after_used == budget.used
            and budget.extra_starts_at and budget.extra_ends_at and now < budget.extra_ends_at):
        extra_expires_at = budget.extra_ends_at
        if now >= budget.extra_starts_at:
            limit = used + 1
            renew_at = None
        elif not renew_at or budget.extra_starts_at < renew_at:
            renew_at = budget.extra_starts_at
    return {
        'round_number': number + int(ready),
        'round_attempts_used': 0 if ready else used,
        'attempts_remaining': limit if ready else max(0, limit-used),
        'effective_attempt_limit': limit,
        'next_round_at': renew_at,
        'extra_expires_at': extra_expires_at,
        'round_awaiting_grading': awaiting_grading,
        'renew_ready': ready,
    }


def change_budget(actor, exam_id, data):
    from django.db import transaction
    from rest_framework.exceptions import ValidationError
    from rest_framework.fields import DateTimeField

    from .access import require_exam
    from .i18n import translate
    from .models import AttemptBudget, Exam
    from .services import audit, next_attempt_at, resolve_identity

    operation = data.get('operation', 'limit')
    if operation not in ('limit', 'grant', 'revoke'):
        raise ValidationError(translate("Enter a valid attempt limit."))
    with transaction.atomic():
        exam = Exam.objects.select_for_update(no_key=True).get(pk=exam_id)
        require_exam(actor, exam)
        identity = resolve_identity(data.get('key', ''))
        budget, _ = AttemptBudget.objects.select_for_update().get_or_create(exam=exam, identity=identity)
        now = timezone.now()
        active = (budget.extra_after_used == budget.used and budget.extra_ends_at
                  and budget.extra_ends_at > now)
        if operation != 'revoke' and active:
            raise ValidationError(translate("Revoke the current grant before changing the allowance."))
        if operation == 'limit':
            try:
                limit = int(data['limit'])
            except (KeyError, ValueError, TypeError, OverflowError):
                raise ValidationError(translate("Enter a valid attempt limit."))
            if not 1 <= limit <= 100:
                raise ValidationError(translate("Attempts must be between 1 and 100."))
            if limit < budget.used - budget.round_start_used:
                raise ValidationError(translate("The limit cannot be lower than the attempts already used."))
            budget.limit_override = limit
            budget.save(update_fields=['limit_override'])
            result = {'limit': limit, 'used': budget.used}
            audit(actor, 'budget.changed', budget.pk, result)
            return result

        if operation == 'grant':
            attempts = Attempt.objects.filter(exam=exam, identity=identity)
            last = attempts.order_by('-number').first()
            if (not last or attempts.exclude(status='graded', passed=False).exists()
                    or round_status(exam, budget, now)['attempts_remaining']):
                raise ValidationError(translate(
                    "Grant one extra attempt only after all attempts have been used and graded without a pass."
                ))
            start = DateTimeField().run_validation(data.get('starts_at'))
            end = DateTimeField().run_validation(data.get('ends_at'))
            opens = max(t for t in (now, start, exam.starts_at, next_attempt_at(exam, last.started_at)) if t)
            if end <= opens or (exam.ends_at and end > exam.ends_at):
                raise ValidationError(translate("Choose a valid extra attempt window before the exam closes."))
            budget.extra_after_used = budget.used
            budget.extra_starts_at = start
            budget.extra_ends_at = end
        else:
            if not active:
                raise ValidationError(translate("Choose an unused extra attempt to revoke."))
            budget.extra_after_used = budget.extra_starts_at = budget.extra_ends_at = None
        budget.save(update_fields=['extra_after_used', 'extra_starts_at', 'extra_ends_at'])
        result = {'operation': operation, 'used': budget.used,
                  'starts_at': budget.extra_starts_at.isoformat() if budget.extra_starts_at else None,
                  'ends_at': budget.extra_ends_at.isoformat() if budget.extra_ends_at else None}
        audit(actor, 'budget.' + operation, budget.pk, result)
        return result
