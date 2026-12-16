import logging
import time
from .utils.send_slack_messages import send_slack_message
from .utils.send_citadel_messages import send_citadel_message
from .utils.send_email_notifications import send_email_notifications
from django.conf import settings
from django.utils import timezone
import re
from collections import Counter
from html import unescape
from urllib.parse import urlsplit
from site_monitoring.models import Site
from common.models import LegitimateDomain
from datetime import datetime  
from secrets import token_hex  
from .mail_template.threats_watcher_template import get_threats_watcher_template
from .mail_template.threats_watcher_weeklysummary_template import get_threats_watcher_weeklysummary_template
from .mail_template.threats_watcher_breakingnews_template import get_threats_watcher_breakingnews_template
from .mail_template.data_leak_template import get_data_leak_template
from .mail_template.data_leak_group_template import get_data_leak_group_template
from .mail_template.site_monitoring_template import get_site_monitoring_template
from .mail_template.dns_finder_template import get_dns_finder_template
from .mail_template.dns_finder_cert_transparency import get_dns_finder_cert_transparency_template
from .mail_template.dns_finder_group_template import get_dns_finder_group_template
from .mail_template.dns_finder_dangling_template import get_dns_finder_dangling_template
from .mail_template.cyber_watch_template import get_cyber_watch_template
from .utils.send_thehive_alerts import send_thehive_alert
from .utils import job_log
from .utils.text import defang_url, shorten
from .mail_template.base import dns_source
from .utils.job_log import job_count, logged_job, note_channel, report_channel, reported_notification, run_channel
from .utils import expiry_alerts, expiry_check, registration_actions
from .utils.update_thehive import (
    CASE_SKIPPED, CaseGate, search_thehive_for_ticket_id, update_existing_alert_case, create_new_alert,
    search_thehive_for_observable, find_thehive_ticket, registrable_domain,
)
from connectors.core import get_thehive_config, get_slack_config, get_citadel_config
from connectors.core import record_event
from connectors.notifications import citadel_html, digest, email_subject, find_type, is_enabled, render_message, render_per_alert, render_thehive_title, thehive_meta
import tldextract
from apscheduler.schedulers.background import BackgroundScheduler
import tzlocal
from django.db import close_old_connections
from .models import Screenshot
import requests


# Configure logger
logger = logging.getLogger('watcher.common')


def retention_days(name):
    """Days kept, from the setting called name; 0 (or nothing usable) keeps everything."""
    try:
        return max(0, int(getattr(settings, name, 0)))
    except (TypeError, ValueError):
        return 0


def purge_history(dry_run=False):
    """
    Take out the summaries and the activity journal lines older than their retention, the journal in batches (a long delete
    holds the table). The latest summary of each kind is always kept. With `dry_run` it only counts.
    Returns {'summaries': n, 'timeline': n}.
    """
    from datetime import timedelta
    from threats_watcher.models import Summary
    from timeline.models import TimelineEvent
    counts = {'summaries': 0, 'timeline': 0}
    days = retention_days('SUMMARY_RETENTION_DAYS')
    if days:
        old = Summary.older_than(days)
        counts['summaries'] = old.count() if dry_run else old.delete()[0]
    days = retention_days('TIMELINE_RETENTION_DAYS')
    if days:
        old = TimelineEvent.objects.filter(timestamp__lt=timezone.now() - timedelta(days=days))
        if dry_run:
            counts['timeline'] = old.count()
        else:
            while True:
                ids = list(old.order_by().values_list('pk', flat=True)[:1000])
                if not ids:
                    break
                counts['timeline'] += TimelineEvent.objects.filter(pk__in=ids).delete()[0]
    return counts


@logged_job("History cleanup (old summaries and activity)", logger)
def cleanup_history():
    """Scheduled job (every night): the retention of the AI summaries and of the activity journal."""
    from django.db import close_old_connections
    close_old_connections()
    counts = purge_history()
    job_count("summaries_removed", counts['summaries'])
    job_count("timeline_removed", counts['timeline'])


def start_scheduler():
    """
    Launch multiple planning tasks in background:

        - Fire Legitimate Domains RDAP every 30 minutes (the sites have theirs, in site_monitoring, every 15 minutes)
        - Fire SSL certificate check every 6 hours
        - Fire Connectors health check every Monday at 06:00
        - Check Watcher's own health (late jobs, failing connectors, AI) every 10 minutes
    """
    scheduler = BackgroundScheduler(timezone=str(tzlocal.get_localzone()))
    # Tells the Scheduled jobs page when each job runs next
    from common.utils.job_log import register_scheduler
    register_scheduler(scheduler)

    scheduler.add_job(update_legitimate_domains_rdap_data, 'cron', day_of_week='mon-sun', minute='9-59/30', id='legitimate_rdap_job',
                      max_instances=1,
                      replace_existing=True)

    scheduler.add_job(update_all_ssl_certificates, 'cron', day_of_week='mon-sun', hour='*/6', id='ssl_check_job',
                      max_instances=1,
                      replace_existing=True)

    # Every night: the old AI summaries and the old lines of the activity journal go (SUMMARY_/TIMELINE_RETENTION_DAYS)
    scheduler.add_job(cleanup_history, 'cron', hour=3, minute=50, id='history_cleanup_job',
                      max_instances=1, coalesce=True, misfire_grace_time=3600,
                      replace_existing=True)

    from site_monitoring.udrp import check_udrp_statuses
    scheduler.add_job(check_udrp_statuses, 'cron', day_of_week='mon-sun', hour='*/6', id='udrp_check_job',
                      max_instances=1,
                      replace_existing=True)

    from connectors.core import run_weekly_health_checks
    scheduler.add_job(run_weekly_health_checks, 'cron', day_of_week='mon', hour=6, minute=0, id='connectors_health_check_job',
                      max_instances=1,
                      replace_existing=True)

    from common.utils.health import run_health_checks
    scheduler.add_job(run_health_checks, 'cron', minute='*/10', id='health_check_job',
                      max_instances=1, coalesce=True, misfire_grace_time=300,
                      replace_existing=True)

    scheduler.start()


def generate_ref():
    """
    Generate unique 'sourceRef' for an alert.
    """
    ref = datetime.now().strftime("%y%m%d") + "-" + str(token_hex(3))[:5]
    return ref


# Dangling DNS verdict wording shared by every channel
DANGLING_STATUS_DETAILS = {
    'Confirmed': "Confirmed - provider error page found, or the target does not exist and can be claimed.",
    'Suspected': "Suspected - known provider, weak sign only: missing target or 404 page.",
}

_DANGLING_EXPLOITABILITY = {
    'vulnerable': "vulnerable",
    'edge_case': "edge case, a takeover needs special conditions",
    'not_vulnerable': "not vulnerable, informational only",
}


def dangling_status_detail(takeover_status, provider=None):
    """
    Return the verdict wording, with the exploitability of the provider when known.

    :param takeover_status: 'Confirmed' or 'Suspected' (Str).
    :param provider: Provider name (Str) or None.
    :rtype: str
    """
    from dns_finder.core import provider_fingerprint
    detail = DANGLING_STATUS_DETAILS[takeover_status]
    fingerprint = provider_fingerprint(provider)
    if fingerprint and fingerprint.get('exploitability') in _DANGLING_EXPLOITABILITY:
        detail += f" Exploitability: {_DANGLING_EXPLOITABILITY[fingerprint['exploitability']]}."
    return detail

def _join_records(value):
    """DNS records are stored as a list; a message or an observable shows them on one line."""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value) or None
    return value


_DOMAIN_MODULES = ('dns_finder', 'dns_finder_dangling', 'website_monitoring')
# Tags that only make sense on an alert about a domain
_DOMAIN_TAGS = ('impersonation', 'malicious domain', 'typosquatting')
_NO_VALUE = ('', 'none', 'n/a', 'unknown')
_SEVERITY_LEVELS = {'LOW': 1, 'MEDIUM': 2, 'HIGH': 3, 'CRITICAL': 4}


def _clean(value):
    """A value as text, or '' when the module had nothing to say."""
    text = '' if value is None else str(value).strip()
    return '' if text.lower() in _NO_VALUE else text


def _obs(data_type, data, message, ioc=False, tags=None):
    """
    An observable of a TheHive alert. `ioc` is for what Watcher flags as suspicious (a domain, a URL, an address);
    everything else it knows about the detection is context. `message` is the sentence shown in the list of observables.
    """
    return {"dataType": data_type, "data": data, "message": message, "ioc": ioc, "tags": tags or []}


def watcher_object_url(app_name, context_data):
    """
    Link to the object of a detection in Watcher: the page opens on it. None when it cannot be told, and the
    notification then links to the page of the module.
    """
    base = settings.WATCHER_URL.rstrip('/') + '/#/'
    try:
        if app_name == 'threats_watcher':
            kind = context_data.get('notification_type')
            return f"{base}threats_watcher" + {'weeklysummary': '?read=weekly', 'breakingnews': '?read=breaking'}.get(kind, '')
        if app_name == 'data_leak_group':
            from data_leak.models import Keyword
            keyword = Keyword.objects.filter(name=context_data.get('keyword')).first()
            return f"{base}data_leak?keyword={keyword.pk}" if keyword else None
        if app_name == 'dns_finder_group':
            asset = context_data.get('dns_monitored')
            return f"{base}dns_finder?tab=threats&asset=d:{asset.pk}" if asset else None
        if app_name == 'article_rule_hit':
            hit = context_data.get('hit')
            return f"{base}threats_watcher?tab=keywords&keyword={hit.keyword.pk}" if hit else None
        if app_name == 'page_change':
            page = context_data.get('page')
            return f"{base}website_monitoring?tab=pages&webpage={page.pk}" if page else None
        if app_name == 'legitimate_domains':
            domain = context_data.get('domain')
            return f"{base}legitimate_domains?domain={domain.pk}" if domain else None
        if app_name == 'data_leak':
            alert = context_data.get('alert')
            return f"{base}data_leak?alert={alert.pk}" if alert else None
        if app_name in ('dns_finder', 'dns_finder_dangling'):
            alert = context_data.get('alert')
            return f"{base}dns_finder?tab=threats&threat={alert.pk}" if alert else None
        if app_name == 'website_monitoring':
            site = context_data.get('site')
            change_id = (context_data.get('alert_data') or {}).get('id')
            if change_id:
                return f"{base}website_monitoring?tab=changes&change={change_id}"
            return f"{base}website_monitoring?site={site.pk}" if site else None
        if app_name == 'cyber_watch':
            from cyber_watch.models import CVEAlert, RansomwareVictim
            kind = context_data.get('notification_type')
            if kind in ('new_cve', 'cve_hit', 'cve_exploited'):
                cve = CVEAlert.objects.filter(cve_id=context_data.get('cve_id')).first()
                return f"{base}cyber_watch?tab=cves&cve={cve.pk}" if cve else None
            if kind in ('new_victim', 'victim_hit'):
                victim = RansomwareVictim.objects.filter(
                    victim_name=context_data.get('victim_name'), group__name=context_data.get('group_name')).first()
                return f"{base}cyber_watch?tab=ransomware&victim={victim.pk}" if victim else None
    except Exception as exc:
        logger.warning(f"Could not build the link to the {app_name} object: {exc}")
    return None


