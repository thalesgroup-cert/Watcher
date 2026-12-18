from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0008_legitimatedomain_expired_alerts'),
    ]

    operations = [
        migrations.AlterField(
            model_name='pendingaction',
            name='action_type',
            field=models.CharField(choices=[('udrp_transfer', 'UDRP - Transfer domain to Legitimate Domains'), ('connector_health_check', 'Connector - Health check failed'), ('site_domain_available', 'Website Monitoring - Domain now available'), ('legitimate_domain_lost', 'Legitimate Domains - Domain no longer registered'), ('source_failing', 'RSS source - Failing for weeks'), ('health_issue', 'Watcher - Health problem')], max_length=50),
        ),
    ]
