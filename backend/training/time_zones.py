"""Explicit IANA zones, shared by participant and venue input."""
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from rest_framework.exceptions import ValidationError

from .i18n import translate


def validate_time_zone(value):
    if value:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValidationError(translate('Choose a valid time zone.')) from None
    return value
