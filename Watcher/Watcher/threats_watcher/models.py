# -*- coding: utf-8 -*-
from __future__ import unicode_literals
from django.db import models
from django.db.models.signals import pre_delete, post_save
from django.dispatch import receiver
from django.utils import timezone
from datetime import timedelta
from django.contrib.auth.models import User
from django.contrib.contenttypes.fields import GenericRelation
import hashlib
import logging

class Source(models.Model):
    """
    Stores Source RSS Feed Url which will be used to find new words tendencies in **threats_watcher/apps.py** Algorithms.
    """
    url = models.URLField(max_length=750, unique=True)
    confident = models.IntegerField(default=1)
    country = models.CharField(
        max_length=100,
        blank=True,
        help_text="Country this RSS source primarily covers (e.g. 'France', 'United States')"
    )
    country_code = models.CharField(
        max_length=2,
        blank=True,
        help_text="ISO 3166-1 alpha-2 country code (e.g. 'FR', 'US')"
    )
    last_status_code = models.IntegerField(
        null=True, blank=True,
        help_text="HTTP status code returned during the last fetch attempt (e.g. 200, 404, SSL error → 0)"
    )
    last_checked = models.DateTimeField(
        null=True, blank=True,
        help_text="Timestamp of the last fetch attempt"
    )
    failing_since = models.DateTimeField(
        null=True, blank=True,
        help_text="First error of the current series of errors (empty when the last answer was good)"
    )
    created_at = models.DateTimeField(default=timezone.now)
    timeline_events = GenericRelation('timeline.TimelineEvent', related_query_name='source')

    def __str__(self):
        return self.url


