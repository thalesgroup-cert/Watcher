from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0007_screenshots_jobs_and_expiry_checks'),
    ]

    operations = [
        migrations.AddField(
            model_name='legitimatedomain',
            name='expired_alerted',
            field=models.DateField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='legitimatedomain',
            name='expired_alerted_as',
            field=models.CharField(blank=True, editable=False, max_length=16, null=True),
        ),
    ]
