"""General links require mailbox proof before issuing a personal invitation."""

import hashlib
import math
import secrets
from datetime import timedelta
from typing import ClassVar

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, Throttled, ValidationError
from rest_framework.response import Response

from .access import can_invite, require_invite, scope_q
from .i18n import translate
from .invitation_rules import general_rules
from .models import (
    LINK_MATERIALS,
    AuthRate,
    Exam,
    GeneralInvitation,
    Identity,
    Invitation,
    User,
)
from .runtime_settings import mail_enabled
from .serializers import ExamSerializer
from .services import audit, hash_token, identity_for_user, require_guest_eligible


def general_token(link):
    return salted_hmac(
        "training.invitation.general.v1", str(link.pk), algorithm="sha256"
    ).hexdigest()


def check_general(link, *, require_mail=True):
    closing = general_rules(link).ends_at
    if link.revoked or (closing and closing <= timezone.now()):
        raise PermissionDenied(translate("This invitation is expired or disabled."))
    require_guest_eligible(link.exam)
    if require_mail and not mail_enabled():
        raise ValidationError(translate("Email is off."))


def general_info(link):
    check_general(link)
    return {"email_required": True, "title": link.exam.title, "style": link.exam.style}


def pending_general(request):
    link = get_object_or_404(
        GeneralInvitation.objects.select_related("exam"),
        pk=request.session.get("guest_pending_general"),
    )
    check_general(link)
    return link


def mailbox_limit(email):
    """One address counter across links, separate from network/account counters."""
    now = timezone.now()
    key = hashlib.sha256(f"general-mailbox:{email}".encode()).hexdigest()
    with transaction.atomic():
        AuthRate.objects.get_or_create(key=key, defaults={"window": now})
        row = AuthRate.objects.select_for_update().get(pk=key)
        if row.window <= now - timedelta(minutes=10):
            row.count, row.window = 0, now
        blocked = row.count >= 5
        if not blocked:
            row.count += 1
            row.save(update_fields=["count", "window"])
        wait = max(1, math.ceil((row.window + timedelta(minutes=10) - now).total_seconds()))
    if blocked:
        raise Throttled(wait=wait, detail=translate("Too many sign-in attempts. Please try again later."))


def identity_for_email(email):
    # Both link verification paths use this lookup. Do not take a user lock:
    # quiz workflows lock their owner before their exam/link rows.
    user = User.objects.filter(email__iexact=email).order_by("pk").first()
    if user:
        try:
            with transaction.atomic():
                identity = identity_for_user(user)
        except IntegrityError:
            # Different exams can race on this account's first identity. The
            # unique key/user constraints arbitrate; retry after the savepoint.
            identity = identity_for_user(user)
    else:
        identity, _ = Identity.objects.get_or_create(
            key="email:" + email, defaults={"label": email},
        )
    return identity


def personal_for_general(link, email):
    identity = identity_for_email(email)
    rules = general_rules(link)
    inv, created = Invitation.objects.get_or_create(
        general=link, identity=identity,
        defaults={
            # Legacy snapshots aid rollback; live access always reads the link.
            "exam": link.exam, "max_attempts": max(1, min(100, rules.max_attempts)),
            "expires_at": rules.ends_at or timezone.now() + timedelta(days=90),
            "created_by_id": link.created_by_id,
            "require_email_verification": True, "verification_email": email,
            "token_hash": hash_token(secrets.token_urlsafe(32)),
        },
    )
    if created:
        audit(None, "invitation.created", inv.pk, {"exam": link.exam_id, "general": str(link.pk)})
    # Serialize with an individual manager revoke too; never restore its access.
    return Invitation.objects.select_for_update(of=("self",)).select_related(
        "exam", "general", "general__exam", "identity", "identity__user",
    ).get(pk=inv.pk)


class GeneralInvitationInput(serializers.Serializer):
    materials = serializers.ChoiceField(choices=[*LINK_MATERIALS, ('none', 'Not shown')], default='set')
    exam = serializers.IntegerField(min_value=1)
    own_rules = serializers.BooleanField(default=False)
    starts_at = serializers.DateTimeField(allow_null=True, required=False)
    ends_at = serializers.DateTimeField(allow_null=True, required=False)
    max_attempts = serializers.IntegerField(min_value=1, required=False)
    attempt_reset_minutes = serializers.IntegerField(min_value=0, max_value=525600, required=False)
    retry_interval_minutes = serializers.IntegerField(min_value=0, max_value=525600, required=False)

    def validate_max_attempts(self, value):
        # The exam UI caps this at 100; its API uses the database field's bound.
        return ExamSerializer().fields['max_attempts'].run_validation(value)

    def validate(self, data):
        if 'days' in self.initial_data:
            raise serializers.ValidationError({'days': translate('Use the exam rules or set rules for this link.')})
        if data['own_rules']:
            missing = {key: translate('This field is required.') for key in
                       ('max_attempts', 'attempt_reset_minutes', 'retry_interval_minutes') if key not in data}
            if missing:
                raise serializers.ValidationError(missing)
        return data