def _status_breakdown(alerts):
    """How many alerts of a group are in each status, the most first: "Pending 70 · Suspected 8". Empty without alerts."""
    counts = Counter(a.get_status_display() for a in alerts)
    return ' · '.join(f"{label} {n}" for label, n in counts.most_common())


def _source_breakdown(alerts, shown=3):
    """Where the alerts of a data leak group were found, the most first: "pastebin[.]com 40 · github[.]com 20 · +2 more"."""
    counts = Counter((urlsplit(a.url).hostname or 'other') for a in alerts)
    parts = [f"{defang_url(host)} {n}" for host, n in counts.most_common(shown)]
    rest = len(counts) - shown
    return ' · '.join(parts + ([f"+{rest} more"] if rest > 0 else []))


def _group_items(alerts, label, path, detail, limit=3):
    """The first alerts of a group as lines of the message: their label, linking to their page in Watcher, and a detail."""
    base = settings.WATCHER_URL.rstrip('/') + '/#/'
    return [{'label': label(a), 'url': base + path(a), 'detail': detail(a)} for a in list(alerts)[:limit]]


def watcher_word_url(word_id):
    """Link to a trendy word in Watcher (the id, not the text: a word can come back on other days). None without an id."""
    return f"{settings.WATCHER_URL.rstrip('/')}/#/threats_watcher?word={int(word_id)}" if word_id else None


# What threats_watcher.core writes for each word of a notification: a link to the word, then how often it was seen
_WORD_ITEM = re.compile(r"<a href=[\"']?([^\s\"'>]+)[\"']?>(.*?)</a>\s*:\s*<b>\s*(\d+)\s*</b>", re.DOTALL)


def trendy_words(email_words):
    """The words of a notification as {name, occurrences, url}; the link only when it leads to Watcher."""
    base = settings.WATCHER_URL.rstrip('/')
    words = []
    for raw in email_words:
        found = _WORD_ITEM.search(raw)
        if not found:
            words.append({'name': remove_html_tags(unescape(raw)), 'occurrences': '', 'url': None})
            continue
        url = found.group(1) if found.group(1).startswith(base) else None
        words.append({'name': remove_html_tags(unescape(found.group(2))), 'occurrences': found.group(3), 'url': url})
    return words


def _defang(value):
    """A domain written so that no client turns it into a link: example[.]com. None when there is none."""
    text = _clean(value)
    return text.replace('.', '[.]') if text else None


def _certificate_summary(dns_twisted):
    """The certificate of a detected domain in one line for the TheHive alert (empty without one)."""
    from dns_finder.certificate import summary
    return summary(dns_twisted.cert_info, dns_twisted.domain_name, _defang)


# The severity at a glance, in front of the title of a CVE message
_SEVERITY_DOT = {'CRITICAL': '🔴', 'HIGH': '🟠', 'MEDIUM': '🟡', 'LOW': '🟢'}


def _cve_title_parts(severity, cvss_score=None):
    """The pieces of a CVE title that exist: a severity or a score the source does not give is left out."""
    severity, cvss_score = _clean(severity), _clean(cvss_score)
    # A severity the source does not give is shown as information: every title starts with a colour
    dot = _SEVERITY_DOT.get(str(severity or '').upper(), '🔵')
    return {
        'severity_dot': f"{dot} ",
        'severity_suffix': f" ({severity})" if severity else '',
        'severity_bracket': f" [{severity}]" if severity else '',
        'severity_part': f" | Severity: {severity}" if severity else '',
        'cvss_part': f" | CVSS: {cvss_score}" if cvss_score else '',
    }


def thehive_alert_tags(app_name, context_data, base_tags):
    """
    Tags of a TheHive alert: the configured ones (the domain ones only on alerts about a domain), the module, and what
    Watcher knows about the detection.
    """
    tags = [tag for tag in base_tags if app_name in _DOMAIN_MODULES or tag.lower() not in _DOMAIN_TAGS]
    tags.append(f"module:{app_name.replace('_dangling', '')}")

    def add(prefix, value):
        value = _clean(value)
        if value:
            tags.append(f"{prefix}:{value}")

    if app_name == 'cyber_watch':
        for prefix, key in (('severity', 'severity'), ('group', 'group_name'), ('sector', 'sector'),
                            ('country', 'country'), ('rule', 'rule_name'), ('keyword', 'keyword')):
            add(prefix, context_data.get(key))
    elif app_name == 'data_leak':
        alert = context_data.get('alert')
        add('keyword', alert.keyword.name if alert and alert.keyword else None)
    elif app_name in ('dns_finder', 'dns_finder_dangling'):
        twisted = getattr(context_data.get('alert'), 'dns_twisted', None)
        if twisted is not None:
            add('fuzzer', twisted.fuzzer)
            add('keyword', twisted.keyword_monitored.name if twisted.keyword_monitored else None)
            add('corporate_domain', twisted.dns_monitored.domain_name if twisted.dns_monitored else None)
            add('provider', getattr(twisted, 'provider', None))

    unique = []
    for tag in tags:
        if tag and tag not in unique:
            unique.append(tag)
    return unique


def thehive_severity_for(app_name, context_data, default):
    """Severity of a TheHive alert (1 low to 4 critical): the notification's, raised when the detection is worse."""
    if app_name == 'cyber_watch':
        level = _SEVERITY_LEVELS.get(str(context_data.get('severity', '')).upper())
        return max(default, level) if level else default
    if app_name == 'website_monitoring':
        legitimacy = getattr(context_data.get('site'), 'legitimacy', None) or 0
        if legitimacy >= 5:
            return max(default, 3)
        if legitimacy >= 3:
            return max(default, 2)
    return default


def thehive_comment(app_name, context_data):
    """What changed, for the comment added to an alert that already exists. None when there is nothing to say."""
    if app_name != 'website_monitoring':
        return None
    site = context_data.get('site')
    alert_data = context_data.get('alert_data') or {}
    if not site:
        return None
    lines = [f"**{alert_data.get('type') or 'Change detected'}** on {site.domain_name.replace('.', '[.]')}"]
    for label, key in (('IP address', 'ip'), ('Second IP address', 'ip_second'),
                       ('Mail server address', 'mail_A_record_ip'), ('MX records', 'MX_records'),
                       ('Server', 'server_banner'), ('X-Powered-By', 'x_powered_by'), ('Registrar', 'registrar'),
                       ('Expiry date', 'expiry_date')):
        old = _clean(_join_records(alert_data.get('old_' + key)))
        new = _clean(_join_records(alert_data.get('new_' + key)))
        if old and new:
            lines.append(f"- {label}: {old} -> {new}")
        elif new:
            lines.append(f"- {label}: {new} (new)")
        elif old:
            lines.append(f"- {label}: {old} (no longer there)")
    score = _clean(alert_data.get('difference_score'))
    if score:
        lines.append(f"- Content difference score: {score}")
    return '\n'.join(lines)


def collect_observables(app_name, context_data):
    """
    Observables of a TheHive alert. Only a suspicious domain, URL or address is an indicator; the victim, group,
    sector, country or keyword of a detection are context and go in the tags of the alert instead.
    """
    observables = []

    if app_name == 'threats_watcher':
        email_words = context_data.get('email_words', [])
        for word in email_words:
            clean_word = re.sub(r'<[^>]*>', '', word)
            if re.match(r'^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', clean_word):
                observables.append(_obs("domain", clean_word, "Domain trending in the monitored sources"))
            else:
                observables.append(_obs("other", clean_word, "Word trending in the monitored sources"))

    elif app_name == 'website_monitoring':
        site = context_data.get('site')
        alert_data = context_data.get('alert_data', {})
        alert_type = alert_data.get('type')
        if site:
            domain = site.domain_name
            domain_tag = f"domain_name:{domain}"
            legitimacy = site.get_legitimacy_display() if site.legitimacy else 'legitimacy not assessed'
            observables.append(_obs("domain", domain, f"Domain under surveillance ({legitimacy})",
                                    ioc=(site.legitimacy or 0) >= 3, tags=[domain_tag]))
            # (key of the alert, type, what it is, is it an indicator)
            changes = (
                ('new_ip', 'ip', f"New IP address of {domain}", True),
                ('old_ip', 'ip', f"Previous IP address of {domain}", False),
                ('new_ip_second', 'ip', f"New second IP address of {domain}", True),
                ('old_ip_second', 'ip', f"Previous second IP address of {domain}", False),
                ('new_MX_records', 'other', f"New MX records of {domain}", False),
                ('old_MX_records', 'other', f"Previous MX records of {domain}", False),
                ('new_mail_A_record_ip', 'ip', f"New mail server address of {domain}", True),
                ('old_mail_A_record_ip', 'ip', f"Previous mail server address of {domain}", False),
            )
            for key, data_type, message, ioc in changes:
                value = _join_records(alert_data.get(key))
                if value:
                    observables.append(_obs(data_type, value, message, ioc=ioc,
                                            tags=[domain_tag, f"type:{alert_type}", f"details:{key}"]))

    elif app_name == 'data_leak':
        alert = context_data.get('alert')
        if alert:
            keyword = alert.keyword.name if alert.keyword else None
            observables.append(_obs("url", alert.url, f"Page matching the keyword '{keyword}'" if keyword
                                    else "Page matching a monitored keyword",
                                    tags=[f"keyword:{keyword}"] if keyword else []))

    elif app_name == 'dns_finder':
        alert = context_data.get('alert')
        if alert and alert.dns_twisted:
            twisted = alert.dns_twisted
            subdomain = twisted.domain_name

            extracted = tldextract.extract(subdomain)
            domain_part = extracted.domain
            suffix_part = extracted.suffix

            if domain_part and suffix_part:
                parent_domain = f"{domain_part}.{suffix_part}"

                reasons = []
                if twisted.keyword_monitored:
                    reasons.append(f"contains the corporate keyword '{twisted.keyword_monitored.name}'")
                if twisted.dns_monitored:
                    reasons.append(f"looks like {twisted.dns_monitored.domain_name}")
                if twisted.fuzzer:
                    reasons.append(f"generated by the '{twisted.fuzzer}' permutation")
                message = "Suspicious domain" + (": " + ", ".join(reasons) if reasons else "")

                subdomain_observable = _obs("domain", subdomain, message, ioc=True)
                if twisted.fuzzer:
                    subdomain_observable["tags"].append(f"fuzzer:{twisted.fuzzer}")
                if twisted.dns_monitored:
                    subdomain_observable["tags"].append(f"corporate_dns:{twisted.dns_monitored.domain_name}")
                if twisted.keyword_monitored:
                    subdomain_observable["tags"].append(f"corporate_keyword:{twisted.keyword_monitored.name}")

                subdomain_observable["tags"].append(f"parent_domain:{parent_domain}")
                subdomain_observable["tags"].append(f"subdomain:{subdomain}")

                observables.append(subdomain_observable)

                if subdomain != parent_domain:
                    observables.append(_obs("domain", parent_domain, f"Registrable domain of {subdomain}",
                                            tags=[f"parent_domain:{parent_domain}", "domain_type:parent"]))

    elif app_name == 'dns_finder_dangling':
        alert = context_data.get('alert')
        if alert and alert.dns_twisted:
            dns_twisted = alert.dns_twisted
            message = "Corporate subdomain whose CNAME points to a resource that may be claimed"
            if dns_twisted.cname_target:
                message += f" ({dns_twisted.cname_target})"
            observable = _obs("domain", dns_twisted.domain_name, message)
            if dns_twisted.provider:
                observable["tags"].append(f"provider:{dns_twisted.provider}")
            if dns_twisted.cname_target:
                observable["tags"].append(f"cname_target:{dns_twisted.cname_target}")
            if dns_twisted.dns_monitored:
                observable["tags"].append(f"corporate_dns:{dns_twisted.dns_monitored.domain_name}")
            observables.append(observable)

    elif app_name == 'cyber_watch':
        notification_type = context_data.get('notification_type', '')
        if notification_type in ('new_cve', 'cve_hit'):
            cve_id = context_data.get('cve_id', '')
            severity = context_data.get('severity', 'N/A')
            if cve_id:
                observables.append(_obs("other", cve_id, f"{cve_id} ({severity})", tags=["cve", f"severity:{severity}"]))
        elif notification_type in ('new_victim', 'victim_hit'):
            victim_name = context_data.get('victim_name', '')
            group_name = _clean(context_data.get('group_name', ''))
            if victim_name:
                message = "Ransomware victim" + (f" claimed by {group_name}" if group_name else "")
                observables.append(_obs("other", victim_name, message,
                                        tags=["ransomware-victim"] + ([f"group:{group_name}"] if group_name else [])))

    observables = [observable for observable in observables if observable['data'] is not None and observable['data'] != 'None']

    return observables


