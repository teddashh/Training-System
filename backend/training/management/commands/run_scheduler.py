import time

from django.core.management import call_command
from django.core.management.base import BaseCommand

from training.attendance import complete_ended_sessions
from training.directory import scheduled_sync
from training.notifications import deliver_queued, logger
from training.reminders import produce_reminders
from training.results_folder import deliver_passed_results


def scheduler_tick():
    # Isolate each duty so a failure cannot skip later work or stop the loop.
    for duty in (lambda: call_command("expire_attempts"), complete_ended_sessions, produce_reminders, deliver_queued, scheduled_sync, deliver_passed_results):
        try:
            duty()
        except Exception as error:  # noqa: BLE001 - Every remaining duty must run even when a provider fails.
            # Never log exception text, provider responses or recipient details.
            logger.warning("scheduler duty interrupted exception=%s", type(error).__name__)


class Command(BaseCommand):
    help = "Run the single-instance attempt, email, directory and passed-results scheduler."

    def handle(self, *args, **options):
        while True:
            scheduler_tick()
            time.sleep(60)