class GeneralInvitationSerializer(serializers.ModelSerializer):
    ends_at = serializers.DateTimeField(source='expires_at', read_only=True)
    effective_ends_at = serializers.SerializerMethodField()
    exam_title = serializers.CharField(source="exam.title", read_only=True)
    participants = serializers.IntegerField(read_only=True)
    state = serializers.SerializerMethodField()
    url = serializers.SerializerMethodField()

    class Meta:
        model = GeneralInvitation
        fields: ClassVar[list[str]] = ["id", "materials", "exam", "exam_title", "own_rules", "starts_at", "ends_at",
                  "max_attempts", "attempt_reset_minutes", "retry_interval_minutes", "effective_ends_at", "revoked",
                  "created_at", "state", "participants", "url"]

    def get_effective_ends_at(self, link):
        value = general_rules(link).ends_at
        return value.isoformat() if value else None

    def get_state(self, link):
        if link.revoked:
            return "revoked"
        closing = general_rules(link).ends_at
        return "expired" if closing and closing <= timezone.now() else "active"

    def get_url(self, link):
        if self.get_state(link) != "active":
            return None
        return settings.APP_ORIGIN + settings.APP_BASE_PATH + "/invite#" + general_token(link)


class GeneralInvitations(viewsets.GenericViewSet):
    serializer_class = GeneralInvitationSerializer

    def get_queryset(self):
        if not can_invite(self.request.user):
            raise PermissionDenied()
        return GeneralInvitation.objects.select_related("exam").filter(
            scope_q(self.request.user, "exams", "exam__")
        ).annotate(participants=Count("invitations")).order_by("-created_at", "-id")

    def list(self, request):
        response = Response(self.get_serializer(self.get_queryset()[:200], many=True).data)
        response["Cache-Control"] = "no-store"
        return response

    @transaction.atomic
    def create(self, request):
        data = GeneralInvitationInput(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        exam = get_object_or_404(Exam.objects.select_for_update(no_key=True), pk=values["exam"])
        require_invite(request.user, exam)
        require_guest_eligible(exam)
        if not mail_enabled():
            raise ValidationError(translate("Email is off."))
        rules = {}
        if values['own_rules']:
            start, end = values.get('starts_at'), values.get('ends_at')
            errors = {}
            if start and exam.starts_at and start < exam.starts_at:
                errors['starts_at'] = translate('The opening time cannot be before the exam opens.')
            if end and exam.ends_at and end > exam.ends_at:
                errors['ends_at'] = translate('The closing time cannot be after the exam closes.')
            effective_start, effective_end = start or exam.starts_at, end or exam.ends_at
            if effective_start and effective_end and effective_start >= effective_end:
                errors['ends_at'] = translate('The closing time must be after the opening time.')
            if errors:
                raise ValidationError(errors)
            rules = {key: values[key] for key in ('max_attempts', 'attempt_reset_minutes', 'retry_interval_minutes')}
            rules.update(starts_at=start, expires_at=end)
        link = GeneralInvitation(exam=exam, materials=values['materials'], own_rules=values['own_rules'],
                                 created_by=request.user, **rules)
        link.token_hash = hash_token(general_token(link))
        link.save()
        link.participants = 0
        audit(request.user, "invitation.general_created", link.pk, {"exam": exam.pk})
        response = Response(self.get_serializer(link).data, status=201)
        response["Cache-Control"] = "no-store"
        return response

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def revoke(self, request, pk=None):
        # No joined row locks or exam lock: general -> personal invitations.
        link = get_object_or_404(GeneralInvitation.objects.select_for_update(), pk=pk)
        require_invite(request.user, link.exam)
        already = link.revoked
        link.revoked = True
        link.save(update_fields=["revoked"])
        count = link.invitations.filter(revoked=False).update(revoked=True)
        # A repeated call changes nothing and leaves no second audit row.
        if not already or count:
            audit(request.user, "invitation.general_revoked", link.pk,
                  {"exam": link.exam_id, "invitations": count})
        return Response({"ok": True})
