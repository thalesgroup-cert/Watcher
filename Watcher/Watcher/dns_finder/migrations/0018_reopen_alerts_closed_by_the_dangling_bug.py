"""Reopen the takeover alerts that a bug closed by mistake."""
from django.db import migrations
from django.db.models import Q


def reopen(apps, schema_editor):
    """Reopen alerts that a bug resolved. Commented ones stay, as an analyst reviewed them."""
    Alert = apps.get_model('dns_finder', 'Alert')
    Alert.objects.filter(source='subdomain_takeover', status='resolved').filter(
        Q(comments__isnull=True) | Q(comments='')
    ).update(status='pending')


class Migration(migrations.Migration):

    dependencies = [
        ('dns_finder', '0017_dnstwisted_suspicious_verdict'),
    ]

    operations = [
        # No reverse, the closed alerts cannot be told apart afterwards
        migrations.RunPython(reopen, migrations.RunPython.noop),
    ]
