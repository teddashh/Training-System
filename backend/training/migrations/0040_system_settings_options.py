from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('training', '0039_results_folders'),
    ]

    operations = [
        migrations.AddField(
            model_name='systemsettings',
            name='options',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
