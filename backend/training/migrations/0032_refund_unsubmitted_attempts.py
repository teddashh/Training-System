import secrets
from typing import ClassVar

from django.db import migrations
from django.db.migrations.operations.base import Operation
from django.db.models import F, Value
from django.db.models.functions import Greatest


def refund_unsubmitted(apps, schema_editor):
    alias = schema_editor.connection.alias
    Attempt = apps.get_model('training', 'Attempt')
    Budget = apps.get_model('training', 'AttemptBudget')
    Invitation = apps.get_model('training', 'Invitation')
    for attempt in Attempt.objects.using(alias).filter(status='in_progress', reopen_count=0).iterator():
        Budget.objects.using(alias).filter(exam_id=attempt.exam_id, identity_id=attempt.identity_id).update(
            used=Greatest(F('round_start_used'), F('used') - 1),
        )
        if attempt.invitation_id:
            Invitation.objects.using(alias).filter(pk=attempt.invitation_id).update(
                used=Greatest(Value(0), F('used') - 1),
            )
        Attempt.objects.using(alias).filter(pk=attempt.pk).update(run=secrets.token_hex(16))


def charge_unsubmitted(apps, schema_editor):
    alias = schema_editor.connection.alias
    Attempt = apps.get_model('training', 'Attempt')
    Budget = apps.get_model('training', 'AttemptBudget')
    Invitation = apps.get_model('training', 'Invitation')
    for attempt in Attempt.objects.using(alias).filter(status='in_progress', reopen_count=0).iterator():
        budget, created = Budget.objects.using(alias).get_or_create(
            exam_id=attempt.exam_id, identity_id=attempt.identity_id,
            defaults={'used': 1},
        )
        if not created:
            Budget.objects.using(alias).filter(pk=budget.pk).update(used=F('used') + 1)
        if attempt.invitation_id:
            Invitation.objects.using(alias).filter(pk=attempt.invitation_id).update(used=F('used') + 1)


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0031_attempt_run')]
    operations: ClassVar[list[Operation]] = [migrations.RunPython(refund_unsubmitted, charge_unsubmitted)]
