from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('connectors', '0007_notification_settings_and_events'),
    ]

    operations = [
        migrations.AddField(
            model_name='notificationsetting',
            name='notify_if_ticket',
            field=models.BooleanField(default=True),
        ),
    ]
