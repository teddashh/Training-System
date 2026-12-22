from typing import ClassVar

from django.db import migrations, models
from django.db.migrations.operations.base import Operation


class Migration(migrations.Migration):
    dependencies: ClassVar[list[tuple[str, str]]] = [('training', '0023_onsite_courses')]
    operations: ClassVar[list[Operation]] = [migrations.AddField(
        model_name='course', name='registration_key',
        field=models.CharField(max_length=64, null=True, blank=True, unique=True,
                               db_default=None, editable=False),
    )]
