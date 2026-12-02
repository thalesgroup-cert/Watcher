"""What Suspicious already holds about a detected domain (the Suspicious connector)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('dns_finder', '0016_alert_feed_indexes_and_notifications'),
    ]

    operations = [
        migrations.AddField(
            model_name='dnstwisted',
            name='suspicious_verdict',
            field=models.CharField(blank=True, max_length=12, null=True),
        ),
        migrations.AddField(
            model_name='dnstwisted',
            name='suspicious_analyzed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='dnstwisted',
            name='suspicious_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
