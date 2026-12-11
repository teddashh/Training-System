from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('training', '0030_general_invitation')]
    operations = [
        migrations.AddField(
            model_name='attempt', name='run',
            field=models.CharField(max_length=32, blank=True, default='', db_default=''),
        ),
    ]
