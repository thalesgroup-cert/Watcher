"""
Watcher watching itself: jobs that are late or keep failing, connectors that keep failing, an AI that does not answer.

A problem is one PendingAction of type `health_issue` (so it shows in the bell), found again by `metadata['key']`:
opened once, refreshed at every check, resolved after GREEN_TO_RESOLVE green checks, and repeated every REMIND_AFTER while
it lasts. What is new, still open and recovered in one check goes out as one message; a problem about a connector is never
sent through that connector.
"""
import logging
from collections import namedtuple
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from . import job_log

logger = logging.getLogger('watcher.common')

TYPE_ID = 'watcher_health'
ACTION = 'health_issue'
LATE_FACTOR = 2  # a job is late after this many of its periods, plus the margin
LATE_MARGIN = timedelta(minutes=10)
FAIL_STREAK = 3  # failed runs or failed deliveries in a row
GREEN_TO_RESOLVE = 2
RED_TO_OPEN = 2  # red checks in a row before a problem is opened: a blip is not a problem
REMIND_AFTER = timedelta(hours=24)
EVENT_WINDOW = timedelta(hours=24)  # a connector whose last events are older than this is not reported
STARTED = timezone.now()  # a restart is not a late job: the clock of a job starts here at the earliest
CERTSTREAM_START_GRACE = timedelta(minutes=65)  # the listener starts at the next full hour after a restart
CERTSTREAM_SILENCE = timedelta(minutes=15)  # the stream sends many certificates a second: this long without one is a break
RSS_SILENCE = timedelta(hours=24)  # no new article from any source
RDAP_JOBS = (('common.update_legitimate_domains_rdap_data', 'RDAP of the legitimate domains'),
             ('site_monitoring.update_site_monitoring_rdap_data', 'RDAP of the monitored sites'))
DANGLING_JOB = 'dns_finder.recheck_dangling_subdomains'

_red = {}  # {key: red checks in a row} of the problems not open yet; one web process, so kept in memory

Problem = namedtuple('Problem', 'key kind title detail connector', defaults=(None,))

# The connector each channel goes through (the e-mail goes through SMTP)
_CONNECTOR_OF = {'slack': 'slack', 'citadel': 'citadel', 'email': 'smtp'}


