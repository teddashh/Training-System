import secrets
from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation
from django.db.models import F, Value
from django.db.models.functions import Greatest


def refund_standard_starts(apps, schema_editor):
    alias = schema_editor.connection.alias
    Attempt = apps.get_model('training', 'Attempt')
    Budget = apps.get_model('training', 'AttemptBudget')
    Invitation = apps.get_model('training', 'Invitation')
    for attempt in Attempt.objects.using(alias).filter(status='in_progress', reopen_count=0, style='standard').iterator():
        Budget.objects.using(alias).filter(exam_id=attempt.exam_id, identity_id=attempt.identity_id).update(
            used=Greatest(F('round_start_used'), F('used') - 1),
        )
        if attempt.invitation_id:
            Invitation.objects.using(alias).filter(pk=attempt.invitation_id).update(
                used=Greatest(Value(0), F('used') - 1),
            )
        Attempt.objects.using(alias).filter(pk=attempt.pk).update(run=secrets.token_hex(16))


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0032_refund_unsubmitted_attempts')]
    operations: ClassVar[list[Operation]] = [
        migrations.AddField(
            model_name='exam', name='style',
            field=models.CharField(max_length=16,
                choices=[('internal', 'Internal training exam'), ('standard', 'Standard exam')],
                default='internal', db_default='internal'),
        ),
        migrations.AddField(
            model_name='attempt', name='style',
            field=models.CharField(max_length=16,
                choices=[('internal', 'Internal training exam'), ('standard', 'Standard exam')],
                default='internal', db_default='internal'),
        ),
        migrations.RunPython(migrations.RunPython.noop, refund_standard_starts),
    ]
