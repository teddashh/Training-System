from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


def preserve_delivery(apps, schema_editor):
    db = schema_editor.connection.alias
    if not apps.get_model('training', 'ResultsFolderAccount').objects.using(db).exists():
        return
    row, _ = apps.get_model('training', 'SystemSettings').objects.using(db).get_or_create(pk=1)
    if 'as400_results' not in row.options:
        row.options = {**row.options, 'as400_results': True}
        row.save(using=db, update_fields=['options'])


class Migration(migrations.Migration):

    dependencies: ClassVar[list[tuple[str, str]]] = [
        ('training', '0039_results_folders'),
    ]

    operations: ClassVar[list[Operation]] = [
        migrations.AddField(
            model_name='systemsettings',
            name='options',
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.RunPython(preserve_delivery, migrations.RunPython.noop),
    ]
