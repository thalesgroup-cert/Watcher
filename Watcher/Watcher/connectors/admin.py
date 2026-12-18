from django.contrib import admin
from .contrib.common_llm import LLM_FIELDS
from .models import AIUsage, ConnectorEvent, ConnectorHealthCheck, ConnectorOverride, NotificationSetting
from django import forms


class ConnectorOverrideForm(forms.ModelForm):
    class Meta:
        model = ConnectorOverride
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        
        if self.instance and self.instance.pk:
            if self.instance.connector_id not in LLM_FIELDS:
                for name in ('is_default_llm', 'llm_fallback_order'):
                    self.fields[name].disabled = True
                    self.fields[name].widget.attrs['style'] = 'display: none;'

class NoAddModelAdmin(admin.ModelAdmin):
    """Rows are only ever created programmatically (via the /connectors API
    or the scheduled health check), never by hand - hide the 'Add' button."""

    def has_add_permission(self, request):
        return False


@admin.register(ConnectorOverride)
class ConnectorOverrideAdmin(NoAddModelAdmin):
    form = ConnectorOverrideForm
    
    list_display = ('connector_id', 'is_default_llm', 'llm_fallback_order')
    list_editable = ('is_default_llm', 'llm_fallback_order')
    search_fields = ('connector_id',)
    
    def get_changelist_form(self, request, **kwargs):
        return self.form


@admin.register(ConnectorHealthCheck)
class ConnectorHealthCheckAdmin(NoAddModelAdmin):
    list_display = ('connector_id', 'healthy', 'checked_at')
    list_filter = ('healthy',)
    search_fields = ('connector_id', 'message')


@admin.register(NotificationSetting)
class NotificationSettingAdmin(NoAddModelAdmin):
    list_display = ('notification_type', 'channel', 'enabled')
    list_filter = ('channel', 'enabled')
    search_fields = ('notification_type',)


@admin.register(AIUsage)
class AIUsageAdmin(NoAddModelAdmin):
    """What each AI connector used each day (the Usage of its Overview): read only."""
    list_display = ('day', 'connector_id', 'calls', 'failed', 'prompt_tokens', 'completion_tokens', 'cost')
    list_filter = ('connector_id', 'day')
    date_hierarchy = 'day'

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ConnectorEvent)
class ConnectorEventAdmin(NoAddModelAdmin):
    """What the connectors did (the Deliveries tab): read only."""
    list_display = ('created_at', 'connector_id', 'kind', 'ok', 'subject', 'message')
    list_filter = ('kind', 'ok', 'connector_id')
    search_fields = ('connector_id', 'subject', 'message')

    def has_change_permission(self, request, obj=None):
        return False
