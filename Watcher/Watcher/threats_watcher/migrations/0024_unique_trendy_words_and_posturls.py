"""A trendy word and an article URL exist once: the copies made by two runs that met are merged, then the database refuses new ones."""
import hashlib
import logging

from django.db import migrations, models
from django.db.models import Count

logger = logging.getLogger('watcher.threats_watcher')


def _hash_posturls(PostUrl):
    batch = []
    for post in PostUrl.objects.only('id', 'url').order_by('id').iterator(chunk_size=2000):
        post.url_hash = hashlib.sha256(post.url.encode('utf-8')).hexdigest()
        batch.append(post)
        if len(batch) == 1000:
            PostUrl.objects.bulk_update(batch, ['url_hash'])
            batch = []
    if batch:
        PostUrl.objects.bulk_update(batch, ['url_hash'])


def _merge_posturls(apps):
    """One row per URL: the oldest stays, and the words and keywords that pointed to a copy point to it."""
    PostUrl = apps.get_model('threats_watcher', 'PostUrl')
    links = [apps.get_model('threats_watcher', name).posturls.through for name in ('TrendyWord', 'MonitoredKeyword')]
    merged = 0
    for row in PostUrl.objects.values('url_hash').annotate(n=Count('id')).filter(n__gt=1):
        copies = list(PostUrl.objects.filter(url_hash=row['url_hash']).order_by('id'))
        keep, extra = copies[0], copies[1:]
        keep.created_at = min(c.created_at for c in copies)
        keep.save(update_fields=['created_at'])
        for through in links:
            owner = [f.name for f in through._meta.fields if f.name not in ('id', 'posturl')][0]
            for copy in extra:
                for owner_id in through.objects.filter(posturl_id=copy.id).values_list(f'{owner}_id', flat=True):
                    through.objects.get_or_create(**{f'{owner}_id': owner_id, 'posturl_id': keep.id})
                through.objects.filter(posturl_id=copy.id).delete()
        PostUrl.objects.filter(id__in=[c.id for c in extra]).delete()
        merged += len(extra)
    return merged


def _merge_words(apps):
    """One row per word: the oldest stays with the highest count and score, and the articles of all the copies."""
    TrendyWord = apps.get_model('threats_watcher', 'TrendyWord')
    merged = 0
    for row in TrendyWord.objects.values('name').annotate(n=Count('id')).filter(n__gt=1):
        copies = list(TrendyWord.objects.filter(name=row['name']).order_by('created_at', 'id'))
        keep, extra = copies[0], copies[1:]
        keep.occurrences = max(c.occurrences for c in copies)
        keep.score = max(c.score for c in copies)
        keep.save(update_fields=['occurrences', 'score'])
        for copy in extra:
            keep.posturls.add(*copy.posturls.all())
        TrendyWord.objects.filter(id__in=[c.id for c in extra]).delete()
        merged += len(extra)
    return merged


def merge_duplicates(apps, schema_editor):
    _hash_posturls(apps.get_model('threats_watcher', 'PostUrl'))
    urls = _merge_posturls(apps)
    words = _merge_words(apps)
    logger.info(f"Duplicates merged: {words} trendy word(s), {urls} article URL(s).")


class Migration(migrations.Migration):

    dependencies = [
        ('threats_watcher', '0023_keyword_rules_and_source_health'),
    ]

    operations = [
        migrations.AddField(
            model_name='posturl',
            name='url_hash',
            field=models.CharField(editable=False, max_length=64, null=True),
        ),
        migrations.RunPython(merge_duplicates, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='posturl',
            name='url_hash',
            field=models.CharField(editable=False, max_length=64, unique=True),
        ),
        migrations.AlterField(
            model_name='trendyword',
            name='name',
            field=models.CharField(max_length=100, unique=True),
        ),
    ]