_CVE_ID = re.compile(r'CVE-\d{4}-\d{4,}', re.IGNORECASE)
MAX_LINKED_CVES = 5  # Citadel adds a URL preview for a link: a few links, not a wall of them
MAX_CLUSTER_LINES = 8


def _short(text, limit=320):
    """The start of a text, cut at the end of a sentence when there is one."""
    text = ' '.join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind('. '), cut.rfind('! '), cut.rfind('? '))
    return cut[:end + 1] if end > limit // 2 else cut.rsplit(' ', 1)[0] + '…'


def link_known_cves(text, channel):
    """Make the CVE ids of a message links to their page in Watcher: only those Watcher has, and only a few."""
    ids = list(dict.fromkeys(c.upper() for c in _CVE_ID.findall(text)))
    if not ids:
        return text
    from cyber_watch.models import CVEAlert
    from connectors.notifications.catalogue import link
    base = settings.WATCHER_URL.rstrip('/') + '/#/cyber_watch?tab=cves&cve='
    known = {c.cve_id.upper(): c.pk for c in CVEAlert.objects.filter(cve_id__in=ids)}
    linked = set()

    def one(match):
        cve = match.group().upper()
        if cve not in known or (cve not in linked and len(linked) >= MAX_LINKED_CVES):
            return match.group()
        linked.add(cve)
        return link(channel, base + str(known[cve]), match.group())
    return _CVE_ID.sub(one, text)


def _clusters(html_text):
    """The clusters of a weekly report: (colour, title, severity, CVE ids)."""
    found = []
    for cluster in re.finditer(r"<details[^>]*border-left:\s*3px\s*solid\s*(#[0-9a-fA-F]{6})[^>]*>(.*?)</details>",
                               html_text, re.DOTALL | re.IGNORECASE):
        body = cluster.group(2)
        title = re.search(r'<strong[^>]*>(.*?)</strong>', body, re.DOTALL | re.IGNORECASE)
        badge = re.search(r'<span[^>]*badge[^>]*>(.*?)</span>', body, re.DOTALL | re.IGNORECASE)
        if title:
            strip = lambda value: re.sub(r'<.*?>', '', value).strip()
            cves = list(dict.fromkeys(c.upper() for c in _CVE_ID.findall(strip(body))))[:3]
            found.append((cluster.group(1), strip(title.group(1)), strip(badge.group(1)) if badge else '', cves))
    return found


def _compact_breaking(text, channel):
    """A breaking news in short: the start of the analysis, the impact and the CVEs."""
    if channel == 'slack':
        paragraphs = [p for p in text.split('\n\n') if p.strip()]
        extras = [line.strip() for line in text.split('\n') if re.match(r'\*(Impact Level|CVEs)', line.strip())]
        return link_known_cves('\n'.join([_short(paragraphs[0] if paragraphs else text, 300)] + extras), channel)
    segments = re.split(r'(?:<br>\s*)+', text)
    extras = [seg for seg in segments if re.match(r'<strong>(Impact Level|CVEs):', seg.strip())]
    first = re.sub(r'<.*?>', '', segments[0]) if segments else ''
    return link_known_cves('<br>'.join([_short(first, 300)] + extras), channel)


def html_to_slack_attachments(html_text, compact=False):
    """
    Parses the summary's HTML to construct the Slack JSON blocks with their respective colors. `compact`: the start of
    the executive summary, then one line per cluster (title, severity, CVEs), the rest being in Watcher.
    """
    attachments = []

    html_text = html_text.replace('\n', ' ')
    
    exec_match = re.search(r"border-left:\s*3px\s*solid\s*(#[0-9a-fA-F]{6}).*?Executive Summary.*?<p[^>]*>(.*?)</p>", html_text, re.DOTALL | re.IGNORECASE)
    if exec_match:
        color = exec_match.group(1)
        text = re.sub(r'<.*?>', '', exec_match.group(2)).strip()
        attachments.append({
            "color": color,
            "blocks": [
                {"type": "header", "text": {"type": "plain_text", "text": "Executive Summary"}},
                {"type": "section", "text": {"type": "mrkdwn", "text": text}}
            ]
        })
        
    clusters = re.finditer(r"<details[^>]*border-left:\s*3px\s*solid\s*(#[0-9a-fA-F]{6}).*?<strong[^>]*>(.*?)</strong>.*?<p[^>]*>(.*?)</p>(.*?)</details>", html_text, re.DOTALL | re.IGNORECASE)
    for match in clusters:
        color = match.group(1)
        title = re.sub(r'<.*?>', '', match.group(2)).strip()
        desc = re.sub(r'<.*?>', '', match.group(3)).strip()
        
        footer = match.group(4)
        cve_match = re.search(r"CVEs:(.*?)(</div>|</p>)", footer, re.DOTALL)
        if cve_match:
            cves = re.sub(r'<.*?>', '', cve_match.group(1)).strip()
            desc += f"\n\n*CVEs :* {cves}"

        attachments.append({
            "color": color,
            "blocks": [
                {"type": "header", "text": {"type": "plain_text", "text": title}},
                {"type": "section", "text": {"type": "mrkdwn", "text": desc}}
            ]
        })

    if compact and len(attachments) > 1:
        lines = []
        for _, title, severity, cves in _clusters(html_text)[:MAX_CLUSTER_LINES]:
            lines.append(f"▌ *{title}*" + ''.join(f" · {part}" for part in (severity, ', '.join(cves)) if part))
        more = len(_clusters(html_text)) - MAX_CLUSTER_LINES
        if more > 0:
            lines.append(f"_+{more} more in Watcher_")
        first = attachments[0]
        first['blocks'][1]['text']['text'] = link_known_cves(_short(first['blocks'][1]['text']['text']), 'slack')
        attachments = [first, {"color": attachments[1]['color'], "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": link_known_cves('\n'.join(lines), 'slack')}}]}]

    if not attachments:
        clean_text = html_text
        
        clean_text = re.sub(r'<strong[^>]*>(.*?)</strong>', r'*\1*', clean_text, flags=re.DOTALL | re.IGNORECASE)
        clean_text = re.sub(r'<b[^>]*>(.*?)</b>', r'*\1*', clean_text, flags=re.DOTALL | re.IGNORECASE)
        clean_text = re.sub(r'<h[1-6][^>]*>(.*?)</h[1-6]>', r'\n\n*\1*\n', clean_text, flags=re.IGNORECASE)
        
        clean_text = re.sub(r'</p>', '\n\n', clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r'</div>', '\n', clean_text, flags=re.IGNORECASE)
        clean_text = re.sub(r'<br\s*/?>', '\n', clean_text, flags=re.IGNORECASE)
        
        clean_text = re.sub(r'<.*?>', '', clean_text).strip()
        
        clean_text = re.sub(r'\n\s*\n\s*\n+', '\n\n', clean_text)
        if compact:
            clean_text = _compact_breaking(clean_text, 'slack')
        
        attachments.append({
            "color": "#ef4444",
            "blocks": [
                {"type": "section", "text": {"type": "mrkdwn", "text": clean_text[:2900]}}
            ]
        })

    return attachments

