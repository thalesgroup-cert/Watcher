from django.contrib import admin
from .models import JobRun, LegitimateDomain, PendingAction, Screenshot
from import_export.admin import ImportExportModelAdmin


@admin.register(LegitimateDomain)
class LegitimateDomainAdmin(ImportExportModelAdmin):
    list_display = (
        'domain_name', 'ticket_id', 'contact',
        'domain_created_at', 'created_at', 'expiry',
        'ssl_expiry', 'repurchased', 'comments'
    )
    search_fields = ('domain_name', 'ticket_id', 'contact')
    list_filter = ('repurchased', 'expiry_check', 'expiry', 'ssl_expiry')
    # What the expiry checks keep about the date: where it comes from and what the last lookup said
    readonly_fields = (
        'created_at', 'expiry_source', 'expiry_check', 'expiry_checked_at',
        'expiry_pending', 'expiry_pending_source', 'expiry_pending_at', 'expiry_alerted', 'expired_alerted', 'expired_alerted_as',
    )


@admin.register(PendingAction)
class PendingActionAdmin(admin.ModelAdmin):
    list_display  = ('title', 'action_type', 'status', 'created_at', 'resolved_at', 'resolved_by')
    list_filter   = ('action_type', 'status')
    search_fields = ('title', 'description')
    readonly_fields = ('created_at', 'resolved_at', 'resolved_by')


@admin.register(Screenshot)
class ScreenshotAdmin(admin.ModelAdmin):
    """The screenshots taken on demand (the image itself is not listed): read only."""
    list_display = ('target', 'target_id', 'url', 'size', 'created_at', 'taken_by')
    list_filter = ('target', 'created_at')
    search_fields = ('url',)
    exclude = ('image',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(JobRun)
class JobRunAdmin(admin.ModelAdmin):
    """The passes of the scheduled jobs, as the Scheduled jobs page shows them: read only."""
    list_display = ('started_at', 'job', 'label', 'duration', 'failed')
    list_filter = ('failed', 'job')
    search_fields = ('job', 'label', 'error')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
