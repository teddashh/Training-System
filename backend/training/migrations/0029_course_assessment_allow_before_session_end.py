from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('training', '0028_system_settings')]

    operations = [
        migrations.AddField(
            model_name='courseassessment',
            name='allow_before_session_end',
            field=models.BooleanField(db_default=False, default=True),
        ),
    ]
