"""Run bounded batches against the configured remote programming judge."""
import time
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from django.db.models import F, Q
from django.utils import timezone

from ...models import ProgramJob
from ...programs import run_one


class Command(BaseCommand):
    help = 'Grade queued programs. Use --watch for continuous processing or run once from a timer.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=25, help='Maximum jobs per batch')
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--retry-failed', action='store_true', help='Requeue failed submissions once at startup')

    def handle(self, *args, **options):
        if not 1 <= options['limit'] <= 1000:
            raise CommandError('--limit must be between 1 and 1000.')
        if options['retry_failed']:
            ProgramJob.objects.filter(status='failed', bank=None).update(
                status='queued', tries=0, available_at=timezone.now(), updated_at=timezone.now())
        cleanup_at = 0
        while True:
            if options['watch']:
                close_old_connections()
            if time.monotonic() >= cleanup_at:
                now = timezone.now()
                ProgramJob.objects.filter(status__in=['done', 'failed'], updated_at__lt=now - timedelta(days=7)).filter(
                    Q(attempt__status='graded') | Q(preview__expires_at__lt=now) | Q(bank__isnull=False)
                    | (Q(practice__isnull=False) & ~Q(practice__version=F('practice__exam__practice_version')))
                ).delete()
                cleanup_at = time.monotonic() + 3600
            count = 0
            while count < options['limit'] and run_one():
                count += 1
            if count or not options['watch']:
                self.stdout.write(f'Processed {count} programming jobs.')
            if not options['watch']:
                break
            if count < options['limit']:
                time.sleep(2)
