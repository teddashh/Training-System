from datetime import timedelta
from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


def forwards(apps, schema_editor):
    Link = apps.get_model('training', 'GeneralInvitation')
    for link in Link.objects.using(schema_editor.connection.alias).select_related('exam').iterator():
        link.own_rules = True
        link.attempt_reset_minutes = 0
        link.retry_interval_minutes = link.exam.retry_interval_minutes
        link.save(update_fields=['own_rules', 'attempt_reset_minutes', 'retry_interval_minutes'])


def backwards(apps, schema_editor):
    Link = apps.get_model('training', 'GeneralInvitation')
    for link in Link.objects.using(schema_editor.connection.alias).select_related('exam').iterator():
        link.expires_at = link.expires_at or link.exam.ends_at or link.created_at + timedelta(days=90)
        source_limit = link.max_attempts if link.own_rules else link.exam.max_attempts
        link.max_attempts = max(1, min(100, source_limit))
        link.save(update_fields=['expires_at', 'max_attempts'])


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0037_definition_versions')]
    operations: ClassVar[list[Operation]] = [
        migrations.AddField('generalinvitation', 'own_rules', models.BooleanField(default=False, db_default=True)),
        migrations.AddField('generalinvitation', 'starts_at', models.DateTimeField(blank=True, null=True)),
        migrations.AddField('generalinvitation', 'attempt_reset_minutes', models.PositiveIntegerField(default=0, db_default=0)),
        migrations.AddField('generalinvitation', 'retry_interval_minutes', models.PositiveIntegerField(default=0, db_default=0)),
        migrations.AlterField('generalinvitation', 'expires_at', models.DateTimeField(blank=True, null=True)),
        migrations.RunPython(forwards, backwards),
    ]
