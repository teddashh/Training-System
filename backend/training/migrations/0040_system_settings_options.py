from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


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
    ]
