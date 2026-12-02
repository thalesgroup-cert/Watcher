from django.contrib import admin
from .models import Alert, MonitoredPage, PageScreenshot, PageVersion, Site, Subscriber
from import_export import resources
from import_export.admin import ExportMixin
from common.misp import get_misp_uuid


def custom_titled_filter(title):
    class Wrapper(admin.FieldListFilter):
        def __new__(cls, *args, **kwargs):
            instance = admin.FieldListFilter.create(*args, **kwargs)
            instance.title = title
            return instance

    return Wrapper


class AlertResource(resources.ModelResource):
    class Meta:
        model = Alert


@admin.register(Alert)
class Alert(ExportMixin, admin.ModelAdmin):
    list_display = ['id', 'type', 'site', 'new_ip', 'new_ip_second', 'new_MX_records', 'new_mail_A_record_ip', 'old_ip',
                    'old_ip_second', 'old_MX_records', 'old_mail_A_record_ip', 'difference_score',
                    'new_server_banner', 'old_server_banner', 'new_x_powered_by', 'old_x_powered_by',
                    'status', 'created_at']
    list_filter = ('type', 'site', ('status', custom_titled_filter('Active Status')), 'created_at')
    search_fields = ['id', 'type', 'site__domain_name', 'new_ip', 'new_ip_second', 'old_ip', 'old_ip_second', 'difference_score', 'new_MX_records',
                     'new_mail_A_record_ip', 'old_MX_records', 'old_mail_A_record_ip',
                     'new_server_banner', 'old_server_banner', 'new_x_powered_by', 'old_x_powered_by']
    resource_class = AlertResource

    def has_add_permission(self, request):
        return False

    def make_disable(self, request, queryset):
        rows_updated = queryset.update(status=False)

        if rows_updated == 1:
            message_bit = "1 alert was"
        else:
            message_bit = "%s alerts were" % rows_updated
        self.message_user(request, "%s successfully marked as disable." % message_bit)

    make_disable.short_description = "Disable selected alerts"

    def make_enable(self, request, queryset):
        rows_updated = queryset.update(status=True)

        if rows_updated == 1:
            message_bit = "1 alert was"
        else:
            message_bit = "%s alerts were" % rows_updated
        self.message_user(request, "%s successfully marked as enable." % message_bit)

    make_enable.short_description = "Enable selected alerts"

    actions = [make_disable, make_enable]


class SiteResource(resources.ModelResource):
    class Meta:
        model = Site
        exclude = (
        'misp_event_uuid', 'monitored', 'content_monitoring', 'content_fuzzy_hash', 'mail_monitoring',
        'ip_monitoring', 'network_history')


@admin.register(Site)
class Site(ExportMixin, admin.ModelAdmin):
    list_display = ['rtir', 'domain_name', 'ticket_id', 'registrar', 'legitimacy', 'ip', 'ip_second',
                    'monitored', 'web_status', 'server_banner', 'x_powered_by',
                    'takedown_request', 'legal_team', 'blocking_request',
                    'display_misp_uuid', 'created_at', 'expiry', 'domain_created_at', 'domain_expiry', 'ssl_expiry']
    list_filter = ['created_at', 'expiry', 'domain_created_at', 'domain_expiry', 'ssl_expiry', 'monitored', 'web_status', 'legitimacy', 
                   'takedown_request', 'legal_team', 'blocking_request']
    search_fields = ['rtir', 'domain_name', 'ip', 'ip_second', 'registrar']
    resource_class = SiteResource
    # What the checks keep: where the domain expiry comes from, what the last lookup said, the network seen so far
    readonly_fields = [
        'display_misp_uuid', 'domain_expiry_source', 'domain_expiry_check', 'domain_expiry_checked_at', 'domain_expiry_pending',
        'domain_expiry_pending_source', 'domain_expiry_pending_at', 'domain_expiry_alerted', 'mx_missed', 'network_history',
    ]

    def has_add_permission(self, request):
        return False

    def display_misp_uuid(self, obj):
        uuid = get_misp_uuid(obj.domain_name)
        if not uuid:
            return "-"
        
        if len(uuid) == 1:
            return uuid[0]
        else:
            return ", ".join(uuid)

    display_misp_uuid.short_description = "MISP Event UUID"


@admin.register(Subscriber)
class Subscriber(admin.ModelAdmin):
    list_display = ('user_rec', 'created_at', 'email')
    list_filter = ('email',) 
    search_fields = ('user_rec__username',)
    fieldsets = (
        (None, { 
            'fields': ('user_rec', 'created_at')
        }),
        ('E-mail', {
            'fields': ('email',),
            'description': "Tick to send this subscriber the notifications by e-mail. Slack, Citadel and TheHive are set once for the whole instance under Connectors > Notifications."
        }),
    )

@admin.register(MonitoredPage)
class MonitoredPageAdmin(admin.ModelAdmin):
    list_display = ['id', 'name', 'url', 'threshold', 'check_interval', 'is_active', 'last_status', 'last_checked',
                    'last_changed']
    list_filter = ('is_active', 'last_status')
    search_fields = ['name', 'url']


@admin.register(PageScreenshot)
class PageScreenshotAdmin(admin.ModelAdmin):
    """The screenshot kept with a version of a page (the image itself is not listed): read only."""
    list_display = ['id', 'version', 'size', 'created_at']
    list_filter = ('created_at',)
    exclude = ('image',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(PageVersion)
class PageVersionAdmin(admin.ModelAdmin):
    list_display = ['id', 'page', 'created_at', 'size', 'change_ratio', 'notified']
    list_filter = ('notified', 'page', 'created_at')
    search_fields = ['page__name', 'page__url']
    exclude = ('text',)
