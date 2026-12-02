# -*- coding: utf-8 -*-
from __future__ import unicode_literals

from django.contrib import admin
from .models import Source, PostUrl, TrendyWord, BannedWord, Summary, Subscriber, MonitoredKeyword, KeywordHit, WatcherConfiguration
from import_export import resources
from import_export.admin import ImportExportModelAdmin, ExportMixin


class SourceResource(resources.ModelResource):
    class Meta:
        model = Source
        exclude = ('created_at',)


@admin.register(Source)
class SourceAdmin(ImportExportModelAdmin):
    list_display = ['url', 'country_code', 'country', 'confident', 'last_status_code', 'last_checked', 'failing_since', 'created_at']
    list_filter  = ['country_code', 'last_status_code', 'created_at']
    search_fields = ['url', 'country', 'country_code']
    resource_class = SourceResource


class BannedWordResource(resources.ModelResource):
    class Meta:
        model = BannedWord
        exclude = ('created_at',)


@admin.register(BannedWord)
class BannedWordAdmin(ImportExportModelAdmin):
    list_display = ['name', 'created_at']
    list_filter = ['created_at']
    search_fields = ['name']
    resource_class = BannedWordResource


@admin.register(MonitoredKeyword)
class MonitoredKeywordAdmin(admin.ModelAdmin):
    list_display = ['name', 'level', 'occurrences', 'last_seen', 'created_at']
    list_filter = ['level', 'created_at']
    search_fields = ['name']
    readonly_fields = ['occurrences', 'last_seen', 'created_at']


@admin.register(PostUrl)
class PostUrlAdmin(admin.ModelAdmin):
    """The articles collected for the trending words."""
    list_display = ['url', 'created_at']
    list_filter = ['created_at']
    search_fields = ['url']


@admin.register(Summary)
class SummaryAdmin(admin.ModelAdmin):
    list_display = ('type', 'keywords', 'ai_model', 'created_at')
    list_filter = ('type', 'ai_model', 'created_at')
    search_fields = ('keywords', 'summary_text')
    readonly_fields = ('created_at', 'updated_at')


class TrendyWordResource(resources.ModelResource):
    class Meta:
        model = TrendyWord
        exclude = ('posturls',)


@admin.register(TrendyWord)
class TrendyWordAdmin(ExportMixin, admin.ModelAdmin):
    list_display = ('name', 'occurrences', 'score', 'created_at', 'has_summary')
    list_filter = ['created_at']
    search_fields = ['name']
    resource_class = TrendyWordResource
    readonly_fields = ('summary_preview',)

    def has_add_permission(self, request):
        return False

    def has_summary(self, obj):
        """Check if TrendyWord has an associated summary"""
        return Summary.objects.filter(
            type='trendy_word_summary',
            keywords=obj.name
        ).exists()
    has_summary.boolean = True
    has_summary.short_description = 'Summary'

    def summary_preview(self, obj):
        """Display the associated summary in read-only field (plain text, no design)"""
        summary = Summary.objects.filter(
            type='trendy_word_summary',
            keywords=obj.name
        ).first()
        if summary:
            return summary.summary_text
        return "-"
    summary_preview.short_description = 'Associated Summary'

    fieldsets = (
        ('Word Information', {
            'fields': ('name', 'occurrences', 'score', 'created_at')
        }),
        ('Associated Data', {
            'fields': ('posturls', 'summary_preview')
        }),
    )

    def make_delete_blocklist(self, request, queryset):
        rows_updated = 0
        for trendy_word in queryset:
            BannedWord.objects.create(name=trendy_word.name)
            rows_updated += 1
        super(TrendyWordAdmin, self).delete_queryset(request, queryset)

        if rows_updated == 1:
            message_bit = "1 trendy word was"
        else:
            message_bit = "%s trendy words were" % rows_updated
        self.message_user(request, "%s successfully Deleted & Blocklisted." % message_bit)

    make_delete_blocklist.short_description = "Delete & Blocklist selected trendy words"

    actions = [make_delete_blocklist]

    def get_actions(self, request):
        actions = super(TrendyWordAdmin, self).get_actions(request)
        if 'delete_selected' in actions:
            del actions['delete_selected']
        return actions


@admin.register(Subscriber)
class SubscriberAdmin(admin.ModelAdmin):
    list_display = (
        'user_rec', 'created_at', 'email',
        'notify_trendy_words', 'notify_monitored_keywords',
        'notify_weekly_summary', 'notify_breaking_news'
    )
    list_filter = (
        'email',
        'notify_trendy_words', 'notify_monitored_keywords',
        'notify_weekly_summary', 'notify_breaking_news'
    )
    search_fields = ('user_rec__username',)
    fieldsets = (
        (None, { 
            'fields': ('user_rec', 'created_at')
        }),
        ('E-mail', {
            'fields': ('email',),
            'description': "Tick to send this subscriber the notifications by e-mail. Slack, Citadel and TheHive are set once for the whole instance under Connectors > Notifications."
        }),
        ('Subscription Types', {
            'fields': (
                'notify_trendy_words', 'notify_monitored_keywords',
                'notify_weekly_summary', 'notify_breaking_news'
            ),
            'description': "Choose which kinds of e-mail this subscriber receives. Slack, Citadel and TheHive ignore these boxes (see Connectors > Notifications)."
        }),
    )


@admin.register(KeywordHit)
class KeywordHitAdmin(admin.ModelAdmin):
    list_display = ['id', 'keyword', 'title', 'hit_at', 'is_archived']
    list_filter = ('is_archived', 'keyword', 'hit_at')
    search_fields = ['title', 'url']


@admin.register(WatcherConfiguration)
class WatcherConfigurationAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not WatcherConfiguration.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False
