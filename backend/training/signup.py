"""Mailbox activation for explicitly allowed domains on unmanaged sites."""

import secrets
import uuid
from datetime import timedelta

from django.contrib.auth import login
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from . import runtime_settings as config
from .auth_views import rate_limit, user_data
from .general_invitations import mailbox_limit
from .i18n import translate
from .mail import mail_subject
from .models import EmailCode, Identity, SystemSettings, User
from .notifications import record_verification
from .services import audit, find_user, identity_for_user


class Activation(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    code = serializers.RegexField(r"^[0-9]{6}$", required=False)
    display_name = serializers.CharField(max_length=100, required=False)

    def validate(self, attrs):
        if set(self.initial_data) - set(self.fields) or ("code" in attrs) != (
            "display_name" in attrs
        ):
            raise ValidationError(translate("Check the required fields."))
        return attrs


def activation_digest(email, code, version):
    # A sign-in challenge never activates an account. A settings change voids prior invitations.
    return salted_hmac(
        "learner.registration", f"{version}|{email}|{code}", algorithm="sha256"
    ).hexdigest()


def unclaimed(email):
    return (
        not find_user(email)
        and not Identity.objects.filter(key__iexact=f"email:{email}").exists()
    )


def issue(email, version):
    code = f"{secrets.randbelow(1_000_000):06d}"
    digest = activation_digest(email, code, version)
    EmailCode.objects.update_or_create(
        email=email,
        defaults={
            "expires_at": timezone.now() + timedelta(minutes=10),
            "failures": 0,
            "digest": digest,
        },
    )
    try:
        sent = send_mail(
            mail_subject(translate("Activate your learner account")),
            translate("Use this code within 10 minutes to create your learner account.")
            + "\n"
            + code,
            config.from_email(),
            [email],
        )
        if not sent:
            raise RuntimeError("Message not accepted")
    except Exception as error:  # noqa: BLE001 - keep the public response independent of account or transport status
        EmailCode.objects.filter(email=email, digest=digest).delete()
        record_verification("registration_code", email, error=error)
    else:
        record_verification("registration_code", email)


@never_cache
@csrf_protect
@api_view(["POST"])
@permission_classes([AllowAny])
def register(request):
    if request.user.is_authenticated or not config.registration_domains():
        raise PermissionDenied()
    payload = Activation(data=request.data)
    payload.is_valid(raise_exception=True)
    values = payload.validated_data
    email = values["email"].casefold()
    rate_limit(request, email)
    allowed = email.rsplit("@", 1)[1] in config.registration_domains()
    if "code" not in values:
        mailbox_limit(email)
        if allowed and unclaimed(email):
            issue(email, config.stored().updated_at)
        return Response({"accepted": True})

    user = None
    with transaction.atomic():
        # Serialize activation with closure of the allowlist and recheck the live policy.
        row = SystemSettings.objects.select_for_update().filter(pk=1).first()
        config.invalidate()
        if (
            not row
            or not allowed
            or email.rsplit("@", 1)[1] not in config.registration_domains()
        ):
            raise PermissionDenied()
        proof = EmailCode.objects.select_for_update().filter(email=email).first()
        if (
            proof
            and proof.expires_at > timezone.now()
            and proof.failures < 5
            and unclaimed(email)
        ):
            if secrets.compare_digest(
                proof.digest, activation_digest(email, values["code"], row.updated_at)
            ):
                try:
                    with transaction.atomic():
                        user = User.objects.create_user(
                            username="learner-" + uuid.uuid4().hex,
                            email=email,
                            role="learner",
                            display_name=values["display_name"],
                            employment="contractor",
                        )
                        identity_for_user(user)
                        audit(user, "auth.registered", user.pk)
                        proof.delete()
                except IntegrityError:
                    user = None
            else:
                proof.failures += 1
                proof.save(update_fields=["failures"])
    if not user:
        raise ValidationError(
            translate("The code is invalid, already used or expired.")
        )
    login(request, user)
    return Response({"user": user_data(user)}, status=201)
