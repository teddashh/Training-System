"""Self-service settings for the signed-in account. Role and directory fields stay server-owned."""
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .auth_views import rate_limit, user_data
from .brand import BRAND
from .general_invitations import mailbox_limit
from .i18n import translate
from .mail import (
    RecipientDomainError,
    check_recipient_domains,
    mail_subject,
    recipient_domain_detail,
)
from .models import (
    EmailCode,
    GuestEmailChallenge,
    Identity,
    Invitation,
    OutboundEmail,
    ProfileEmailChange,
    TrainingLinkVisitor,
    User,
)
from .notifications import record_verification
from .runtime_settings import (
    from_email,
    mail_enabled,
    sign_in_server,
    verification_brand,
)
from .services import audit, identity_for_user
from .time_zones import validate_time_zone


def editable(user):
    return not (BRAND.get('managed_identity') or sign_in_server() or user.entra_subject
                or user.google_subject or user.directory_seen_at or user.directory_disabled_at)


def email_change_allowed(user):
    return bool(user.is_active and editable(user) and mail_enabled()
                and (user.email or (settings.PASSWORD_SIGN_IN and user.has_usable_password())))


class ProfileInput(serializers.Serializer):
    display_name = serializers.CharField(max_length=100, required=False)
    time_zone = serializers.CharField(max_length=64, required=False, allow_blank=True, validators=[validate_time_zone])


def locked_user(request):
    user = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
    if not user:
        raise PermissionDenied()
    user.learner_view = getattr(request.user, 'learner_view', False)
    return user


@never_cache
@api_view(['GET','PATCH'])
def profile(request):
    if request.method == 'GET':
        return Response({'user':user_data(request.user)})
    form = ProfileInput(data=request.data)
    form.is_valid(raise_exception=True)
    values = form.validated_data
    if not values or set(request.data) - set(form.fields):
        raise ValidationError(translate('Check the required fields.'))
    with transaction.atomic():
        user = locked_user(request)
        if 'display_name' in values:
            if not editable(user):
                raise PermissionDenied()
            Identity.objects.filter(user=user, label__in=[user.display_name, user.username]).update(label=values['display_name'])
            user.display_name = values['display_name']
        if 'time_zone' in values:
            user.time_zone = values['time_zone']
            user.time_zone_pinned = bool(user.time_zone)
        user.save(update_fields=['display_name','time_zone','time_zone_pinned'])
        audit(user,'user.profile_changed',user.pk,{'fields':sorted(values)})
    return Response({'user':user_data(user)})


class EmailInput(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    current_password = serializers.CharField(required=False, max_length=4096, trim_whitespace=False, write_only=True)


def check_destination(user, email):
    if not email_change_allowed(user):
        raise PermissionDenied()
    try:
        check_recipient_domains([value for value in [email, user.email] if value])
    except RecipientDomainError:
        raise ValidationError(recipient_domain_detail()) from None
    if (User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email) | Q(employee_id__iexact=email)).exists()
            or Identity.objects.filter(key__in=['email:' + email, 'account:' + email]).exists()):
        raise ValidationError(translate('This address is unavailable. Choose another email.'))


def challenge_digest(change, current, new):
    # The changed address, account, password revision and both proofs must agree.
    value = '|'.join([str(change.pk), str(change.user_id), change.user.password, change.current_email,
                      change.new_email, current, new])
    return salted_hmac('profile.change_email', value, algorithm='sha256').hexdigest()


