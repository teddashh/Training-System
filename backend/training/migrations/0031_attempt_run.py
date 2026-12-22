from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0030_general_invitation')]
    operations: ClassVar[list[Operation]] = [
        migrations.AddField(
            model_name='attempt', name='run',
            field=models.CharField(max_length=32, blank=True, default='', db_default=''),
        ),
    ]
