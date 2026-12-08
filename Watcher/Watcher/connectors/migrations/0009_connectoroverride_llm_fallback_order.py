from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('connectors', '0008_notificationsetting_notify_if_ticket'),
    ]

    operations = [
        migrations.AddField(
            model_name='connectoroverride',
            name='llm_fallback_order',
            field=models.PositiveSmallIntegerField(blank=True, help_text='Rank (1 = first) at which this AI takes over when the default AI fails. Empty = never used as a fallback. The local AI is always tried last.', null=True, verbose_name='AI fallback order'),
        ),
    ]
