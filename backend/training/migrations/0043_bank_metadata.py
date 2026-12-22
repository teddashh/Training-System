from typing import ClassVar

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies: ClassVar = [
        ('training', '0042_answer_explanations'),
    ]

    operations: ClassVar = [
        migrations.AddField(
            model_name='bankquestion',
            name='language',
            field=models.CharField(blank=True, choices=[('en', 'English'), ('zh-TW', '繁體中文'), ('es', 'Español')], db_default='', default='', max_length=10),
        ),
        migrations.AddField(
            model_name='bankquestion',
            name='tags',
            field=models.JSONField(blank=True, db_default=[], default=list),
        ),
        migrations.AddField(
            model_name='bankquestion',
            name='topic',
            field=models.CharField(blank=True, db_default='', default='', max_length=100),
        ),
    ]
