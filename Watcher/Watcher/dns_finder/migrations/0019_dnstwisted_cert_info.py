"""The details of the certificate seen for a detected domain, and the one it replaced."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dns_finder', '0018_reopen_alerts_closed_by_the_dangling_bug'),
    ]

    operations = [
        migrations.AddField(
            model_name='dnstwisted',
            name='cert_info',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
