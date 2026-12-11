from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from training.models import (
    Attempt,
    AuthRate,
    EmailCode,
    ExamPreview,
    GuestEmailChallenge,
    MarksImport,
)
from training.previews import finish_preview
from training.services import finalize_if_expired


class Command(BaseCommand):
    help = "Finalize timed-out attempts; run every minute in production."

    def handle(self, *args, **options):
        count = 0
        for pk in Attempt.objects.filter(
            Q(reopen_count__gt=0) | Q(style="standard"),
            status="in_progress", deadline__lte=timezone.now()
        ).values_list("pk", flat=True):
            with transaction.atomic():
                count += finalize_if_expired(
                    Attempt.objects.select_for_update().get(pk=pk)
                )
        ExamPreview.objects.filter(expires_at__lte=timezone.now()).delete()
        # Applied receipts are evidence and are retained. Abandoned previews
        # expire after 30 minutes and are removed after a seven-day grace period.
        MarksImport.objects.exclude(status="applied").filter(
            expires_at__lt=timezone.now() - timedelta(days=7)
        ).delete()
        for pk in ExamPreview.objects.filter(
            status="in_progress", deadline__lte=timezone.now()
        ).values_list("pk", flat=True):
            with transaction.atomic():
                preview = ExamPreview.objects.select_for_update().filter(pk=pk).first()
                if preview:
                    finish_preview(preview)
        AuthRate.objects.filter(window__lt=timezone.now() - timedelta(days=1)).delete()
        EmailCode.objects.filter(expires_at__lt=timezone.now()).delete()
        GuestEmailChallenge.objects.filter(expires_at__lt=timezone.now()).delete()
        self.stdout.write(f"Finalized {count} expired attempts.")