def _human(delta):
    minutes = int(delta.total_seconds() // 60)
    if minutes < 120:
        return f"{minutes} min"
    return f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"


def _period(trigger, now):
    """Time between two runs of a trigger, None when it cannot be told."""
    interval = getattr(trigger, 'interval', None)
    if isinstance(interval, timedelta):
        return interval
    try:
        now = now.astimezone(trigger.timezone)
        first = trigger.get_next_fire_time(None, now)
        second = trigger.get_next_fire_time(first, first + timedelta(seconds=1)) if first else None
        return second - first if second else None
    except Exception:
        return None


def check_jobs(now):
    from common.models import JobRun
    problems, running = [], job_log.running_jobs()
    for job in job_log.scheduled_jobs():
        label = getattr(job.func, 'job_label', None)
        if label is None:  # not tracked: nothing to measure
            continue
        key = job_log.job_key(job.func)
        runs = list(JobRun.objects.filter(job=key).order_by('-started_at', '-id')[:FAIL_STREAK])
        if len(runs) == FAIL_STREAK and all(run.failed for run in runs):
            problems.append(Problem(f'job_failing:{key}', 'job_failing', f"{label} keeps failing",
                                    f"Its last {FAIL_STREAK} runs stopped on an error: {runs[0].error or 'no detail'}"))
        period = _period(job.trigger, now)
        if period is None or key in running:
            continue
        # A run is kept when it ends: a long run must count from its end, or a job slower than its interval looks late
        reference = max(runs[0].started_at + timedelta(seconds=runs[0].duration or 0), STARTED) if runs else STARTED
        if now - reference > LATE_FACTOR * period + LATE_MARGIN:
            problems.append(Problem(f'job_late:{key}', 'job_late', f"{label} is late",
                                    f"No run for {_human(now - reference)}; it should run every {_human(period)}."))
    return problems


def _failed(event):
    # A notification "skipped" (a TheHive case exists, channel cooling down) or "not configured" is not a failure
    return not event.ok and (event.kind != 'notification' or event.message.startswith('failed'))


def _connector_name(connector_id):
    from connectors.core import get_connector_by_id
    try:
        return get_connector_by_id(connector_id)['name']
    except Exception:
        return connector_id


def check_connectors(now):
    from connectors.core import is_paused
    from connectors.models import ConnectorEvent
    since = now - EVENT_WINDOW
    problems = []
    for connector_id in sorted(set(ConnectorEvent.objects.filter(created_at__gte=since).values_list('connector_id', flat=True))):
        events = list(ConnectorEvent.objects.filter(connector_id=connector_id, kind__in=('notification', 'health', 'ai'))
                      .order_by('-created_at', '-id')[:FAIL_STREAK])
        if len(events) < FAIL_STREAK or events[0].created_at < since or not all(_failed(e) for e in events):
            continue
        if is_paused(connector_id):
            continue
        problems.append(Problem(f'connector_failing:{connector_id}', 'connector_failing',
                                f"{_connector_name(connector_id)} keeps failing",
                                f"Its last {FAIL_STREAK} calls failed: {events[0].message or 'no detail'}", connector=connector_id))
    return problems


def check_ai(now):
    from connectors.models import ConnectorEvent
    events = list(ConnectorEvent.objects.filter(kind='ai').order_by('-created_at', '-id')[:FAIL_STREAK])
    if len(events) == FAIL_STREAK and events[0].created_at >= now - EVENT_WINDOW and not any(e.ok for e in events):
        return [Problem('ai_unavailable', 'ai_unavailable', "No AI answers",
                        f"The last {FAIL_STREAK} AI calls failed on every connector tried: {events[0].message or 'no detail'}")]
    return []


def check_certstream(now):
    """The CertStream listener has received no certificate for 15 minutes (a paused connector is not a problem)."""
    from connectors.core import is_paused
    from dns_finder import certstream_client
    if is_paused('certstream'):
        return []
    last = certstream_client.last_certificate_at
    reference = last if last and last >= STARTED else STARTED + CERTSTREAM_START_GRACE
    if now - reference > CERTSTREAM_SILENCE:
        return [Problem('certstream_silent', 'certstream_silent', "CertStream sends nothing",
                        f"No certificate received for {_human(now - reference)}: the suspicious-domain watch by certificates is blind.")]
    return []


def _last_runs(key):
    from common.models import JobRun
    return list(JobRun.objects.filter(job=key).order_by('-started_at', '-id')[:FAIL_STREAK])


def check_rdap(now):
    """The last runs of a RDAP lookup job got no answer at all: every lookup ended in an error."""
    problems = []
    for key, label in RDAP_JOBS:
        runs = _last_runs(key)
        if len(runs) == FAIL_STREAK and all((r.counts or {}).get('errors', 0) > 0 and not (r.counts or {}).get('via_rdap', 0) for r in runs):
            problems.append(Problem(f'rdap_failing:{key}', 'rdap_failing', f"{label} gets no answer",
                                    f"In its last {FAIL_STREAK} runs every lookup failed: expiry dates and registrars are not updated."))
    return problems


def check_rss(now):
    """No new article for a day while sources exist: every feed is failing, or the collection is stuck."""
    from threats_watcher.models import PostUrl, Source
    total = Source.objects.count()
    if not total:
        return []
    newest = PostUrl.objects.order_by('-created_at').values_list('created_at', flat=True).first()
    reference = max(newest, STARTED) if newest else STARTED
    if now - reference <= RSS_SILENCE:
        return []
    failing = Source.objects.filter(failing_since__isnull=False).count()
    return [Problem('rss_stalled', 'rss_stalled', "No new article",
                    f"None for {_human(now - reference)}; {failing} of {total} sources are failing.")]


def check_dangling(now):
    """The Dangling DNS re-check stops on its time budget three runs in a row, without catching up."""
    runs = _last_runs(DANGLING_JOB)
    left = [(r.counts or {}).get('left_for_next_run', 0) for r in runs]
    if len(runs) == FAIL_STREAK and all(n > 0 for n in left) and left[0] >= left[-1]:
        return [Problem('dangling_backlog', 'dangling_backlog', "Dangling DNS re-check does not catch up",
                        f"{left[0]} alerts are still left after its time budget, for {FAIL_STREAK} runs in a row: raise DANGLING_RECHECK_MAX_MINUTES.")]
    return []


CHECKS = (('jobs', check_jobs), ('connectors', check_connectors), ('ai', check_ai), ('certstream', check_certstream),
          ('rdap', check_rdap), ('rss', check_rss), ('dangling', check_dangling))


def collect(now):
    """({key: Problem}, the kinds of problem whose check ran). A check that breaks reports nothing and resolves nothing."""
    problems, ran = {}, set()
    for name, check in CHECKS:
        try:
            for problem in check(now):
                problems[problem.key] = problem
            ran.add(name)
        except Exception as exc:
            logger.error("Health check '%s' failed: %s", name, exc)
            job_log.job_count('check_errors')
    return problems, ran


_CHECK_OF_KIND = {'job_late': 'jobs', 'job_failing': 'jobs', 'connector_failing': 'connectors', 'ai_unavailable': 'ai',
                  'certstream_silent': 'certstream', 'rdap_failing': 'rdap', 'rss_stalled': 'rss', 'dangling_backlog': 'dangling'}


def _parse(value):
    from django.utils.dateparse import parse_datetime
    return parse_datetime(value) if value else None


def _acknowledged(key, now):
    from common.models import PendingAction
    recent = PendingAction.objects.filter(action_type=ACTION, status='approved', resolved_by__isnull=False,
                                          resolved_at__gte=now - REMIND_AFTER)
    return any(pa.metadata.get('key') == key for pa in recent)


def reconcile(problems, ran, now):
    """Update the problems kept; returns (new, reminded, recovered) as lists of {'title', 'detail', 'connector'}."""
    from common.models import PendingAction
    pending = {pa.metadata.get('key'): pa for pa in PendingAction.objects.filter(action_type=ACTION, status='pending')}
    new, reminded, recovered = [], [], []
    stamp = now.isoformat()
    for key, problem in problems.items():
        item = {'title': problem.title, 'detail': problem.detail, 'connector': problem.connector}
        pa = pending.pop(key, None)
        if pa is None:
            if _acknowledged(key, now):
                continue
            _red[key] = _red.get(key, 0) + 1
            if _red[key] < RED_TO_OPEN:
                continue
            _red.pop(key)
            PendingAction.objects.create(
                action_type=ACTION, title=problem.title, description=problem.detail,
                metadata={'key': key, 'kind': problem.kind, 'connector': problem.connector, 'detail': problem.detail,
                          'opened_at': stamp, 'last_seen': stamp, 'notified_at': stamp, 'ok_streak': 0})
            new.append(item)
            continue
        meta = {**pa.metadata, 'detail': problem.detail, 'last_seen': stamp, 'ok_streak': 0}
        notified = _parse(meta.get('notified_at'))
        if notified is None or now - notified >= REMIND_AFTER:
            meta['notified_at'] = stamp
            reminded.append(item)
        pa.title, pa.description, pa.metadata = problem.title, problem.detail, meta
        pa.save(update_fields=['title', 'description', 'metadata'])
    for key in [k for k in _red if k not in problems and _CHECK_OF_KIND.get(k.split(':')[0]) in ran]:
        del _red[key]
    for key, pa in pending.items():
        if _CHECK_OF_KIND.get(pa.metadata.get('kind')) not in ran:
            continue
        streak = pa.metadata.get('ok_streak', 0) + 1
        pa.metadata = {**pa.metadata, 'ok_streak': streak}
        if streak >= GREEN_TO_RESOLVE:
            pa.status, pa.resolved_at = 'approved', now
            pa.save(update_fields=['metadata', 'status', 'resolved_at'])
            recovered.append({'title': pa.title, 'detail': '', 'connector': None})
        else:
            pa.save(update_fields=['metadata'])
    return new, reminded, recovered


def _headline(new, reminded, recovered):
    parts = [f"{len(new)} new" if new else '', f"{len(reminded)} still open" if reminded else '',
             f"{len(recovered)} recovered" if recovered else '']
    return "Watcher health: " + ", ".join(p for p in parts if p)


def _recipients():
    users = get_user_model().objects.filter(is_superuser=True, is_active=True).exclude(email='').select_related('profile')
    return [u.email for u in users if getattr(getattr(u, 'profile', None), 'preferences', {}).get('health', {}).get('email')]


def notify(new, reminded, recovered):
    """One message for the check, per channel switched on. True when something went out."""
    from common.core import _deliver
    from common.mail_template.health_template import get_health_template
    from common.utils.job_log import note_channel
    from common.utils.send_citadel_messages import send_citadel_message
    from common.utils.send_email_notifications import send_email_notifications
    from common.utils.send_slack_messages import send_slack_message
    from connectors.core import get_citadel_config, get_slack_config
    from connectors.notifications import email_subject, is_enabled, render_message

    sent = []
    base = settings.WATCHER_URL.rstrip('/')
    for channel in ('slack', 'citadel', 'email'):
        # A problem about the connector of this channel does not travel through it
        mine = [i for i in new + reminded if i['connector'] != _CONNECTOR_OF[channel]]
        # Reminders of what is still open sit with the rest, so each part goes through the same filter
        n_new = [i for i in new if i in mine]
        n_old = [i for i in reminded if i in mine]
        if not (n_new or n_old or recovered):
            continue
        ctx = {'headline': _headline(n_new, n_old, recovered), 'details_url': f"{base}/#/connectors?tab=jobs",
               'object_url': f"{base}/#/connectors?tab=jobs", 'new': n_new, 'still': n_old, 'recovered': recovered}
        try:
            if not is_enabled(TYPE_ID, channel):
                continue
            if channel == 'slack':
                def send():
                    send_slack_message(render_message(TYPE_ID, 'slack', ctx), get_slack_config()['channel'], app_name=TYPE_ID)
            elif channel == 'citadel':
                def send():
                    body = render_message(TYPE_ID, 'citadel', ctx)
                    send_citadel_message(content={'msgtype': 'm.text', 'body': body, 'format': 'org.matrix.custom.html',
                                                  'formatted_body': body}, room_id=get_citadel_config()['room_id'], app_name=TYPE_ID)
            else:
                def send():
                    recipients = _recipients()
                    if not recipients:
                        note_channel('no recipients')
                        return
                    send_email_notifications(email_subject(TYPE_ID, ctx), get_health_template(ctx), recipients, app_name=TYPE_ID)
            _deliver(TYPE_ID, channel, 'common', send)
            sent.append(channel)
        except Exception as exc:
            logger.error("Health notification on %s failed: %s", channel, exc)
    return bool(sent)


@job_log.logged_job("Health check", logger)
def run_health_checks(now=None):
    now = now or timezone.now()
    problems, ran = collect(now)
    new, reminded, recovered = reconcile(problems, ran, now)
    job_log.job_count('problems_open', len(problems))
    job_log.job_count('opened', len(new))
    job_log.job_count('reminded', len(reminded))
    job_log.job_count('recovered', len(recovered))
    if new or reminded or recovered:
        notify(new, reminded, recovered)