@never_cache
@api_view(['POST'])
def request_email_change(request):
    if not email_change_allowed(request.user):
        raise PermissionDenied()
    rate_limit(request, f'change-email:{request.user.pk}')
    form = EmailInput(data=request.data)
    form.is_valid(raise_exception=True)
    email = form.validated_data['email'].casefold()
    if len(email) > 254:
        raise ValidationError(translate('Invalid email format.'))
    check_destination(request.user,email)
    mailbox_limit(email)
    if request.user.email:
        mailbox_limit(request.user.email.casefold())
    with transaction.atomic():
        user = locked_user(request)
        check_destination(user, email)
        if not user.email and not user.check_password(form.validated_data.get('current_password', '')):
            raise ValidationError(translate('The current password is incorrect.'))
        current = f'{secrets.randbelow(1000000):06d}' if user.email else ''
        new = f'{secrets.randbelow(1000000):06d}'
        ProfileEmailChange.objects.filter(Q(user=user) | Q(expires_at__lte=timezone.now())).delete()
        change = ProfileEmailChange(user=user, current_email=user.email, new_email=email,
                                    expires_at=timezone.now()+timedelta(minutes=10))
        change.digest = challenge_digest(change,current,new)
        change.save()
    for address, code in [(change.current_email,current),(email,new)]:
        if not address:
            continue
        try:
            delivered = send_mail(mail_subject(translate('{organization} email change',organization=verification_brand())),
                translate('Your code for changing the account email is {code}. It expires in 10 minutes. Do not share it.',
                          code=code), from_email(), [address])
            if not delivered:
                raise RuntimeError('Email delivery failed.')
        except Exception as error:  # noqa: BLE001 - never accept proofs after an incomplete delivery.
            ProfileEmailChange.objects.filter(pk=change.pk).delete()
            record_verification('profile_email_code',address,user=user,error=error)
            return Response({'detail':translate('Email delivery failed. Please try again or contact the organizer.')},status=503)
        record_verification('profile_email_code',address,user=user)
    request.session['profile_email_change'] = str(change.pk)
    return Response({'sent':True,'requires_current_code':bool(current)})


def replace_email(user, change):
    old, new = change.current_email.casefold(), change.new_email
    check_destination(user,new)
    identity = identity_for_user(user)
    if old and identity.key == 'email:' + old:
        identity.key = 'email:' + new
        identity.save(update_fields=['key'])
    # Retire old capabilities, preserving the same identity, attempts and budgets.
    EmailCode.objects.filter(email__in=[old,new]).delete()
    GuestEmailChallenge.objects.filter(Q(email__in=[address for address in [old,new] if address])
                                       | Q(invitation__identity=identity)).delete()
    if old:
        Invitation.objects.filter(identity=identity,verification_email__iexact=old).update(verification_email=new)
        TrainingLinkVisitor.objects.filter(identity=identity,email__iexact=old).update(email=new)
        OutboundEmail.objects.filter(recipient_user=user,status='queued',to_email__iexact=old).update(to_email=new)
    user.email = new
    user.save(update_fields=['email'])
    change.delete()
    audit(user,'user.email_changed',user.pk)


@never_cache
@api_view(['POST'])
def verify_email_change(request):
    if not email_change_allowed(request.user):
        raise PermissionDenied()
    rate_limit(request, f'change-email:{request.user.pk}')
    current = request.data.get('current_code','') if isinstance(request.data,dict) else ''
    new = request.data.get('code','') if isinstance(request.data,dict) else ''
    if not isinstance(current,str) or not isinstance(new,str) or len(current) > 6 or len(new) != 6:
        raise ValidationError(translate('The code is invalid, already used or expired.'))
    try:
        with transaction.atomic():
            user = locked_user(request)
            change = ProfileEmailChange.objects.select_for_update().filter(
                pk=request.session.get('profile_email_change'),user=user,expires_at__gt=timezone.now(),
                failures__lt=5,current_email=user.email).first()
            if change:
                change.user = user
                if secrets.compare_digest(change.digest, challenge_digest(change,current,new)):
                    replace_email(user,change)
                    request.session.pop('profile_email_change',None)
                    return Response({'user':user_data(user)})
                change.failures += 1
                change.save(update_fields=['failures'])
    except IntegrityError:
        raise ValidationError(translate('This address is unavailable. Choose another email.')) from None
    raise ValidationError(translate('The code is invalid, already used or expired.'))
