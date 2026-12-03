import csv
import logging
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand

from threats_watcher.models import BannedWord, Source

logger = logging.getLogger('watcher')

DATAS = Path(settings.BASE_DIR) / 'threats_watcher' / 'datas'

# The modules the analysts work in. Accounts, connectors and the Django internals (auth, admin, sessions, knox) are for the administrators.
MONITORING_APPS = ('common', 'cyber_watch', 'data_leak', 'dns_finder', 'site_monitoring', 'threats_watcher')
KEPT_FROM_ANALYSTS = ('accounts', 'admin', 'auth', 'connectors', 'contenttypes', 'knox', 'sessions')
READ_ONLY_GROUP = 'Analysts Read Only Group'
ANALYSTS_GROUP = 'Analysts Group'


def analyst_permissions():
    """(read only, full): every permission of the monitoring modules, or only the "view" ones; both read the history of the changes."""
    monitoring = Permission.objects.filter(content_type__app_label__in=MONITORING_APPS)
    history = Permission.objects.filter(content_type__app_label='timeline', codename='view_timelineevent')
    return list(monitoring.filter(codename__startswith='view_') | history), list(monitoring | history)


def sync_group(name, permissions):
    """
    Create the group, or bring an existing one up to date: the permissions of the modules added since are given, and the ones of
    the administrators' modules (older versions gave them) are taken away. What was added in the monitoring modules is kept.
    """
    group, created = Group.objects.get_or_create(name=name)
    group.permissions.add(*permissions)
    group.permissions.remove(*group.permissions.filter(content_type__app_label__in=KEPT_FROM_ANALYSTS))
    logger.info(f"User group {name}: {'created' if created else 'updated'}, {group.permissions.count()} permissions.")


class Command(BaseCommand):
    help = 'Populate the database with a default blocklist, the RSS sources, and the two analyst user groups (run again after an update).'

    @staticmethod
    def _init_db():
        with open(DATAS / 'banned_words.csv') as csvfile:
            for row in csv.DictReader(csvfile):
                BannedWord.objects.get_or_create(name=row['name'])
        logger.info("Updated Blocklist.")

        with open(DATAS / 'sources.csv', newline='', encoding='utf-8') as csvfile:
            for row in csv.DictReader(csvfile, delimiter=';'):
                defaults = {'confident': int(row['confident']) if row['confident'].isdigit() else 1}
                for field in ('country', 'country_code'):
                    if row.get(field, '').strip():
                        defaults[field] = row[field].strip()
                Source.objects.update_or_create(url=row['url'].strip(), defaults=defaults)
        logger.info("Updated RSS Sources.")

        read_only, full = analyst_permissions()
        sync_group(READ_ONLY_GROUP, read_only)
        sync_group(ANALYSTS_GROUP, full)

    def handle(self, *args, **options):
        self._init_db()
