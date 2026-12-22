from typing import ClassVar

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies: ClassVar = [('training', '0041_course_starter_key')]
    operations: ClassVar = [
        migrations.AddField(
            model_name=model_name,
            name='explanation',
            field=models.TextField(blank=True, default='', db_default='', max_length=5000),
        )
        for model_name in ('question', 'bankquestion')
    ]
