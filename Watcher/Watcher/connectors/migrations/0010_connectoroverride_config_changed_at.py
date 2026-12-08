from django.db import migrations, models

RANKABLE_AIS = ('openai', 'anthropic', 'gemini', 'ollama', 'generic_llm_provider')


def keep_only_working_ais(apps, schema_editor):
    """
    The fallback order now holds only the AIs that work: those already ranked keep their order, then the other AIs
    whose last test succeeded follow, by name. A paused AI, the default AI and an AI never tested, or whose last
    test failed, leave the order.
    """
    ConnectorOverride = apps.get_model('connectors', 'ConnectorOverride')
    ConnectorHealthCheck = apps.get_model('connectors', 'ConnectorHealthCheck')

    healthy = set(ConnectorHealthCheck.objects.filter(connector_id__in=RANKABLE_AIS, healthy=True)
                  .values_list('connector_id', flat=True))
    excluded = set(ConnectorOverride.objects.filter(connector_id__in=RANKABLE_AIS)
                   .filter(models.Q(paused=True) | models.Q(is_default_llm=True))
                   .values_list('connector_id', flat=True))
    working = healthy - excluded

    ranked = list(ConnectorOverride.objects.filter(connector_id__in=RANKABLE_AIS, llm_fallback_order__isnull=False)
                  .order_by('llm_fallback_order', 'connector_id').values_list('connector_id', flat=True))
    order = [c for c in ranked if c in working] + sorted(working - set(ranked))

    ConnectorOverride.objects.filter(llm_fallback_order__isnull=False).update(llm_fallback_order=None)
    for rank, connector_id in enumerate(order, start=1):
        ConnectorOverride.objects.update_or_create(connector_id=connector_id, defaults={'llm_fallback_order': rank})


class Migration(migrations.Migration):

    dependencies = [
        ('connectors', '0009_connectoroverride_llm_fallback_order'),
    ]

    operations = [
        migrations.AddField(
            model_name='connectoroverride',
            name='config_changed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(keep_only_working_ais, migrations.RunPython.noop),
    ]