class PostUrlQuerySet(models.QuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for obj in objs:
            obj.url_hash = PostUrl.hash_of(obj.url)
        return super().bulk_create(objs, *args, **kwargs)


class PostUrl(models.Model):
    """
    Stores Post Urls which came from the RSS Feeds.
    Related to severals :model:`threats_watcher.TrendyWord`.
    """
    url = models.URLField(max_length=1000, default="")
    # A URL is too long for a unique index: its SHA-256 identifies it
    url_hash = models.CharField(max_length=64, unique=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now)

    objects = PostUrlQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def hash_of(url):
        return hashlib.sha256(url.encode('utf-8')).hexdigest()

    def save(self, *args, **kwargs):
        self.url_hash = self.hash_of(self.url)
        super().save(*args, **kwargs)

    @classmethod
    def for_url(cls, url, created_at=None):
        """
        The PostUrl of a URL, created when it is new: two jobs that meet on the same URL end up with the same row.

        :param url: The article URL (Str).
        :param created_at: The publication date, when known (datetime or None).
        :return: The PostUrl, and whether it was created now.
        :rtype: tuple
        """
        defaults = {'url': url}
        if created_at:
            defaults['created_at'] = created_at
        return cls.objects.get_or_create(url_hash=cls.hash_of(url), defaults=defaults)

    def __str__(self):
        return self.url


class TrendyWord(models.Model):
    """
    Stores a word which came from the results from **threats_watcher/apps.py** Algorithms.
    Related to severals :model:`threats_watcher.PostUrl`.
    """
    name = models.CharField(max_length=100, unique=True)
    occurrences = models.IntegerField(default=1,
                                      help_text="Incremented by one when the same word is found in another post from RSS Feeds.")
    score = models.FloatField(default=0, help_text="Average confidence score from source (1=100%, 2=50%, 3=20%)")
    posturls = models.ManyToManyField(PostUrl)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name


@receiver(pre_delete, sender=TrendyWord)
def cascade_delete_branch(sender, instance, **kwargs):
    """
    Delete unused :model:`threats_watcher.PostUrl` when a :model:`threats_watcher.TrendyWord` is deleted.
    Also delete related Summary objects and verify if posts are referenced by other TrendyWords.
    """
    # Delete related summaries first
    Summary.objects.filter(
        type='trendy_word_summary',
        keywords=instance.name
    ).delete()
    
    # Delete unused PostUrls
    for posturl in instance.posturls.all():
        # If posturl is associated to 1 or 0 trendyword, we can remove it
        if TrendyWord.objects.filter(posturls=posturl).count() <= 1:
            posturl.delete()


class BannedWord(models.Model):
    """
    Stores a word which will be banned from the :model:`threats_watcher.TrendyWord` results.
    """
    name = models.CharField(max_length=100, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    timeline_events = GenericRelation('timeline.TimelineEvent', related_query_name='bannedword')

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = 'block word'
        verbose_name_plural = 'Blocklist'


class Summary(models.Model):
    """
    Stores summaries for both weekly digests and breaking news alerts.
    """
    TYPE_CHOICES = (
        ('weekly_summary', 'Weekly Summary'),
        ('breaking_news', 'Breaking News'),
        ('trendy_word_summary', 'Trendy Word Summary'),
    )
    
    type = models.CharField(max_length=30, choices=TYPE_CHOICES, default='weekly_summary')
    keywords = models.CharField(max_length=500, blank=True)
    summary_text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    ai_model = models.CharField(max_length=100, null=True, blank=True, default="Unknown")
    
    class Meta:
        verbose_name_plural = 'Summaries'
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.get_type_display()} - {self.created_at.strftime('%Y-%m-%d %H:%M')}"

    @classmethod
    def older_than(cls, days):
        """
        The summaries written more than `days` days ago, except the latest one of each kind (the type and the words it is
        about): what is read on the Overview and in Threats Watcher never disappears, however long the module has been quiet.
        """
        newest = {}
        for pk, kind, keywords in cls.objects.order_by('created_at', 'pk').values_list('pk', 'type', 'keywords'):
            newest[(kind, keywords)] = pk
        cutoff = timezone.now() - timedelta(days=days)
        return cls.objects.filter(created_at__lt=cutoff).exclude(pk__in=newest.values())


@receiver(post_save, sender=TrendyWord)
def auto_generate_trendy_word_summary(sender, instance, created, **kwargs):
    """
    Auto-generate an AI summary when a TrendyWord is created or updated.
    """
    from .summary_manager import generate_trendy_word_summary

    logger = logging.getLogger('watcher.threats_watcher')

    # Check for an existing summary for this keyword
    existing_summary = Summary.objects.filter(
        type='trendy_word_summary',
        keywords=instance.name
    ).first()

    should_generate = False

    if created and instance.occurrences >= 3:
        should_generate = True
        logger.info(f"New TrendyWord '{instance.name}' created with {instance.occurrences} occurrences - generating summary")
    elif not created and instance.posturls.count() >= 5 and not existing_summary:
        should_generate = True
        logger.info(f"TrendyWord '{instance.name}' updated with {instance.posturls.count()} posts - generating summary")

    if should_generate:
        try:
            generate_trendy_word_summary(instance.id)
        except Exception as e:
            logger.error(f"Failed to auto-generate summary for '{instance.name}': {e}", exc_info=True)


class MonitoredKeyword(models.Model):
    """
    Stores keywords manually defined by users to monitor in RSS feeds.
    Level escalates automatically based on occurrence count.
    """
    LEVEL_CHOICES = [
        ('warm',      'Warm'),
        ('hot',       'Hot'),
        ('super_hot', 'Super Hot'),
    ]
    LEVEL_THRESHOLDS = {
        'warm': 1, 'hot': 3, 'super_hot': 10
    }

    name        = models.CharField(max_length=150, unique=True)
    level       = models.CharField(max_length=20, choices=LEVEL_CHOICES, default='warm',
                                   help_text="Auto-computed from occurrence count, can be overridden")
    threshold   = models.IntegerField(default=1,
                                      help_text="Number of RSS occurrences needed to escalate to next level")
    last_seen   = models.DateTimeField(null=True, blank=True)
    occurrences = models.IntegerField(default=0)
    posturls    = models.ManyToManyField(PostUrl, blank=True,
                                         help_text="RSS article URLs where this keyword was detected")
    created_at  = models.DateTimeField(default=timezone.now)
    # A keyword is the word in `name`. Written as a rule, `name` is only its label and the words below decide: an
    # article must contain ALL of `all_of` (logical AND) and, when given, one of `any_of`, and none of `exceptions`.
    all_of = models.JSONField(default=list, blank=True, help_text="Rule: words that must ALL be in the article")
    any_of = models.JSONField(default=list, blank=True, help_text="Rule: when given, at least one of these must be in the article too")
    exceptions = models.JSONField(default=list, blank=True, help_text="Words whose presence cancels a match")
    whole_words = models.BooleanField(default=False, help_text="Match whole words only ('apt' does not match 'adapt')")
    is_active = models.BooleanField(default=True)
    timeline_events = GenericRelation('timeline.TimelineEvent', related_query_name='monitoredkeyword')

    class Meta:
        ordering = ['-occurrences', 'name']

    def __str__(self):
        return f"{self.name} ({self.level})"

    @property
    def is_rule(self):
        """Written as a rule (several words), not as a single word."""
        return bool(self.all_of or self.any_of)

    @staticmethod
    def _clean_words(words):
        """Strip each word, drop the empty ones and the duplicates (case ignored)."""
        seen, result = set(), []
        for word in words if isinstance(words, list) else []:
            word = str(word).strip()
            if word and word.lower() not in seen:
                seen.add(word.lower())
                result.append(word)
        return result

    def save(self, *args, **kwargs):
        self.all_of = self._clean_words(self.all_of)
        self.any_of = self._clean_words(self.any_of)
        self.exceptions = self._clean_words(self.exceptions)
        super().save(*args, **kwargs)

    def update_level(self):
        """Auto-escalate level based on occurrence count."""
        if self.occurrences >= 10:
            self.level = 'super_hot'
        elif self.occurrences >= 3:
            self.level = 'hot'
        else:
            self.level = 'warm'


class Subscriber(models.Model):
    """
    List of the alert subscriber(s).
    """
    user_rec = models.ForeignKey(User, on_delete=models.CASCADE, related_name='threats_watcher')
    created_at = models.DateTimeField(default=timezone.now)

    email = models.BooleanField(default=False, verbose_name="E-mail")

    notify_trendy_words = models.BooleanField(default=True, verbose_name="Trendy Words")
    notify_monitored_keywords = models.BooleanField(default=True, verbose_name="Monitored Keywords")
    notify_weekly_summary = models.BooleanField(default=True, verbose_name="Weekly Summary")
    notify_breaking_news = models.BooleanField(default=True, verbose_name="Breaking News")

    class Meta:
        verbose_name_plural = 'subscribers'

    def __str__(self):
        return f'{self.user_rec.username} - {self.created_at}'


class KeywordHit(models.Model):
    """
    An article that matched a monitored keyword written as a rule (`all_of` / `any_of`), kept to be reviewed and archived.
    The text of the article is not kept.
    """
    keyword = models.ForeignKey('MonitoredKeyword', on_delete=models.CASCADE, related_name='hits')
    url = models.URLField(max_length=1000)
    # A URL is too long to be unique in MySQL: its SHA-256 is
    url_hash = models.CharField(max_length=64)
    title = models.CharField(max_length=500, blank=True, default='')
    # The words of the rule that were found, for the review
    matched = models.JSONField(default=list)
    hit_at = models.DateTimeField(default=timezone.now)
    is_archived = models.BooleanField(default=False)

    class Meta:
        ordering = ['-hit_at', '-id']
        unique_together = [['keyword', 'url_hash']]

    def __str__(self):
        return f'{self.keyword_id}: {self.title or self.url}'


class WatcherConfiguration(models.Model):
    regenerate_cooldown_minutes = models.PositiveIntegerField(
        default=15,
        verbose_name="Regeneration cooldown (minutes)",
        help_text="Time to wait before being able to use the Regenerate button."
    )

    class Meta:
        verbose_name = "Watcher Global Configuration"
        verbose_name_plural = "Watcher Global Configuration"

    def __str__(self):
        return "Global Settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_cooldown(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj.regenerate_cooldown_minutes