def html_to_citadel_html(html_text, compact=False):
    """
    Converts the web summary HTML (details/summary, Bootstrap classes, Material icons)
    into the HTML subset supported by Matrix/Citadel (strong, em, font data-mx-color, a, br).
    Output contains no newline, since the caller turns '\\n' into '<br>'.
    """
    def strip_tags(value):
        return re.sub(r'<.*?>', '', value).strip()

    html_text = html_text.replace('\n', ' ')
    parts = []

    exec_match = re.search(
        r"border-left:\s*3px\s*solid\s*(#[0-9a-fA-F]{6}).*?Executive Summary.*?<p[^>]*>(.*?)</p>",
        html_text, re.DOTALL | re.IGNORECASE)
    if exec_match:
        parts.append(
            f'<font data-mx-color="{exec_match.group(1)}"><strong>EXECUTIVE SUMMARY</strong></font><br>'
            f'{strip_tags(exec_match.group(2))}<br><br>'
        )

    for cluster in re.finditer(r"<details[^>]*border-left:\s*3px\s*solid\s*(#[0-9a-fA-F]{6})[^>]*>(.*?)</details>",
                               html_text, re.DOTALL | re.IGNORECASE):
        color, body = cluster.group(1), cluster.group(2)

        title_match = re.search(r'<strong[^>]*>(.*?)</strong>', body, re.DOTALL | re.IGNORECASE)
        title = strip_tags(title_match.group(1)) if title_match else ''
        date_match = re.search(r'<span[^>]*text-muted[^>]*>(.*?)</span>', body, re.DOTALL | re.IGNORECASE)
        sev_match = re.search(r'<span[^>]*badge[^>]*>(.*?)</span>', body, re.DOTALL | re.IGNORECASE)
        desc_match = re.search(r'</summary>.*?<p[^>]*>(.*?)</p>', body, re.DOTALL | re.IGNORECASE)

        if not title:
            continue

        header = f'<font data-mx-color="{color}"><strong>▌ {title}</strong></font>'
        tags = [strip_tags(m.group(1)) for m in (date_match, sev_match) if m]
        if tags:
            header += f' <em>({" · ".join(t for t in tags if t)})</em>'
        parts.append(header + '<br>')

        if desc_match:
            parts.append(strip_tags(desc_match.group(1)) + '<br><br>')

        footer = body[desc_match.end():] if desc_match else ''
        threats_match = re.search(r'Threats:</strong>\s*(.*?)</div>', footer, re.DOTALL | re.IGNORECASE)
        if threats_match:
            parts.append(f'<strong>Threats:</strong> {strip_tags(threats_match.group(1))}<br>')
        cves_match = re.search(r'CVEs:</strong>\s*(.*?)</div>', footer, re.DOTALL | re.IGNORECASE)
        if cves_match:
            # Plain text on purpose: any link makes Citadel append a URL preview block at the end of the message
            cves = re.findall(r'CVE-\d{4}-\d{4,}', strip_tags(cves_match.group(1)), re.IGNORECASE)
            cves = ', '.join(dict.fromkeys(c.upper() for c in cves)) or strip_tags(cves_match.group(1))
            parts.append(f'<strong>CVEs:</strong> {cves}<br>')
        parts.append('<br>')

    if parts and compact:
        short = ''.join(parts[:1])
        exec_part = f'{short.split("<br>")[0]}<br>{_short(strip_tags(short.split("<br>", 1)[1]))}<br><br>' if exec_match else ''
        lines = []
        for color, title, severity, cves in _clusters(html_text)[:MAX_CLUSTER_LINES]:
            extra = ' · '.join(part for part in (severity, ', '.join(cves)) if part)
            lines.append(f'<font data-mx-color="{color}"><strong>▌ {title}</strong></font>' + (f' <em>({extra})</em>' if extra else '') + '<br>')
        more = len(_clusters(html_text)) - MAX_CLUSTER_LINES
        if more > 0:
            lines.append(f'<em>+{more} more in Watcher</em><br>')
        return link_known_cves(exec_part + ''.join(lines), 'citadel')
    if parts:
        return ''.join(parts)

    # Not a clustered summary (breaking news, fallback): keep the basic structure only
    impact_colors = {
        'critical': '#ef4444', 'actively exploited': '#ef4444',
        'high': '#eab308',
        'medium': '#38bdf8',
    }

    def colorize_badge(match):
        text = strip_tags(match.group(1))
        color = impact_colors.get(text.lower())
        if color:
            return f'<font data-mx-color="{color}"><strong>{text}</strong></font>'
        return text

    clean = html_text
    # Plain text on purpose: any link makes Citadel append a URL preview block at the end of the message
    clean = re.sub(r'<a [^>]*>(.*?)</a>', lambda m: strip_tags(m.group(1)), clean, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r'\s*\|\s*(?=CVE-)', ', ', clean)
    clean = re.sub(r'<span[^>]*badge[^>]*>(.*?)</span>', colorize_badge, clean, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r'<(strong|b)[^>]*>(.*?)</\1>', r'<strong>\2</strong>', clean, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r'<h[1-6][^>]*>(.*?)</h[1-6]>', r'<br><strong>\1</strong><br>', clean, flags=re.DOTALL | re.IGNORECASE)
    clean = re.sub(r'</(p|div)>', '<br>', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<(?!/?(strong|font|br)\b)[^>]*>', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'(<br\s*/?>\s*){3,}', '<br><br>', clean, flags=re.IGNORECASE)
    if compact:
        return _compact_breaking(clean.strip(), 'citadel')
    return clean.strip()


def clean_html_for_email(html_text):
    """Removes web interface artifacts (icons, buttons) for static display in emails."""
    clean = re.sub(r'<span[^>]*>Collapse All</span>', '', html_text, flags=re.IGNORECASE)
    
    clean = re.sub(r'<details([^>]*)>', r'<div\1 style="margin-bottom: 16px;">', clean, flags=re.IGNORECASE)
    clean = re.sub(r'</details>', '</div>', clean, flags=re.IGNORECASE)
    
    def rebuild_summary(match):
        summary_html = match.group(0)
        
        title_match = re.search(r'<strong[^>]*>(.*?)</strong>', summary_html, re.IGNORECASE)
        title = title_match.group(1).strip() if title_match else ""
        if not title:
            return ""
        
        date_match = re.search(r'<span[^>]*text-muted[^>]*>(.*?)</span>', summary_html, re.IGNORECASE)
        date_str = f'<span style="font-size: 0.85em; color: #6c757d; margin-right: 8px;">{date_match.group(1)}</span>' if date_match else ""
        
        badge_str = ""
        badge_tag_match = re.search(r'<span[^>]*badge[^>]*>.*?</span>', summary_html, re.IGNORECASE)
        if badge_tag_match:
            badge_full = badge_tag_match.group(0)
            badge_text = re.sub(r'<.*?>', '', badge_full).strip()
            color_match = re.search(r'color:\s*(#[0-9a-fA-F]{6})', badge_full, re.IGNORECASE)
            color = color_match.group(1) if color_match else "#ef4444"
            badge_str = f'<span style="font-size: 0.85em; padding: 2px 6px; color: {color}; border: 1px solid {color}; border-radius: 4px;">{badge_text}</span>'
        
        rebuilt = '<div style="margin-bottom: 8px;">'
        rebuilt += f'<strong style="font-size: 1.05em; display: block; color: #1f2937;">{title}</strong>'
        if date_str or badge_str:
            rebuilt += f'<div style="margin-top: 4px;">{date_str}{badge_str}</div>'
        rebuilt += '</div>'
        
        return rebuilt

    clean = re.sub(r'<summary[^>]*>.*?</summary>', rebuild_summary, clean, flags=re.DOTALL | re.IGNORECASE)
    
    clean = re.sub(r'<p[^>]*>\s*</p>', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<div[^>]*>\s*</div>', '', clean, flags=re.IGNORECASE)
    
    clean = re.sub(r'(<br\s*/?>\s*){2,}', '<br>', clean, flags=re.IGNORECASE)
    
    return clean

def remove_html_tags(text):
    """
    Remove HTML tags from a string.
    """
    clean = re.compile('<.*?>')
    return re.sub(clean, '', text)


def _notification_label(app_name, context_data):
    """Names the alert a notification is about, for the line of the log that reports how it went."""
    alert = context_data.get('alert')
    if app_name == 'data_leak':
        return f"data_leak #{alert.pk} ({alert.keyword})"
    if app_name in ('dns_finder', 'dns_finder_dangling'):
        return f"{app_name} #{alert.pk} ({alert.dns_twisted.domain_name})"
    if app_name == 'website_monitoring':
        site, change = context_data.get('site'), (context_data.get('alert_data') or {}).get('id')
        return f"website_monitoring {'#%s ' % change if change else ''}({site.domain_name})"
    if app_name == 'cyber_watch':
        subject = context_data.get('cve_id') or context_data.get('victim_name') or ''
        return f"cyber_watch {context_data.get('notification_type', '')} ({subject})"
    if app_name == 'threats_watcher':
        return f"threats_watcher {context_data.get('notification_type', 'regular')}"
    if app_name == 'data_leak_group':
        return f"data_leak_group ({context_data.get('keyword')}, {context_data.get('alerts_number')} alerts)"
    if app_name == 'dns_finder_group':
        return f"dns_finder_group ({getattr(context_data.get('dns_monitored'), 'domain_name', '')})"
    return app_name


def citadel_content(type_id, ctx):
    """
    A Citadel (Matrix) message: the HTML of the notification, and the same text without markup in `body`, which is what
    a client or a notification preview shows when it does not display HTML.
    """
    html = citadel_html(render_message(type_id, 'citadel', ctx))
    text = re.sub(r'<pre><code[^>]*>', '\n```\n', html)
    text = (text.replace('</code></pre>', '\n```\n').replace('</td><td>', ': ').replace('</tr>', '\n')
            .replace('</h4>', '\n').replace('</p>', '\n').replace('<br>', '\n'))
    return {
        "msgtype": "m.text",
        "format": "org.matrix.custom.html",
        "body": remove_html_tags(unescape(text)).strip(),
        "formatted_body": html,
    }


# The notifications whose text is the HTML of an AI summary
HTML_SUMMARY_TYPES = ('threats_watcher_weeklysummary', 'threats_watcher_breakingnews')


# The connector each channel goes through (the e-mail goes through the SMTP one)
_CHANNEL_CONNECTOR = {'slack': 'slack', 'citadel': 'citadel', 'thehive': 'thehive', 'email': 'smtp'}


def _keep_delivery(type_id, channel, status, duration):
    """Tell the Deliveries tab of the connector how a notification went on its channel."""
    connector = _CHANNEL_CONNECTOR.get(channel)
    if not connector:
        return
    failed = status.startswith(('failed', 'skipped', 'not configured'))
    record_event(connector, 'notification', not failed, status if status != 'ok' else '', subject=type_id, duration=duration)


def _deliver(type_id, channel, app_name, send):
    """Send one message on its channel and keep how it went (Deliveries tab). A failure is logged, not raised."""
    try:
        started = time.monotonic()
        status = run_channel(channel, send)
        _keep_delivery(type_id, channel, status, time.monotonic() - started)
    except Exception as exc:
        _keep_delivery(type_id, channel, f"failed ({str(exc)[:110]})", None)
        logger.error(f"Could not send the {type_id} notification on {channel} for {app_name}: {exc}")


def _send_channel(type_id, channel, app_name, send, context=None):
    """
    Run `send` when `channel` is on for this notification. A failure does not stop the next channel.
    With `context`, a Slack or Citadel message of a job waits for its end (see `_send_digest`).
    """
    try:
        # The gate is inside the try: before the notification tables are migrated the query fails, and that must not
        # reach the scheduler job that called us.
        if not is_enabled(type_id, channel):
            report_channel(channel, 'off')
            return
        if context is not None and digest.is_digestable(type_id) and job_log.defer_digest((type_id, channel, app_name), context, send):
            report_channel(channel, 'kept for the end of the job')
            return
    except Exception as exc:
        _keep_delivery(type_id, channel, f"failed ({str(exc)[:110]})", None)
        logger.error(f"Could not read the setting or send the {type_id} notification on {channel} for {app_name}: {exc}")
        return
    _deliver(type_id, channel, app_name, send)


def _send_room_channel(type_id, channel, app_name, send, context, gate):
    """
    `_send_channel` for Slack or Citadel, unless `gate` (a CaseGate, or None) keeps the message out of the room because a
    TheHive case exists: then the channel is reported as skipped and nothing enters the digest. A channel that is off
    is left to `_send_channel`, which reports it.
    """
    if gate is not None:
        try:
            skip = is_enabled(type_id, channel) and gate.skips(channel)
        except Exception as exc:
            # Any doubt: the room gets the message, as before
            logger.error(f"Could not check the TheHive case of the {type_id} notification on {channel}: {exc}")
            skip = False
        if skip:
            report_channel(channel, CASE_SKIPPED)
            logger.info(f"{type_id} notification not sent on {channel} for {app_name}: a TheHive case exists")
            return
    _send_channel(type_id, channel, app_name, send, context=context)


def _parent_site_ticket(subdomain):
    """Ticket of the monitored website of the parent domain of a suspicious domain (as DNS Finder's TheHive alert)."""
    extracted = tldextract.extract(subdomain)
    if not extracted.suffix:
        return None
    parent_site = Site.objects.filter(domain_name=f"{extracted.domain}.{extracted.suffix}").first()
    return parent_site.ticket_id if parent_site else None


# Who opened a TheHive alert, as its description says
AUTOMATIC_CREATOR = 'Watcher (automatic detection)'
NOTE_MAX_LENGTH = 500
_MARKDOWN_SPECIAL = re.compile(r'([\\`*_\[\]()<>#|~!])')


def escape_note(text):
    """
    An analyst's note as one line of a markdown table: spaces and line breaks folded, markup and table characters escaped,
    so that the text is shown as typed and cannot add a link, an image or a column.

    :param text: What the analyst typed (Str).
    :return: The text to put in the cell, empty when there is none.
    :rtype: str
    """
    text = ' '.join(str(text or '').split())[:NOTE_MAX_LENGTH]
    return _MARKDOWN_SPECIAL.sub(r'\\\1', text.replace('&', '&amp;'))


def dns_finder_thehive_content(alert, context_data, ticket_id, parent_domain, observables=None, created_by=AUTOMATIC_CREATOR,
                               note=None):
    """
    What the TheHive alert of a suspicious domain (dnstwist or certstream) says.

    The automatic alert and the one opened by hand share it.

    :param alert: Alert Object.
    :param context_data: The context of the notification (Dict).
    :param ticket_id: The ticket the new alert carries (Str).
    :param parent_domain: The registrable domain of the suspicious one (Str).
    :param observables: The observables, collected when empty (List).
    :param created_by: Who opens the alert, shown in its description (Str).
    :param note: The analyst's note, shown in the description when there is one (Str).
    :return: The arguments of create_new_alert, except the ticket and the connector.
    :rtype: dict
    """
    ntype = find_type('dns_finder')
    twisted = alert.dns_twisted
    subdomain = twisted.domain_name
    cfg = get_thehive_config()
    meta = thehive_meta('dns_finder')
    ctx = {
        'subdomain': subdomain,
        'subdomain_sanitized': subdomain.replace('.', '[.]'),
        'parent_domain': parent_domain,
        'parent_domain_sanitized': parent_domain.replace('.', '[.]'),
        'keyword': twisted.keyword_monitored.name if twisted.keyword_monitored else None,
        'corporate_dns_sanitized': _defang(getattr(twisted.dns_monitored, 'domain_name', None)),
        'fuzzer': twisted.fuzzer or None,
        'certificate_summary': _certificate_summary(twisted),
        'source_label': dns_source(alert),
        'created_by': created_by,
        'analyst_note': escape_note(note),
        'details_url': settings.WATCHER_URL + ntype.url_suffix,
        'object_url': watcher_object_url('dns_finder', context_data) or settings.WATCHER_URL + ntype.url_suffix,
    }
    return {
        'title': render_thehive_title('dns_finder', ctx),
        'description': render_message('dns_finder', 'thehive', ctx),
        'severity': meta['severity'],
        'tlp': meta['tlp'],
        'pap': meta['pap'],
        'tags': thehive_alert_tags('dns_finder', context_data, cfg['tags']),
        'app_name': 'dns_finder',
        'observables': observables if observables is not None else collect_observables('dns_finder', context_data),
        'customFields': {
            cfg['custom_field']: {"string": ticket_id},
            "email-sender": {"string": cfg['email_sender']},
        },
        # The description says it all; the comment is for the follow-ups of an existing alert
        'comment': None,
        'external_link': ctx['object_url'],
    }


def dangling_common_data(alert, ntype, created_by=AUTOMATIC_CREATOR, note=None):
    """
    The fields that every channel of a subdomain takeover notification shares.

    :param alert: Alert Object.
    :param ntype: The notification type.
    :param created_by: Who opens the TheHive alert, shown in its description (Str).
    :param note: The analyst's note, shown in the description when there is one (Str).
    :return: The fields, or None when the alert is not suspected or confirmed.
    :rtype: dict or None
    """
    dns_twisted = alert.dns_twisted
    takeover_status = {'suspected': 'Suspected', 'confirmed': 'Confirmed'}.get(alert.status)
    if takeover_status is None:
        logger.warning(f"No dangling DNS notification for {dns_twisted.domain_name}: status '{alert.status}' is not suspected or confirmed.")
        return None
    return {
        'alert': alert,
        'subdomain': dns_twisted.domain_name,
        'subdomain_sanitized': _defang(dns_twisted.domain_name),
        'parent_domain': dns_twisted.dns_monitored.domain_name if dns_twisted.dns_monitored else 'N/A',
        'parent_domain_sanitized': _defang(getattr(dns_twisted.dns_monitored, 'domain_name', None)),
        'cname_target': dns_twisted.cname_target or 'N/A',
        'cname_target_sanitized': _defang(dns_twisted.cname_target),
        'provider': dns_twisted.provider or 'Unknown',
        'certificate_summary': _certificate_summary(dns_twisted),
        'takeover_status': takeover_status,
        'gravity_dot': '🔴 ' if takeover_status == 'Confirmed' else '🟠 ',
        'takeover_status_detail': dangling_status_detail(takeover_status, dns_twisted.provider),
        'created_by': created_by,
        'analyst_note': escape_note(note),
        'details_url': settings.WATCHER_URL + ntype.url_suffix,
        'app_name': 'dns_finder_dangling'
    }


def thehive_content(template_key, app_name, context_data, common_data, severity, base_tags):
    """
    What the TheHive alert of a notification says. An alert opened by hand shares it with the automatic one.

    :return: The title, description, tags, severity, comment and link of the alert.
    :rtype: dict
    """
    return {
        'title': render_thehive_title(template_key, common_data),
        'description': render_message(template_key, 'thehive', common_data),
        'tags': thehive_alert_tags(app_name, context_data, base_tags),
        'severity': thehive_severity_for(app_name, context_data, severity),
        'comment': thehive_comment(app_name, context_data),
        'external_link': common_data.get('object_url') or common_data.get('details_url'),
    }


def manual_thehive_alert(alert, parent_domain, username, note=None):
    """
    The TheHive alert an analyst opens by hand for a DNS Finder alert: the one the detection would have opened, with
    "(manual)" in its title. It is built like the automatic one, source by source.

    :param alert: Alert Object.
    :param parent_domain: The registrable domain of a suspicious domain (Str).
    :param username: The analyst who opens the alert (Str).
    :param note: The analyst's note (Str).
    :return: The arguments of create_new_alert, except the connector. None when the alert is not suspected or confirmed.
    :rtype: dict or None
    """
    cfg = get_thehive_config()
    created_by = f"{username} (manual, from Watcher)"
    context = {'alert': alert, 'source': alert.source}
    if alert.source == 'subdomain_takeover':
        type_id = 'dns_finder_dangling'
        ntype = find_type(type_id)
        common_data = dangling_common_data(alert, ntype, created_by, note)
        if common_data is None:
            return None
        common_data['object_url'] = watcher_object_url(type_id, context) or common_data['details_url']
        # An unverified (suspected) takeover is filed below a proven one, as the automatic alert does
        severity = 1 if common_data['takeover_status'] == 'Suspected' else ntype.thehive_meta.get('severity', 1)
        content = thehive_content(type_id, type_id, context, common_data, severity, cfg['tags'])
        content.update(
            ticket_id=generate_ref(), tlp=ntype.thehive_meta['tlp'], pap=ntype.thehive_meta['pap'], app_name=type_id,
            observables=collect_observables(type_id, context), customFields=None, parent_domain=None, subdomain=None,
        )
    else:
        ticket_id = generate_ref()
        content = dns_finder_thehive_content(alert, context, ticket_id, parent_domain, created_by=created_by, note=note)
        content.update(ticket_id=ticket_id, parent_domain=parent_domain, subdomain=alert.dns_twisted.domain_name)
    head, sep, tail = content['title'].partition(' - ')
    content['title'] = f"{head} (manual){sep}{tail}"
    return content


def _send_digest(key, items):
    """End of a job: the messages kept for a channel go one by one, or as a single one from the threshold on."""
    type_id, channel, app_name = key
    if len(items) < digest.threshold():
        for _context, send in items:
            _deliver(type_id, channel, app_name, send)
        return
    contexts = [context for context, _send in items]
    if channel == 'slack':
        text = digest.render_digest(type_id, 'slack', contexts)
        send = lambda: send_slack_message(text, get_slack_config()['channel'], app_name)
    else:
        html, text = digest.render_digest(type_id, 'citadel', contexts)
        content = {'msgtype': 'm.text', 'format': 'org.matrix.custom.html', 'body': text, 'formatted_body': html}
        send = lambda: send_citadel_message(content=content, room_id=get_citadel_config()['room_id'], app_name=app_name)
    job_count('notifications_grouped', len(items))
    _deliver(type_id, channel, app_name, send)


job_log.set_digest_sender(_send_digest)


@reported_notification(_notification_label, logger)
def send_app_specific_notifications(app_name, context_data, subscribers):
    """
    Notify an alert on Slack, Citadel, TheHive and e-mail, where the Notifications tab has it on; the e-mail goes to the
    `subscribers` who ticked it.
    """
    template_key = app_name

    # Special handling for threats_watcher to detect notification type
    if app_name == 'threats_watcher':
        notification_type = context_data.get('notification_type', 'regular')
        if notification_type == 'weeklysummary':
            template_key = 'threats_watcher_weeklysummary'
        elif notification_type == 'breakingnews':
            template_key = 'threats_watcher_breakingnews'
        else:
            template_key = 'threats_watcher'

    # Special handling for cyber_watch to detect notification sub-type
    elif app_name == 'cyber_watch':
        notification_type = context_data.get('notification_type', '')
        if notification_type == 'new_cve':
            template_key = 'cyber_watch_new_cve'
        elif notification_type == 'cve_hit':
            template_key = 'cyber_watch_cve_hit'
        elif notification_type == 'cve_exploited':
            template_key = 'cyber_watch_cve_exploited'
        elif notification_type == 'new_victim':
            template_key = 'cyber_watch_new_victim'
        elif notification_type == 'victim_hit':
            template_key = 'cyber_watch_victim_hit'
        else:
            template_key = 'cyber_watch_new_cve'

    ntype = find_type(template_key)
    if ntype is None:
        return

    # A certstream alert has its own email layout, and its own email switch.
    email_type = template_key
    object_link = watcher_object_url(app_name, context_data)

    observables = collect_observables(app_name, context_data)

    _thehive_cfg = get_thehive_config()
    thehive_url = _thehive_cfg['url']
    api_key = _thehive_cfg['key']

    thehive_severity = ntype.thehive_meta.get('severity', 1)
    # Set for a notification about a monitored website: may keep Slack/Citadel out of the room when a case exists
    case_gate = None

    try:
        common_data = {}

        if app_name == 'threats_watcher':
            notification_type = context_data.get('notification_type', 'regular')

            if notification_type == 'weeklysummary':
                summary_text = context_data.get('summary_text', '')
                if not summary_text:
                    return
                email_body = get_threats_watcher_weeklysummary_template(summary_text)
                common_data = {
                    'summary_text': summary_text,
                    'details_url': settings.WATCHER_URL + ntype.url_suffix,
                    'app_name': 'threats_watcher'
                }

            elif notification_type == 'breakingnews':
                keyword = context_data.get('keyword', '')
                occurrences = context_data.get('occurrences', 0)
                summary_text = context_data.get('summary_text', '')
                if not keyword or not summary_text:
                    return
                email_body = get_threats_watcher_breakingnews_template(summary_text)
                common_data = {
                    'keyword': keyword,
                    'occurrences': occurrences,
                    'word_url': watcher_word_url(context_data.get('word_id')),
                    'summary_text': summary_text,
                    'details_url': settings.WATCHER_URL + ntype.url_suffix,
                    'app_name': 'threats_watcher'
                }

            else:
                words_list = '\n'.join([remove_html_tags(unescape(word)) for word in context_data.get('email_words', [])])
                if not words_list:
                    return
                email_words = context_data.get('email_words', [])
                email_body = get_threats_watcher_template(settings.WORDS_OCCURRENCE, email_words)
                common_data = {
                    'words_list': words_list,
                    'words': trendy_words(email_words),
                    'details_url': settings.WATCHER_URL + ntype.url_suffix,
                    'app_name': 'threats_watcher'
                }


        elif app_name == 'website_monitoring':
            site = context_data.get('site')
            alert_data = context_data.get('alert_data', {})
            if not site:
                return
            common_data = {
                'ticket_id': f" - #{site.ticket_id}" if site.ticket_id else '',
                'ticket': site.ticket_id or '',
                'alert_type': alert_data.get('type', None),
                'domain_name': site.domain_name,
                'domain_name_sanitized': site.domain_name.replace('.', '[.]'),
                'difference_score': alert_data.get('difference_score', None),
                'new_ip': alert_data.get('new_ip', None),
                'old_ip': alert_data.get('old_ip', None),
                'new_ip_second': alert_data.get('new_ip_second', None),
                'old_ip_second': alert_data.get('old_ip_second', None),
                'new_mx_records': _join_records(alert_data.get('new_MX_records')),
                'old_mx_records': _join_records(alert_data.get('old_MX_records')),
                'new_mail_A_record_ip': alert_data.get('new_mail_A_record_ip', None),
                'old_mail_A_record_ip': alert_data.get('old_mail_A_record_ip', None),
                'new_server_banner': alert_data.get('new_server_banner', None),
                'old_server_banner': alert_data.get('old_server_banner', None),
                'new_x_powered_by': alert_data.get('new_x_powered_by', None),
                'old_x_powered_by': alert_data.get('old_x_powered_by', None),
                'new_registrar': alert_data.get('new_registrar', None),
                'old_registrar': alert_data.get('old_registrar', None),
                'new_expiry_date': str(alert_data['new_expiry_date']) if alert_data.get('new_expiry_date') else None,
                'old_expiry_date': str(alert_data['old_expiry_date']) if alert_data.get('old_expiry_date') else None,
                'new_ssl_expiry': str(alert_data['new_ssl_expiry']) if alert_data.get('new_ssl_expiry') else None,
                'old_ssl_expiry': str(alert_data['old_ssl_expiry']) if alert_data.get('old_ssl_expiry') else None,
                'details_url': settings.WATCHER_URL + ntype.url_suffix,
                'app_name': 'website_monitoring'
            }

            case_gate = CaseGate(template_key, site.ticket_id)
            website_url = site.domain_name
            alert_id = alert_data.get('id', '-')
            email_body = get_site_monitoring_template(website_url, alert_id, alert_data, link_url=object_link)


        elif app_name == 'data_leak':
            alert = context_data.get('alert')

            if not alert:
                return

            common_data = {
                'alert_pk': alert.pk,
                'keyword_name': alert.keyword.name,
                'url': alert.url,
                'content': alert.content[:200],
                'details_url': settings.WATCHER_URL + ntype.url_suffix,
                'app_name': 'data_leak'
            }
            email_body = get_data_leak_template(alert, link_url=object_link)


        elif app_name == 'dns_finder':
            alert = context_data.get('alert')

            if not alert or not alert.dns_twisted or not alert.dns_twisted.domain_name:
                logger.warning("No valid alert data found or DNS Twisted information missing.")
                return

            subdomain = alert.dns_twisted.domain_name
            dns_domain_name_sanitized = (
                getattr(alert.dns_twisted, 'dns_domain_name_sanitized', None) or
                alert.dns_twisted.domain_name.replace('.', '[.]')
            )

            # Its own closure: a failure here (or a domain without a valid suffix) must not cancel the other channels.
            def send_dns_finder_thehive():
                parent_domain = registrable_domain(subdomain)
                if not parent_domain:
                    logger.warning(f"No valid suffix found for domain: {subdomain}")
                    return

                observables_dns = collect_observables('dns_finder', context_data)
                lookup = find_thehive_ticket(alert, thehive_url, api_key)
                existing_item, item_type = lookup.item, lookup.item_type
                ticket_id = lookup.ticket_id or generate_ref()

                twisted = alert.dns_twisted
                comment_lines = [
                    f"New suspicious domain: **{subdomain.replace('.', '[.]')}** "
                    f"(parent domain {parent_domain.replace('.', '[.]')})."
                ]
                if twisted.keyword_monitored:
                    comment_lines.append(f"- Matches the corporate keyword: {twisted.keyword_monitored.name}")
                if twisted.dns_monitored:
                    comment_lines.append(f"- Matches the corporate domain: {_defang(twisted.dns_monitored.domain_name)}")
                if twisted.fuzzer:
                    comment_lines.append(f"- Detection method: {twisted.fuzzer}")
                comment = "\n".join(comment_lines)

                # Update or create
                if existing_item:
                    logger.info(f"Updating existing {item_type} for parent domain {parent_domain}")
                    update_existing_alert_case(
                        item_type=item_type,
                        existing_item=existing_item,
                        observables=observables_dns,
                        comment=comment,
                        thehive_url=thehive_url,
                        api_key=api_key,
                        parent_domain=parent_domain,
                        subdomain=subdomain
                    )
                else:
                    logger.info(f"Creating new alert for parent domain {parent_domain}")
                    content = dns_finder_thehive_content(alert, context_data, ticket_id, parent_domain, observables_dns)
                    create_new_alert(
                        ticket_id=ticket_id, **content, thehive_url=thehive_url, api_key=api_key,
                        parent_domain=parent_domain, subdomain=subdomain,
                    )

            _send_channel('dns_finder', 'thehive', app_name, send_dns_finder_thehive)
            # The case is the one of the parent domain's monitored website, looked up only if a channel needs it
            case_gate = CaseGate(template_key, lambda: _parent_site_ticket(subdomain))

            source = context_data.get('source')
            if source in ('certstream_keyword', 'print_callback'):
                email_body = get_dns_finder_cert_transparency_template(alert, link_url=object_link)
                email_type = 'dns_finder_cert_transparency'
            elif source in ('dnstwist', 'check_dnstwist'):
                email_body = get_dns_finder_template(alert, link_url=object_link)
            else:
                logger.warning(f"Unknown source '{source}' for alert.")
                email_body = "Alert with no specific model defined."

            common_data = {
                'alert': alert,
                'dns_domain_name_sanitized': dns_domain_name_sanitized,
                'source_label': dns_source(alert),
                'corporate_dns_sanitized': _defang(getattr(alert.dns_twisted.dns_monitored, 'domain_name', None)),
                'details_url': settings.WATCHER_URL + ntype.url_suffix,
                'app_name': 'dns_finder'
            }

        elif app_name == 'cyber_watch':
            notification_type = context_data.get('notification_type', '')
            details_url = settings.WATCHER_URL + ntype.url_suffix
            email_body = get_cyber_watch_template(context_data, link_url=object_link)

            if notification_type == 'new_cve':
                cve_id = context_data.get('cve_id', 'N/A')
                severity = context_data.get('severity', 'N/A')
                cvss_score = context_data.get('cvss_score', 'N/A')
                description = shorten(context_data.get('description'))
                event_summary = f"CVE {cve_id} - {severity}"
                common_data = {
                    'cve_id': cve_id,
                    'severity': severity,
                    'cvss_score': cvss_score,
                    'description': description,
                    'notification_type': notification_type,
                    'event_summary': event_summary,
                    'details_url': details_url,
                    'app_name': 'cyber_watch',
                    **_cve_title_parts(severity, cvss_score),
                }
            elif notification_type == 'cve_hit':
                cve_id = context_data.get('cve_id', 'N/A')
                rule_name = context_data.get('rule_name', 'N/A')
                keyword = context_data.get('keyword', 'N/A')
                severity = context_data.get('severity', 'N/A')
                event_summary = f"Rule '{rule_name}' matched {cve_id}"
                common_data = {
                    'cve_id': cve_id,
                    'rule_name': rule_name,
                    'keyword': keyword,
                    'found_in': context_data.get('found_in', ''),
                    'severity': severity,
                    'notification_type': notification_type,
                    'event_summary': event_summary,
                    'details_url': details_url,
                    'app_name': 'cyber_watch',
                    **_cve_title_parts(severity),
                }
            elif notification_type == 'cve_exploited':
                cve_id = context_data.get('cve_id', 'N/A')
                severity = context_data.get('severity', 'N/A')
                cvss_score = context_data.get('cvss_score', 'N/A')
                event_summary = f"CVE {cve_id} is exploited in the wild"
                common_data = {
                    'cve_id': cve_id,
                    'severity': severity,
                    'cvss_score': cvss_score,
                    'epss': context_data.get('epss', 'N/A'),
                    'fix_by': context_data.get('fix_by', 'N/A'),
                    'ransomware': context_data.get('ransomware', 'N/A'),
                    'description': shorten(context_data.get('description')),
                    'notification_type': notification_type,
                    'event_summary': event_summary,
                    'details_url': details_url,
                    'app_name': 'cyber_watch',
                    **_cve_title_parts(severity, cvss_score),
                }
            elif notification_type == 'new_victim':
                victim_name = context_data.get('victim_name', 'N/A')
                group_name = context_data.get('group_name', 'N/A')
                country = context_data.get('country', 'N/A')
                sector = context_data.get('sector', 'N/A')
                event_summary = f"{victim_name} ({group_name})"
                common_data = {
                    'victim_name': victim_name,
                    'group_name': group_name,
                    'country': country,
                    'sector': sector,
                    'notification_type': notification_type,
                    'event_summary': event_summary,
                    'details_url': details_url,
                    'app_name': 'cyber_watch',
                }
            elif notification_type == 'victim_hit':
                victim_name = context_data.get('victim_name', 'N/A')
                group_name = context_data.get('group_name', 'N/A')
                rule_name = context_data.get('rule_name', 'N/A')
                keyword = context_data.get('keyword', 'N/A')
                sector = context_data.get('sector', 'N/A')
                country = context_data.get('country', 'N/A')
                event_summary = f"Rule '{rule_name}' matched {victim_name} ({group_name})"
                common_data = {
                    'victim_name': victim_name,
                    'group_name': group_name,
                    'rule_name': rule_name,
                    'keyword': keyword,
                    'found_in': context_data.get('found_in', ''),
                    'sector': sector,
                    'country': country,
                    'notification_type': notification_type,
                    'event_summary': event_summary,
                    'details_url': details_url,
                    'app_name': 'cyber_watch',
                }
            else:
                logger.warning(f"Unknown cyber_watch notification_type: {notification_type}")
                return

        elif app_name == 'dns_finder_dangling':
            alert = context_data.get('alert')

            if not alert or not alert.dns_twisted or not alert.dns_twisted.domain_name:
                logger.warning("No valid alert data found or DnsTwisted information missing.")
                return

            common_data = dangling_common_data(alert, ntype)
            if common_data is None:
                return
            takeover_status = common_data['takeover_status']
            # An unverified (suspected) takeover is filed below a proven one
            if takeover_status == 'Suspected':
                thehive_severity = 1
            email_body = get_dns_finder_dangling_template(alert, link_url=object_link)

    except Exception as e:
        logger.error(f"Error sending notifications for {app_name}: {str(e)}")
        return

    common_data['object_url'] = object_link or common_data.get('details_url')

    # The weekly report and the breaking news are HTML (see summary_manager): Slack gets coloured attachments, Citadel the
    # HTML it understands, the e-mail a version without the parts that need the web page (the collapse button...).
    slack_data, citadel_data, slack_attachments = common_data, common_data, None
    if template_key in HTML_SUMMARY_TYPES and common_data.get('summary_text'):
        slack_attachments = html_to_slack_attachments(common_data['summary_text'], compact=True)
        slack_data = {**common_data, 'summary_text': ''}
        citadel_data = {**common_data, 'summary_text': html_to_citadel_html(common_data['summary_text'], compact=True)}
        if isinstance(email_body, str):
            email_body = clean_html_for_email(email_body)

    _send_room_channel(template_key, 'slack', app_name, lambda: send_slack_message(
        render_message(template_key, 'slack', slack_data), get_slack_config()['channel'], app_name,
        attachments=slack_attachments), slack_data, case_gate)

    _send_room_channel(template_key, 'citadel', app_name, lambda: send_citadel_message(
        content=citadel_content(template_key, citadel_data),
        room_id=get_citadel_config()['room_id'],
        app_name=common_data.get('app_name')
    ), citadel_data, case_gate)

    def send_thehive():
        content = thehive_content(template_key, app_name, context_data, common_data, thehive_severity, _thehive_cfg['tags'])
        formatted_title, th_tags, th_severity = content['title'], content['tags'], content['severity']
        th_comment, th_link, description = content['comment'], content['external_link'], content['description']
        domain_name = common_data.get('domain_name')
        if domain_name:
            site = Site.objects.filter(domain_name=domain_name).first()
            if site is None:
                logger.error(f"Site with domain_name {domain_name} not found.")
                return
            send_thehive_alert(
                title=formatted_title,
                description=description,
                severity=th_severity,
                tlp=ntype.thehive_meta['tlp'],
                pap=ntype.thehive_meta['pap'],
                tags=th_tags,
                customFields=None,
                app_name=app_name,
                domain_name=site.domain_name,
                observables=observables,
                comment=th_comment,
                external_link=th_link
            )
        else:
            send_thehive_alert(
                title=formatted_title,
                description=description,
                severity=th_severity,
                tlp=ntype.thehive_meta['tlp'],
                pap=ntype.thehive_meta['pap'],
                tags=th_tags,
                app_name=app_name,
                domain_name=None,
                observables=observables,
                customFields=None,
                thehive_url=thehive_url,
                api_key=api_key,
                external_link=th_link
            )

    # DNS Finder opens its own TheHive alert above (with the search for the parent domain).
    if 'thehive' in ntype.channels and app_name != 'dns_finder':
        _send_channel(template_key, 'thehive', app_name, send_thehive)

    def send_email():
        email_list = [subscriber.user_rec.email for subscriber in subscribers.filter(email=True)]
        if not email_list:
            note_channel('no recipients')
            return
        send_email_notifications(email_subject(email_type, common_data), email_body, email_list, app_name)

    _send_channel(email_type, 'email', app_name, send_email)


@reported_notification(_notification_label, logger)
def send_app_specific_notifications_group(app_name, context_data, subscribers):
    """
    Send group notifications based on app type (Slack, Citadel, Email), when the instance has them switched on.
    """
    ntype = find_type(app_name)
    if ntype is None:
        return

    try:
        common_data = {}

        if app_name == 'data_leak_group':
            alerts_number = context_data.get('alerts_number')
            keyword = context_data.get('keyword')

            if not keyword:
                return

            alerts = context_data.get('alerts') or []
            common_data = {
                'alerts_number': alerts_number,
                'keyword': keyword,
                'breakdown': _source_breakdown(alerts),
                'items': _group_items(alerts, lambda a: f"#{a.pk}", lambda a: f"data_leak?alert={a.pk}",
                                      lambda a: shorten(defang_url(a.url), 60)),
                'details_url': settings.WATCHER_URL + ntype.url_suffix,
                'object_url': watcher_object_url(app_name, context_data) or settings.WATCHER_URL + ntype.url_suffix,
                'app_name': 'data_leak_group'
            }

        elif app_name == 'dns_finder_group':
            dns_monitored = context_data.get('dns_monitored')
            alerts_number = context_data.get('alerts_number')

            if not dns_monitored or not alerts_number or not dns_monitored.domain_name:
                return

            alerts = context_data.get('alerts') or []
            common_data = {
                'alerts_number': alerts_number,
                'dns_domain_name_sanitized_group': dns_monitored.domain_name.replace('.', '[.]'),
                'breakdown': _status_breakdown(alerts),
                'items': _group_items(alerts, lambda a: _defang(a.dns_twisted.domain_name),
                                      lambda a: f"dns_finder?tab=threats&threat={a.pk}", lambda a: a.get_status_display()),
                'details_url': settings.WATCHER_URL + ntype.url_suffix,
                'object_url': watcher_object_url(app_name, context_data) or settings.WATCHER_URL + ntype.url_suffix,
                'app_name': 'dns_finder_group',
            }

    except Exception as e:
        logger.error(f"Error sending group notifications for {app_name}: {str(e)}")
        return

    _send_channel(app_name, 'slack', app_name, lambda: send_slack_message(
        render_message(app_name, 'slack', common_data), get_slack_config()['channel'], app_name))

    _send_channel(app_name, 'citadel', app_name, lambda: send_citadel_message(
        content=citadel_content(app_name, common_data),
        room_id=get_citadel_config()['room_id'],
        app_name=common_data.get('app_name')
    ))

    def send_email():
        email_list = [subscriber.user_rec.email for subscriber in subscribers.filter(email=True)]
        if not email_list:
            note_channel('no recipients')
            return
        if app_name == 'data_leak_group':
            email_body = get_data_leak_group_template(common_data['keyword'], common_data['alerts_number'])
        else:
            email_body = get_dns_finder_group_template(context_data['dns_monitored'], common_data['alerts_number'])
        send_email_notifications(email_subject(app_name, common_data), email_body, email_list, app_name)

    _send_channel(app_name, 'email', app_name, send_email)


def send_only_thehive_notifications(app_name, context_data, subscribers):
    """
    Open one TheHive alert for an alert of a group notification (the group message itself goes out on the other
    channels). Only when the instance has TheHive switched on for this notification; `subscribers` is not used, it is
    kept so the callers do not change.
    """
    ntype = find_type(app_name)
    if ntype is None or 'thehive' not in ntype.channels:
        return
    try:
        if not is_enabled(app_name, 'thehive'):
            return
    except Exception as exc:
        logger.error(f"Could not read the TheHive setting of the {app_name} notification: {exc}")
        return

    observables = collect_observables(app_name, context_data)
    _thehive_cfg = get_thehive_config()

    try:
        alert = context_data.get('alert')

        if app_name == 'data_leak':
            if not alert:
                return
            common_data = {
                'alert_pk': alert.pk,
                'keyword_name': alert.keyword.name,
                'url': alert.url,
                'content': alert.content[:200],
                'details_url': settings.WATCHER_URL,
                'object_url': watcher_object_url('data_leak', context_data) or settings.WATCHER_URL,
                'app_name': 'data_leak'
            }
            title = render_thehive_title(app_name, common_data)
            description = render_message(app_name, 'thehive', common_data)

        elif app_name == 'dns_finder':
            if not alert or not alert.dns_twisted or not alert.dns_twisted.domain_name:
                return
            common_data = {
                'alert': alert,
                'dns_domain_name_sanitized': alert.dns_twisted.domain_name.replace('.', '[.]'),
                'corporate_dns_sanitized': _defang(getattr(alert.dns_twisted.dns_monitored, 'domain_name', None)),
                'details_url': settings.WATCHER_URL,
                'object_url': watcher_object_url('dns_finder', context_data) or settings.WATCHER_URL,
                'created_by': AUTOMATIC_CREATOR,
                'app_name': 'dns_finder'
            }
            title, description = render_per_alert(app_name, common_data)

        else:
            return

        meta = thehive_meta(app_name)
        send_thehive_alert(
            title=title,
            description=description,
            severity=meta['severity'],
            tlp=meta['tlp'],
            pap=meta['pap'],
            tags=thehive_alert_tags(app_name, context_data, _thehive_cfg['tags']),
            app_name=app_name,
            domain_name=None,
            observables=observables,
            customFields=None,
            thehive_url=_thehive_cfg['url'],
            api_key=_thehive_cfg['key'],
            external_link=common_data.get('object_url') or common_data.get('details_url')
        )

    except Exception as e:
        logger.error(f"Error sending TheHive notifications for {app_name}: {str(e)}")


def _record_expiry_check(domain, check, source=None, answered=True):
    """
    Keep what the last lookup said about a legitimate domain's expiry date (LegitimateDomain.expiry_check). A queryset update
    on purpose: a save would write a timeline event per domain on every pass. `answered` is False when no registry answered.
    """
    values = {'expiry_check': check}
    if answered:
        values['expiry_checked_at'] = timezone.now()
    if source:
        values['expiry_source'] = source
    LegitimateDomain.objects.filter(pk=domain.pk).update(**values)
    for name, value in values.items():  # the instance follows, so that its own save does not undo it
        setattr(domain, name, value)


def _record_domain_not_registered(domain):
    """
    The registry says a legitimate domain does not exist: after two passes in a row it goes to Pending actions for a person to
    decide. A name with a part before its registrable domain ("en.wordpress.com") is left out: the registry does not know it.
    """
    from .utils.rdap import has_subdomain
    before = domain.expiry_check
    if has_subdomain(domain.domain_name):
        job_count('subdomains')
        _record_expiry_check(domain, 'subdomain', answered=False)
    elif before == 'vanished' and expiry_alerts.implausible_expiry(domain.expiry):
        # "Not registered" with an expiry date no registration can have: the registry contradicts itself, ask again next pass
        job_count('contradicted')
        logger.warning(f"The registry says {domain.domain_name} is not registered, but its expiry date is {domain.expiry}: not announced")
    elif before == 'vanished':
        _record_expiry_check(domain, 'not_registered')
        job_count('lost')
        logger.warning(f"{domain.domain_name} is not registered: the registry said so twice in a row")
        registration_actions.queue_domain_lost(domain)
    elif before != 'not_registered':
        _record_expiry_check(domain, 'vanished')
        logger.warning(f"The registry does not know {domain.domain_name}: waiting for a second answer")
    else:
        _record_expiry_check(domain, 'not_registered')  # already told: a person has the action, or decided it


@logged_job("RDAP lookup for legitimate domains", logger)
def update_legitimate_domains_rdap_data():
    """
    Update the registry data (expiry and registration dates) of the legitimate domains.
    """
    close_old_connections()
    logger.info("CRON TASK: RDAP Lookup for Legitimate Domains")

    domains = LegitimateDomain.objects.all()
    expired_budget = [expiry_alerts.EXPIRED_MAX_PER_PASS]  # "expired" alerts this run may still send
    expiring = []  # the domains close to expiry found by this run, told together at its end

    for domain in domains:
        try:
            job_count('domains')
            from .utils.rdap import RDAPDiscovery
            rdap = RDAPDiscovery(domain.domain_name)

            if not rdap.fetch_rdap_data():
                if rdap.status == 'not_found':
                    # The registry of the extension says the domain does not exist: that is an answer. Counted in the
                    # summary of the job.
                    job_count('not_registered')
                    logger.debug(f"{domain.domain_name} is not registered (RDAP)")
                    _record_domain_not_registered(domain)
                    if expiry_alerts.notify_expired(domain, expiry_alerts.registry_level(domain, [], timezone.now().date()),
                                                    budget=expired_budget):
                        job_count('alerts_expired')
                    continue
                # Nobody answered: no RDAP server for the extension, or the registry did not reply
                if rdap.status == 'unsupported':
                    job_count('rdap_unsupported')
                else:
                    job_count('without_data')
                logger.debug(f"No RDAP data found for {domain.domain_name}")
                _record_expiry_check(domain, 'unsupported' if rdap.status == 'unsupported' else 'unreachable', answered=False)
                continue

            job_count('via_rdap')
            expiration_date = rdap.get_expiration_date()
            registration_date = rdap.get_registration_date()

            updated_fields = []
            moved_earlier_from = None  # the date the registry lowered, when it did

            # Update expiration date
            if expiration_date:
                try:
                    new_expiry = datetime.strptime(expiration_date, '%Y-%m-%d').date()
                except Exception:
                    logger.warning(f"Could not parse expiry '{expiration_date}' for {domain.domain_name}")
                    new_expiry = None

                if new_expiry:
                    # An answer that goes back is what makes a domain that is still ours show as Expired: it is not
                    # written at once (see common.utils.expiry_check.decide)
                    old_expiry = domain.expiry
                    action, pending, pending_source, pending_at = expiry_check.decide(
                        old_expiry, new_expiry, domain.expiry_pending, domain.expiry_pending_source,
                        domain.expiry_pending_at, datetime.now())
                    if (pending, pending_source, pending_at) != (domain.expiry_pending, domain.expiry_pending_source,
                                                                 domain.expiry_pending_at):
                        domain.expiry_pending, domain.expiry_pending_source, domain.expiry_pending_at = pending, pending_source, pending_at
                        updated_fields += ['expiry_pending', 'expiry_pending_source', 'expiry_pending_at']
                    compare = f"Compare with the registry: python manage.py check_expiry_dates {domain.domain_name}"

                    if action in (expiry_check.FILL, expiry_check.RENEW, expiry_check.CONFIRM):
                        domain.expiry = new_expiry
                        updated_fields.append('expiry')
                        _record_expiry_check(domain, 'ok', source='RDAP')
                        logger.info(
                            f"RDAP update for {domain.domain_name}: expiry changed from {old_expiry} to {new_expiry}"
                        )
                        if action == expiry_check.CONFIRM:
                            moved_earlier_from = old_expiry
                            job_count('regressed')
                            turned_expired = old_expiry >= datetime.now().date() > new_expiry
                            if turned_expired:
                                job_count('turned_expired')
                            logger.warning(
                                f"RDAP gave {domain.domain_name} the same earlier expiry date twice ({old_expiry} -> {new_expiry}): "
                                f"written" + (", it now shows as Expired" if turned_expired else "") + f". {compare}"
                            )
                    elif action == expiry_check.HOLD:
                        _record_expiry_check(domain, 'contradicted')
                        job_count('held')
                        logger.warning(
                            f"RDAP gave {domain.domain_name} an expiry date EARLIER than the one stored ({old_expiry} -> {new_expiry}): "
                            f"the stored date is kept until a second pass confirms it. {compare}"
                        )
                    else:
                        _record_expiry_check(domain, 'ok', source='RDAP')  # the registry says what is stored
                        job_count('unchanged')
            else:
                _record_expiry_check(domain, 'no_date')
                job_count('no_date_in_answer')
                logger.warning(f"No expiration date available for {domain.domain_name}")

            # Update registration date
            if registration_date:
                try:
                    new_registered_at = datetime.strptime(registration_date, '%Y-%m-%d').date()
                except Exception:
                    logger.warning(f"Could not parse registration date '{registration_date}' for {domain.domain_name}")
                    new_registered_at = None

                if new_registered_at:
                    # Convert existing domain_created_at to date if it's a datetime
                    existing_registered_at = domain.domain_created_at
                    if isinstance(existing_registered_at, datetime):
                        existing_registered_at = existing_registered_at.date()
                    
                    if existing_registered_at != new_registered_at:
                        old_registered_at = existing_registered_at
                        domain.domain_created_at = new_registered_at
                        updated_fields.append('domain_created_at')
                        logger.info(
                            f"RDAP update for {domain.domain_name}: registration date changed from {old_registered_at} to {new_registered_at}"
                        )
            else:
                logger.warning(f"No registration date available for {domain.domain_name}")

            # Save only if there are updates
            if updated_fields:
                domain.save(update_fields=updated_fields)
                job_count('updated')
                logger.info(f"Successfully updated {domain.domain_name}: {', '.join(updated_fields)}")

            # Notifications (off until switched on in Connectors > Notifications): they never stop the job. One message
            # per domain and per pass, the most useful: expired, else an earlier date, else close to expiry (grouped
            # with the other domains of the pass).
            statuses = rdap.get_statuses()
            told = expiry_alerts.notify_expired(
                domain, expiry_alerts.registry_level(domain, statuses, timezone.now().date()),
                statuses=statuses, registrar=rdap.get_registrar(), budget=expired_budget)
            if told:
                job_count('alerts_expired')
            elif moved_earlier_from is not None and expiry_alerts.notify_regression(domain, moved_earlier_from):
                told = True
                job_count('alerts_regression')
            if not told:
                expiring.append(domain)

        except Exception as e:
            job_count('errors')
            logger.error(f"Error processing {domain.domain_name}: {str(e)}")

    try:
        job_count('alerts_expiring', expiry_alerts.notify_expiring_batch(expiring))
    except Exception as e:
        logger.error(f"Could not tell about the legitimate domains close to expiry: {e}")


@logged_job("SSL certificate check for monitored sites", logger)
def update_all_ssl_certificates():
    """
    Update SSL certificate information for all monitored sites and for the legitimate domains.
    """
    close_old_connections()
    logger.info("CRON TASK: SSL Certificate Check for Monitored Sites and Legitimate Domains")
    
    from .utils.ssl_checker import update_all_sites_ssl_certificates, update_legitimate_domains_ssl_certificates
    
    success_count = update_all_sites_ssl_certificates()
    logger.info(f"SSL certificate check completed: {success_count} sites updated")
    job_count("sites_updated", success_count)

    checked, updated = update_legitimate_domains_ssl_certificates()
    logger.info(f"SSL certificate check of the legitimate domains: {updated} updated out of {checked} answered")
    job_count("domains_answered", checked)
    job_count("domains_updated", updated)


# Screenshots of web pages, for every module: the client of the `screenshotter` container (a headless browser on its own
# network that refuses everything that is not a public http(s) address) and the keeping of what it answers.
# A screenshot bigger than this is not kept: the service already limits the height of the page it captures
SCREENSHOT_MAX_BYTES = 3 * 1024 * 1024


def screenshots_configured():
    return bool(getattr(settings, 'SCREENSHOT_SERVICE_URL', ''))


def screenshots_kept_per_object():
    return max(1, int(getattr(settings, 'SCREENSHOT_KEEP', 10)))


# Why a capture failed, in a sentence for the person who asked for it. The service answers a failure with one word (see
# screenshotter/reasons.py); the other words are Watcher's own.
CAPTURE_FAILURES = {
    'timeout': "The site did not answer in time.",
    'dns': "The domain name could not be resolved.",
    'refused': "The site refused the connection.",
    'reset': "The site closed the connection.",
    'tls': "The certificate of the site is not valid.",
    'blocked': "The page leads to an address that is not public: the service does not visit it.",
    'redirects': "The page redirects in a loop.",
    'unreachable': "The site could not be reached (name not found, connection refused, or an address that is not public).",
    'address': "This is not an address the service can visit: it must be a public http(s) address.",
    'private': "This address is not a public one: the service only visits public addresses.",
    'too_big': "The capture is too big to keep.",
    'service_down': "The screenshot service did not answer.",
    'service_error': "The screenshot service failed.",
    'other': "The cause is not known: see the log of Watcher.",
}


def capture_failure_message(reason):
    """The sentence an API answers when a capture failed."""
    return f"The screenshot could not be taken. {CAPTURE_FAILURES.get(reason, CAPTURE_FAILURES['other'])}"


def capture_page_result(url):
    """
    The JPEG of a page and why it is missing: (image, None), or (None, reason) when the service is off, refuses the address or
    fails (said in the log). `reason` is a key of CAPTURE_FAILURES.
    """
    if not screenshots_configured():
        return None, 'service_down'
    try:
        # The service is on a private network: no proxy between it and Watcher
        response = requests.post(settings.SCREENSHOT_SERVICE_URL.rstrip('/') + '/screenshot', json={'url': url},
                                 timeout=settings.SCREENSHOT_TIMEOUT, proxies={'http': None, 'https': None})
    except requests.exceptions.RequestException as exc:
        logger.warning(f"Screenshot of {url}: the service did not answer ({type(exc).__name__})")
        return None, 'service_down'
    if response.status_code != 200:
        logger.warning(f"Screenshot of {url}: the service answered {response.status_code} ({response.text[:60]})")
        word = response.text.strip()
        if response.status_code == 400:
            # The service says why it refuses an address; an older one only says "address not allowed"
            return None, (word if word in ('dns', 'private') else 'address')
        # A service older than this version answers "capture failed": no reason to give
        return None, (word if response.status_code == 502 and word in CAPTURE_FAILURES else
                      'other' if response.status_code == 502 else 'service_error')
    if len(response.content) > SCREENSHOT_MAX_BYTES:
        logger.warning(f"Screenshot of {url}: {len(response.content) // 1024} KB, too big to keep")
        return None, 'too_big'
    return response.content, None


def capture_page(url):
    """The JPEG of a page, or None when the service is off, refuses the address or fails (said in the log)."""
    return capture_page_result(url)[0]


def take_screenshot_result(target, target_id, url, user=None):
    """
    Take a screenshot of a page for an object and keep it; only the newest ones of an object are kept. Every capture is a
    visit from Watcher: it is logged with who asked for it.

    :param target: kind of object, `app.model` (e.g. `data_leak.alert`).
    :return: (the Screenshot, None), or (None, why it could not be taken: a key of CAPTURE_FAILURES).
    """
    image, reason = capture_page_result(url)
    if image is None:
        return None, reason
    user = user if getattr(user, 'pk', None) else None
    shot = Screenshot.objects.create(target=target, target_id=target_id, url=url[:1000], image=image, size=len(image),
                                     taken_by=user)
    old = list(Screenshot.objects.filter(target=target, target_id=target_id).values_list('id', flat=True)[screenshots_kept_per_object():])
    if old:
        Screenshot.objects.filter(id__in=old).delete()
    logger.info(f"Screenshot of {url} ({target} #{target_id}) taken by {user.get_username() if user else '-'}")
    return shot, None


def take_screenshot(target, target_id, url, user=None):
    """The Screenshot taken for an object, or None when it could not be taken (see take_screenshot_result)."""
    return take_screenshot_result(target, target_id, url, user)[0]


def forget_screenshots(target, target_id):
    """Delete the screenshots of an object that goes away."""
    Screenshot.objects.filter(target=target, target_id=target_id).delete()
