from typing import ClassVar

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies: ClassVar = [('training', '0040_system_settings_options')]
    operations: ClassVar = [
        migrations.AddField(
            model_name='course',
            name='starter_key',
            field=models.CharField(editable=False, max_length=70, null=True, unique=True),
        ),
    ]
