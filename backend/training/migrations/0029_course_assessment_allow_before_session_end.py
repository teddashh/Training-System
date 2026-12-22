from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0028_system_settings')]

    operations: ClassVar[list[Operation]] = [
        migrations.AddField(
            model_name='courseassessment',
            name='allow_before_session_end',
            field=models.BooleanField(db_default=False, default=True),
        ),
    ]
