# coding=utf-8
import functools
import io
import os
import shutil
import subprocess
import tempfile
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone as dt_timezone
import dns.resolver
import dns.exception
import requests
import urllib3
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.db.models import Case, F, IntegerField, Q, When
from django.db import close_old_connections, InterfaceError, OperationalError
from connectors.core import get_certstream_config, get_thehive_config, is_paused
from connectors.notifications import is_enabled
from apscheduler.schedulers.background import BackgroundScheduler
import tzlocal
from .models import Alert, DnsMonitored, DnsTwisted, Subscriber, KeywordMonitored
from common.models import LegitimateDomain
from . import certstream_client, certificate
from common.core import send_app_specific_notifications
from common.core import send_app_specific_notifications_group
from common.core import send_only_thehive_notifications
from common.utils import job_log

# Configure logger
logger = logging.getLogger('watcher.dns_finder')

MONITORED_CACHE_TTL = 30
_monitored_cache = {'expires': 0.0, 'roots': (), 'keywords': (), 'generation': 0}


def invalidate_monitored_cache(**kwargs):
    """Forget the cached monitored domains and keywords (also used as a signal receiver)."""
    _monitored_cache['generation'] += 1
    _monitored_cache['expires'] = 0.0


def get_monitored():
    """
    Monitored corporate domains and keywords, cached for MONITORED_CACHE_TTL seconds.

    :return: ((id, domain_name), ...) and ((id, name), ...) (Tuple of tuples).
    """
    cache = _monitored_cache
    now = time.monotonic()
    if now >= cache['expires']:
        generation = cache['generation']
        cache['roots'] = tuple(DnsMonitored.objects.values_list('id', 'domain_name'))
        cache['keywords'] = tuple(KeywordMonitored.objects.values_list('id', 'name'))
        if cache['generation'] == generation:  # not invalidated while it was being read
            cache['expires'] = now + MONITORED_CACHE_TTL
    return cache['roots'], cache['keywords']


def start_scheduler():
    """Schedule the jobs: dnstwist every 2 hours, CertStream every hour, the dangling-subdomain recheck every 6 hours."""
    scheduler = BackgroundScheduler(timezone=str(tzlocal.get_localzone()))
    # Tells the Scheduled jobs page when each job runs next
    from common.utils.job_log import register_scheduler
    register_scheduler(scheduler)
    scheduler.add_job(main_dns_twist, 'cron', day_of_week='mon-sun', hour='*/2', id='main_dns_twist',
                      max_instances=10,
                      replace_existing=True)
    scheduler.add_job(main_certificate_transparency, 'cron', day_of_week='mon-sun', hour='*/1',
                      id='main_certificate_transparency',
                      max_instances=1,
                      replace_existing=True)
    scheduler.add_job(recheck_dangling_subdomains, 'cron', day_of_week='mon-sun', hour='*/6',
                      id='recheck_dangling_subdomains',
                      max_instances=1,
                      replace_existing=True)

    scheduler.add_job(check_threats_with_suspicious, 'cron', day_of_week='mon-sun', minute='*/10',
                      id='check_threats_with_suspicious',
                      max_instances=1,
                      replace_existing=True)

    scheduler.start()


def in_dns_monitored(domain):
    """
    Check if domain is a subdomain of one domain of the DnsMonitored list.

    :param domain: Domain to search (Str).
    :rtype: bool
    """
    is_in = False
    for dns_monitored in DnsMonitored.objects.all():
        if dns_monitored.domain_name in domain:
            is_in = True
    return is_in


def is_legitimate_domain(domain):
    """
    Check if domain or its parent domain is in the Legitimate Domains list.
    
    :param domain: Domain to check (Str).
    :rtype: bool
    """
    # Get all legitimate domains
    legitimate_domains = LegitimateDomain.objects.values_list('domain_name', flat=True)
    
    # Check exact match
    if domain in legitimate_domains:
        logger.info(f"Domain {domain} is in Legitimate Domains (exact match)")
        return True
    
    # Check if any legitimate domain is the parent of this domain
    for legit_domain in legitimate_domains:
        if domain.endswith('.' + legit_domain) or domain == legit_domain:
            logger.info(f"Domain {domain} is a subdomain of legitimate domain {legit_domain}")
            return True
    
    return False


def clean_wildcard_domain(domain):
    """Remove leading ``*.`` from domain names."""
    if domain.startswith('*.'):
        return domain[2:]
    return domain


def _iso(timestamp):
    """A CertStream epoch as an ISO date in UTC, or None."""
    try:
        return datetime.fromtimestamp(float(timestamp), tz=dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _organisation(name):
    """The organisation of a certificate name (issuer or subject), else its common name."""
    return (name.get('O') or name.get('CN')) if isinstance(name, dict) else None


def extract_certificate_metadata(message):
    """
    What a CertStream certificate_update message says about its certificate. Every field is read defensively: a different
    payload omits data, never raises, and nothing here touches the network.

    :param message: CertStream event (Dict).
    :return: issuer, san_list, not_before, not_after (ISO, UTC), validity_days, serial_number, fingerprint (SHA-256, else SHA-1),
        wildcard, ct_log (name of the log) and seen (ISO, UTC); None for what is missing.
    :rtype: dict
    """
    data = message.get('data') or {}
    leaf_cert = data.get('leaf_cert') or {}
    chain = data.get('chain') or []

    # The leaf names its issuer; the chain is what older servers sent
    issuer = _organisation(leaf_cert.get('issuer')) or (_organisation(chain[0].get('subject')) if chain and isinstance(chain[0], dict) else None)
    names = leaf_cert.get('all_domains') or None
    not_before, not_after = leaf_cert.get('not_before'), leaf_cert.get('not_after')
    try:
        validity_days = round((float(not_after) - float(not_before)) / 86400)
    except (TypeError, ValueError):
        validity_days = None
    common_name = (leaf_cert.get('subject') or {}).get('CN') if isinstance(leaf_cert.get('subject'), dict) else None

    return {
        'issuer': issuer,
        'san_list': names,
        'not_before': _iso(not_before),
        'not_after': _iso(not_after),
        'validity_days': validity_days,
        'serial_number': leaf_cert.get('serial_number') or None,
        'fingerprint': leaf_cert.get('sha256') or leaf_cert.get('fingerprint') or leaf_cert.get('sha1') or None,
        'wildcard': any(str(name).startswith('*.') for name in [common_name, *(names or [])] if name),
        'ct_log': (data.get('source') or {}).get('name') if isinstance(data.get('source'), dict) else None,
        'seen': _iso(data.get('seen')),
    }


def store_certificate(dns_twisted, cert_metadata):
    """
    Keep the certificate seen for a known domain: the first one, or a more recent one that pushes the current one to
    the previous. Nothing is written when nothing changes. No network, and a single UPDATE: it runs in the CertStream callback.

    :param dns_twisted: The detected domain (DnsTwisted).
    :param cert_metadata: The result of extract_certificate_metadata, or a function that returns it, or None.
    """
    meta = cert_metadata() if callable(cert_metadata) else cert_metadata
    merged = certificate.merge(dns_twisted.cert_info, meta) if meta else None
    if merged is None:
        return
    fields = {'cert_info': merged}
    if dns_twisted.keyword_monitored_id:
        # What the Insights read: the issuer of the certificate seen last
        fields.update(issuer=merged['current']['issuer'], san_list=meta['san_list'])
    DnsTwisted.objects.filter(pk=dns_twisted.pk).update(**fields)
    dns_twisted.cert_info = merged


_FINGERPRINTS_PATH = "./dns_finder/data/dangling_fingerprints.json"
_fingerprints_cache = None

# Maximum number of body bytes read from a (possibly attacker-controlled)
# dangling-subdomain HTTP probe before matching the fingerprint signature.
_HTTP_BODY_READ_LIMIT = 65536

# Strict hostname validation for domains coming from CertStream certificate
# CN fields, before they are used to build a DB row and an HTTPS URL.
_HOSTNAME_REGEX = re.compile(
    r"^(?=.{1,253}$)([a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$"
)


def load_dangling_fingerprints():
    """
    Load the provider fingerprints once.

    A pattern uses '*' for one label, and a signature starting with 're:' is a regex.

    :rtype: list[dict]
    """
    global _fingerprints_cache
    if _fingerprints_cache is None:
        with open(_FINGERPRINTS_PATH) as fingerprints_file:
            _fingerprints_cache = json.load(fingerprints_file)
    return _fingerprints_cache


_pattern_cache = {}


def _pattern_regex(pattern):
    """Compile a CNAME pattern so that only a whole label suffix matches."""
    compiled = _pattern_cache.get(pattern)
    if compiled is None:
        body = r'[a-z0-9-]+'.join(re.escape(part) for part in pattern.lower().split('*'))
        compiled = _pattern_cache[pattern] = re.compile(r'(?:^|\.)' + body + r'$')
    return compiled


def match_fingerprint(cname_target):
    """
    Find the provider whose pattern ends the CNAME target, so a lookalike name cannot match.

    :param cname_target: A CNAME hostname (Str) or None.
    :rtype: dict or None
    """
    if not cname_target:
        return None
    target = cname_target.lower().rstrip('.')
    for fingerprint in load_dangling_fingerprints():
        if any(_pattern_regex(pattern).search(target) for pattern in fingerprint['cname_patterns']):
            return fingerprint
    return None


def provider_fingerprint(provider):
    """
    Find a fingerprint by provider name, to read its exploitability.

    :param provider: Provider name (Str) or None.
    :rtype: dict or None
    """
    return next((f for f in load_dangling_fingerprints() if f['provider'] == provider), None)


# Short delays, so one slow resolver cannot hold the whole re-check
_DNS_TIMEOUT = 3.0
_DNS_LIFETIME = 8.0
_MAX_CNAME_HOPS = 5


class Inconclusive(Exception):
    """A probe that could not tell. It must not change any status."""


def _build_resolver():
    """
    DNS resolver for the probes. A public one avoids the internal DNS view.

    :rtype: dns.resolver.Resolver
    """
    configured = list(getattr(settings, 'DANGLING_DNS_RESOLVERS', None) or [])
    resolver = None
    if configured:
        try:
            resolver = dns.resolver.Resolver(configure=False)
            resolver.nameservers = configured
        except (ValueError, dns.exception.DNSException) as e:
            logger.error(f"DANGLING_DNS_RESOLVERS ignored ({e}): the system resolver is used")
            resolver = None
    if resolver is None:
        resolver = dns.resolver.Resolver()
    resolver.timeout = _DNS_TIMEOUT
    resolver.lifetime = _DNS_LIFETIME
    return resolver


def _dns_resolve(name, rdtype):
    """
    Resolve a record, and retry over TCP when UDP times out.

    :param name: Name to look up (Str).
    :param rdtype: Record type, 'CNAME' or 'A' (Str).
    :raises: dns.resolver exceptions, NXDOMAIN and NoAnswer included.
    """
    resolver = _build_resolver()
    try:
        return resolver.resolve(name, rdtype)
    except dns.exception.Timeout:
        return resolver.resolve(name, rdtype, tcp=True)


def resolve_cname_hops(subdomain, max_hops=_MAX_CNAME_HOPS):
    """
    Follow the CNAME chain and return every target, so each hop can be matched.

    :param subdomain: Subdomain to resolve (Str).
    :param max_hops: Hops to follow, a longer chain is logged (Int).
    :raises Inconclusive: on a DNS failure, which is not the same as no CNAME.
    :rtype: list[str]
    """
    hops = []
    current = subdomain
    for _ in range(max_hops):
        try:
            answer = _dns_resolve(current, 'CNAME')
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
            return hops
        except dns.exception.DNSException as e:
            raise Inconclusive(f"DNS lookup of {current} failed: {type(e).__name__}") from e
        current = str(answer[0].target).rstrip('.')
        hops.append(current)
    try:
        _dns_resolve(current, 'CNAME')
    except dns.exception.DNSException:
        pass  # The chain is complete.
    else:
        logger.warning(f"The CNAME chain of {subdomain} is longer than {max_hops} hops: only the first {max_hops} are checked")
    return hops


def resolve_cname_chain(subdomain, max_hops=_MAX_CNAME_HOPS):
    """
    Return the last CNAME target, or None when there is no CNAME.

    :param subdomain: Subdomain to resolve (Str).
    :param max_hops: Hops to follow (Int).
    :raises Inconclusive: on a DNS failure.
    :rtype: str or None
    """
    hops = resolve_cname_hops(subdomain, max_hops)
    return hops[-1] if hops else None


# A proxy or a failing server says nothing about the subdomain
_INCONCLUSIVE_HTTP_STATUS = (407, 502, 503)
_PROXY_HEADERS = ('Via', 'X-Cache')
# Weakest to strongest, so the strongest hop wins
_VERDICT_RANK = ('ok', 'inconclusive', 'dangling_suspected', 'dangling_confirmed')


def _probe_proxies(url):
    """
    Pick the proxies of the HTTP probe from DANGLING_PROBE_PROXY.

    :param url: URL about to be probed (Str).
    :return: The proxies for requests, and the proxy URL in use or None.
    """
    mode = (getattr(settings, 'DANGLING_PROBE_PROXY', 'env') or 'env').strip()
    if mode == 'direct':
        return {'http': None, 'https': None}, None
    if mode != 'env':
        return {'http': mode, 'https': mode}, mode
    return None, requests.utils.select_proxy(url, requests.utils.get_environ_proxies(url))


def _has_signature(body, signatures):
    """Check the page for a signature, as plain text or as a 're:' regex."""
    return any(re.search(s[3:], body) if s.startswith('re:') else s in body for s in signatures)


class _HttpProbe:
    """One HTTP probe per subdomain, shared by every hop. It tries https, then http."""

    def __init__(self, subdomain):
        self.subdomain = subdomain
        self.requested = False
        self._answers = {}

    def _fetch(self, scheme):
        """Request one scheme. A failed connection returns {'error': ...} instead of raising."""
        url = f"{scheme}://{self.subdomain}"
        proxies, proxy_in_use = _probe_proxies(url)
        self.requested = True
        response = None
        try:
            # The host may be hostile, so bound the time, the redirects and the body size.
            response = requests.get(url, timeout=(3, 5), verify=False, allow_redirects=False, stream=True, proxies=proxies)
            body = response.raw.read(_HTTP_BODY_READ_LIMIT, decode_content=True)
            return {
                'status': response.status_code,
                'body': body.decode('utf-8', errors='ignore'),
                # Providers send Via and X-Cache too, so they only count behind our proxy
                'via_proxy': bool(proxy_in_use) and any(h in response.headers for h in _PROXY_HEADERS),
            }
        except requests.exceptions.ProxyError as e:
            raise Inconclusive(f"proxy error for {url}") from e
        except requests.exceptions.RequestException as e:
            return {'error': type(e).__name__}
        except urllib3.exceptions.HTTPError as e:
            # Reading response.raw bypasses the error wrappers of requests
            raise Inconclusive(f"reading the answer of {url} failed: {type(e).__name__}") from e
        finally:
            if response is not None:
                response.close()

    def _answer(self, scheme):
        if scheme not in self._answers:
            self._answers[scheme] = self._fetch(scheme)
        return self._answers[scheme]

    def look(self, signatures):
        """
        Look for the provider signature on https, then on http.

        :param signatures: The provider's "not claimed" signatures (list).
        :raises Inconclusive: when nothing answers, or only a proxy or a failing server does.
        :return: 'signature', 'weak' or 'clean', then the HTTP status.
        """
        answers = [self._answer('https')]
        if 'error' in answers[0] or not _has_signature(answers[0]['body'], signatures):
            answers.append(self._answer('http'))
        usable = [a for a in answers if 'error' not in a]
        for answer in usable:
            if _has_signature(answer['body'], signatures):
                return 'signature', answer['status']
        if not usable:
            raise Inconclusive(f"{self.subdomain} does not answer ({answers[0]['error']})")
        answer = usable[0]
        # Without the signature, these answers prove nothing
        if answer['status'] in _INCONCLUSIVE_HTTP_STATUS:
            raise Inconclusive(f"HTTP {answer['status']} from {self.subdomain}")
        if answer['via_proxy']:
            raise Inconclusive(f"answer of the proxy for {self.subdomain}")
        return ('weak' if answer['status'] == 404 else 'clean'), answer['status']


def _judge_hop(hop, fingerprint, probe):
    """
    Judge one provider hop. Only a signature, or NXDOMAIN where flagged, confirms.

    A weak sign gives suspected, and an informational provider never goes above it.

    :raises Inconclusive: on a DNS failure other than NXDOMAIN, or when the probe cannot tell.
    :return: The verdict, and the HTTP status code or None.
    """
    top = 'dangling_suspected' if fingerprint.get('informational') else 'dangling_confirmed'
    try:
        _dns_resolve(hop, 'A')
    except dns.resolver.NXDOMAIN:
        return (top if fingerprint.get('nxdomain_is_vulnerable') else 'dangling_suspected'), None
    except dns.resolver.NoAnswer:
        pass  # The name exists, so the HTTP probe decides
    except dns.exception.DNSException as e:
        raise Inconclusive(f"DNS lookup of {hop} failed: {type(e).__name__}") from e
    kind, status = probe.look(fingerprint.get('http_body_signatures', []))
    return {'signature': top, 'weak': 'dangling_suspected', 'clean': 'ok'}[kind], status


def _judge_chain(dns_twisted, candidates):
    """
    Return the strongest verdict of the chain, from one shared HTTP probe.

    :param candidates: The (hop, fingerprint) pairs, in chain order.
    :return: The verdict, its provider, and the HTTP status code or None.
    """
    probe = _HttpProbe(dns_twisted.domain_name)
    best = None
    for hop, fingerprint in candidates:
        try:
            verdict, status = _judge_hop(hop, fingerprint, probe)
        except Inconclusive as e:
            logger.info(f"Dangling DNS probe inconclusive for {dns_twisted.domain_name} ({hop}): {e}")
            verdict, status = 'inconclusive', None
        if best is None or _VERDICT_RANK.index(verdict) > _VERDICT_RANK.index(best[0]):
            best = (verdict, fingerprint['provider'], status)
    dns_twisted.http_probed = probe.requested
    return best


def check_dangling_status(dns_twisted):
    """
    Probe the CNAME chain of a subdomain and store what was found on its row.

    :param dns_twisted: DnsTwisted Object.
    :return: 'ok', 'dangling_suspected', 'dangling_confirmed' or 'inconclusive' (Str).
    """
    dns_twisted.http_probed = False
    try:
        hops = resolve_cname_hops(dns_twisted.domain_name)
    except Inconclusive as e:
        logger.info(f"Dangling DNS probe inconclusive for {dns_twisted.domain_name}: {e}")
        DnsTwisted.objects.filter(pk=dns_twisted.pk).update(last_checked_at=timezone.now())
        return 'inconclusive'
    cname_target = hops[-1] if hops else None
    candidates = [(hop, fingerprint) for hop in hops if (fingerprint := match_fingerprint(hop))]

    verdict, provider, http_status_code = 'ok', None, None
    if candidates:
        verdict, provider, http_status_code = _judge_chain(dns_twisted, candidates)

    update = {'last_checked_at': timezone.now()}
    if verdict != 'inconclusive' or candidates:
        update.update(http_status_code=http_status_code)
        # A later pass that finds no CNAME at all must not erase what an alert was raised on: the target and the provider
        # stay as the evidence, until a pass finds another target
        if cname_target or provider:
            update.update(cname_target=cname_target, provider=provider)
    DnsTwisted.objects.filter(pk=dns_twisted.pk).update(**update)

    return verdict


# A probe only moves an alert forward. Resolved and false positive belong to the analyst.
DETECTION_TO_ALERT_STATUS = {
    'dangling_suspected': 'suspected',
    'dangling_confirmed': 'confirmed',
}
_DANGLING_PROGRESS = ('pending', 'suspected', 'confirmed')


def evaluate_dangling_subdomain(dns_twisted, source):
    """
    Probe a subdomain and move its subdomain_takeover Alert forward, never back.

    An alert closed by an analyst is left alone. It notifies on each move to suspected or confirmed.

    :param dns_twisted: DnsTwisted Object.
    :param source: 'certstream' or 'periodic_recheck' (Str).
    :return: The raw verdict of the probe (Str); the job counts each kind.
    """
    raw_status = check_dangling_status(dns_twisted)
    job_log.job_count(raw_status)
    new_status = DETECTION_TO_ALERT_STATUS.get(raw_status)

    alert, created = Alert.objects.get_or_create(
        dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
        defaults={'status': Alert.STATUS_PENDING, 'trigger': source},
    )
    previous_status = alert.status
    if new_status is None or previous_status not in _DANGLING_PROGRESS:
        return raw_status
    if _DANGLING_PROGRESS.index(new_status) <= _DANGLING_PROGRESS.index(previous_status):
        return raw_status

    Alert.objects.filter(pk=alert.pk).update(status=new_status, trigger=source)
    alert.status = new_status
    send_dns_finder_notifications(alert)
    return raw_status


THEHIVE_CHECK_TTL = 60
THEHIVE_LOCK_TTL = 30
# A TheHive alert created this recently is not searched again: its index may lag behind
THEHIVE_RECENT_MINUTES = 10


# The labels the page shows (the model's choices spell "False Positive")
_STATUS_LABELS = {
    'pending': 'Pending', 'suspected': 'Suspected', 'confirmed': 'Confirmed', 'resolved': 'Resolved',
    'false_positive': 'False positive',
}


def _status_label(status):
    return _STATUS_LABELS.get(status, status)


def _thehive_check_key(alert, status=None):
    return f"dns_finder:thehive_check:{alert.pk}:{status or ''}"


def _drop_thehive_checks(alert):
    cache.delete_many([_thehive_check_key(alert, status) for status in (None, 'suspected', 'confirmed')])


def _thehive_preview(alert, status, parent_domain):
    """The title and severity of the alert that would be created, for the analyst to read before choosing."""
    import copy
    from common.core import manual_thehive_alert
    try:
        # The status is not saved yet: the preview is made for the one the analyst picked
        candidate = copy.copy(alert)
        candidate.status = status or alert.status
        content = manual_thehive_alert(candidate, parent_domain, 'analyst')
    except Exception:
        logger.exception(f"TheHive preview for {alert.dns_twisted.domain_name} failed")
        return None
    return {'title': content['title'], 'severity': content['severity']} if content else None


def _thehive_off_reason(alert):
    """
    Why a TheHive alert cannot be opened for this alert, or None when it can.

    :param alert: Alert Object.
    :return: The reason, or None.
    :rtype: str or None
    """
    cfg = get_thehive_config()
    if not cfg.get('url') or not cfg.get('key') or is_paused('thehive'):
        return 'TheHive is off'
    type_id = 'dns_finder_dangling' if alert.source == Alert.SOURCE_SUBDOMAIN_TAKEOVER else 'dns_finder'
    if not is_enabled(type_id, 'thehive'):
        return 'TheHive is off for this type of alert'
    return None


def thehive_check(alert, status=None):
    """
    Is there a TheHive ticket (alert or case) for this alert, and can one be opened? Kept for a minute, and dropped as
    soon as a ticket is created or commented.

    :param alert: Alert Object.
    :param status: The status the analyst picks, for the preview of the alert (Str).
    :return: ticket ({type, id} or None), can_create (bool), reason (str or None) and preview (title, severity).
    :rtype: dict
    """
    key = _thehive_check_key(alert, status)
    cached = cache.get(key)
    if cached is not None:
        return cached
    from common.utils.update_thehive import find_thehive_ticket, thehive_item_url
    cfg = get_thehive_config()
    if not cfg.get('url') or not cfg.get('key') or is_paused('thehive'):
        return {'ticket': None, 'can_create': False, 'reason': 'TheHive is off', 'preview': None}
    lookup = find_thehive_ticket(alert, cfg['url'], cfg['key'])
    if lookup.item:
        ticket_id = lookup.item.get('_id') or lookup.item.get('id')
        ticket = {'type': lookup.item_type, 'id': ticket_id, 'url': thehive_item_url(cfg['url'], lookup.item_type, ticket_id)}
        result = {'ticket': ticket, 'can_create': False, 'reason': 'A TheHive ticket exists', 'preview': None}
    else:
        reason = _thehive_off_reason(alert)
        preview = _thehive_preview(alert, status, lookup.parent_domain) if reason is None else None
        result = {'ticket': None, 'can_create': reason is None, 'reason': reason, 'preview': preview}
    cache.set(key, result, THEHIVE_CHECK_TTL)
    return result


def _comment_ticket(lookup, comment, cfg):
    from common.utils.update_thehive import add_comment_to_item, thehive_item_url
    item = lookup.item
    item_id = item.get('_id') or item.get('id')
    ok = bool(add_comment_to_item(lookup.item_type, item_id, comment, cfg['url'], cfg['key']))
    return {'action': 'commented' if ok else 'failed',
            'message': 'Ticket commented.' if ok else 'The TheHive comment failed.',
            'url': thehive_item_url(cfg['url'], lookup.item_type, item_id)}


def _created_recently(alert):
    from django.contrib.contenttypes.models import ContentType
    from timeline.models import TimelineEvent
    since = timezone.now() - timedelta(minutes=THEHIVE_RECENT_MINUTES)
    return TimelineEvent.objects.filter(
        content_type=ContentType.objects.get_for_model(alert), object_id=alert.pk,
        timestamp__gte=since, diff__has_key='thehive',
    ).exists()


def _record_manual_creation(alert, username, url=None, note=''):
    from django.contrib.contenttypes.models import ContentType
    from timeline.middleware import get_current_user
    from timeline.models import TimelineEvent
    diff = {'thehive': {'old': None, 'new': f'TheHive alert created manually by {username}'}}
    if url:
        diff['thehive_link'] = {'old': None, 'new': url}
    if note:
        diff['thehive_note'] = {'old': None, 'new': note}
    TimelineEvent.objects.create(
        content_type=ContentType.objects.get_for_model(alert), object_id=alert.pk,
        action=TimelineEvent.ACTION_UPDATED, user=get_current_user(), diff=diff, object_repr=str(alert),
    )


def _create_manual_thehive_alert(alert, comment, cfg, username, note=''):
    from common.core import manual_thehive_alert
    from common.utils import update_thehive
    off = _thehive_off_reason(alert)
    if off:
        return {'action': 'none', 'message': f"{off}, no alert created."}
    lock = f"dns_finder:thehive_create:{alert.pk}"
    # Assumes a cache shared by all requests: one Gunicorn worker, so the local cache is
    if not cache.add(lock, 1, THEHIVE_LOCK_TTL):
        return {'action': 'none', 'message': 'A TheHive alert is already being created.'}
    try:
        # A request that waited for the lock may find the alert of the one before it
        lookup = update_thehive.find_thehive_ticket(alert, cfg['url'], cfg['key'])
        if lookup.item:
            return _comment_ticket(lookup, comment, cfg)
        if _created_recently(alert):
            return {'action': 'none', 'message': 'A TheHive alert was just created.'}
        content = manual_thehive_alert(alert, lookup.parent_domain, username, note)
        if content is None:
            return {'action': 'none', 'message': 'Only a suspected or confirmed alert can be sent.'}
        created = update_thehive.create_new_alert(**content, thehive_url=cfg['url'], api_key=cfg['key'])
        if not created:
            return {'action': 'failed', 'message': 'TheHive did not accept the alert.'}
        url = update_thehive.thehive_item_url(cfg['url'], 'alert', created.get('_id'))
        _record_manual_creation(alert, username, url, note)
        return {'action': 'created', 'message': 'TheHive alert created.', 'url': url}
    finally:
        cache.delete(lock)


def manual_thehive_update(alert, old_status, new_status, username, create=False, note=''):
    """
    Follow an analyst's status change in TheHive. Nobody is notified (no Slack, Citadel or e-mail).

    A ticket (alert or case), found like the automatic alert finds it, gets a comment. Without one, and when `create`
    is set for a suspected or confirmed alert, a TheHive alert is created, with the content of the automatic one.

    :param alert: Alert Object.
    :param old_status: Status before the change (Str).
    :param new_status: Status after the change (Str).
    :param username: The analyst (Str).
    :param create: Create a TheHive alert when there is no ticket (Bool).
    :param note: The analyst's note for the TheHive alert and the activity (Str).
    :return: action ('commented', 'created', 'none' or 'failed'), message and the link of the ticket when there is one.
    :rtype: dict
    """
    from common.utils.update_thehive import find_thehive_ticket

    cfg = get_thehive_config()
    if not cfg.get('url') or not cfg.get('key') or is_paused('thehive'):
        return {'action': 'none', 'message': 'TheHive is off.'}
    if old_status == new_status:
        comment = f"Watcher: sent again by {username}, status {_status_label(new_status)}."
    else:
        comment = f"Watcher: status set to {_status_label(new_status)} by {username} (was {_status_label(old_status)})."
    try:
        lookup = find_thehive_ticket(alert, cfg['url'], cfg['key'])
        if lookup.item:
            return _comment_ticket(lookup, comment, cfg)
        if not create or new_status not in (Alert.STATUS_SUSPECTED, Alert.STATUS_CONFIRMED):
            logger.debug(f"No TheHive case or alert for {alert.dns_twisted.domain_name}: no comment for the status change.")
            return {'action': 'none', 'message': ''}
        return _create_manual_thehive_alert(alert, comment, cfg, username, note)
    except Exception:
        logger.exception(f"TheHive follow-up of the manual status change of {alert.dns_twisted.domain_name} failed")
        return {'action': 'failed', 'message': 'TheHive could not be reached.'}
    finally:
        _drop_thehive_checks(alert)


def track_dangling_subdomain(domain, cert_metadata=None):
    """
    Catalog a subdomain of a monitored domain for the re-check, without probing it.

    The CertStream callback has no queue, so a probe here would drop certificates.

    :param domain: Domain from a CertStream event (Str).
    :param cert_metadata: The certificate details of the event, or a function that returns them (Dict, callable or None).
    """
    if not _HOSTNAME_REGEX.match(domain):
        logger.warning(f"Skipping invalid hostname from CertStream: {domain}")
        return

    for dns_monitored_id, dns_monitored_name in get_monitored()[0]:
        if domain != dns_monitored_name and domain.endswith('.' + dns_monitored_name):
            # domain_name is shared across all 3 sources - may already exist.
            dns_twisted, _ = DnsTwisted.objects.get_or_create(
                domain_name=domain, defaults={'dns_monitored_id': dns_monitored_id}
            )
            Alert.objects.get_or_create(
                dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
                defaults={'status': Alert.STATUS_PENDING, 'trigger': 'certstream'},
            )
            store_certificate(dns_twisted, cert_metadata)
            break


@job_log.logged_job("Dangling DNS re-check", logger)
def recheck_dangling_subdomains():
    """
    Re-check the open takeover alerts, to catch a takeover that appears after the first scan.

    Suspected and confirmed come first, then pending by oldest check. The run stops on its time budget
    and the next one goes on. A recent pending alert without CNAME is skipped.
    """
    close_old_connections()
    logger.info("CRON TASK: Dangling DNS re-check")
    started = time.monotonic()
    budget = settings.DANGLING_RECHECK_MAX_MINUTES * 60
    skip_before = timezone.now() - timedelta(hours=settings.DANGLING_PENDING_RECHECK_HOURS)

    open_alerts = Alert.objects.filter(source=Alert.SOURCE_SUBDOMAIN_TAKEOVER).exclude(
        status__in=[Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE]
    )
    recent_without_cname = Q(status=Alert.STATUS_PENDING, dns_twisted__last_checked_at__gte=skip_before) & (
        Q(dns_twisted__cname_target__isnull=True) | Q(dns_twisted__cname_target='')
    )
    skipped = open_alerts.filter(recent_without_cname).count()
    alerts = list(
        open_alerts.exclude(recent_without_cname).select_related('dns_twisted')
        .annotate(pending_last=Case(When(status=Alert.STATUS_PENDING, then=1), default=0, output_field=IntegerField()))
        .order_by('pending_last', F('dns_twisted__last_checked_at').asc(nulls_first=True), 'pk')
    )
    job_log.job_count('skipped_recent', skipped)

    done = 0
    for alert in alerts:
        if time.monotonic() - started >= budget:
            break
        try:
            evaluate_dangling_subdomain(alert.dns_twisted, 'periodic_recheck')
            job_log.job_count('rechecked')
            if getattr(alert.dns_twisted, 'http_probed', False) is True:
                time.sleep(1)  # Only HTTP requests need a pause
        except Exception as e:
            job_log.job_count('errors')
            logger.error(f"Error rechecking dangling subdomain {alert.dns_twisted.domain_name}: {str(e)}")
        done += 1

    remaining = len(alerts) - done
    job_log.job_count('left_for_next_run', remaining)
    logger.info(
        f"Dangling DNS re-check completed in {time.monotonic() - started:.0f}s: {done} checked, {remaining} left for the next run"
        + (f" (the {settings.DANGLING_RECHECK_MAX_MINUTES} minutes budget is reached)" if remaining else "")
        + f", {skipped} pending without CNAME skipped (checked in the last {settings.DANGLING_PENDING_RECHECK_HOURS} h)"
    )


SUSPICIOUS_BATCH = 50  # domains asked per run: Suspicious allows a few thousand requests an hour
SUSPICIOUS_RECENT_DAYS = 30  # only the threats of the last days are worth asking about
SUSPICIOUS_RECHECK_HOURS = 24  # a domain with no verdict is asked again after this


@job_log.logged_job("Suspicious check", logger)
def check_threats_with_suspicious():
    """Ask Suspicious, the phishing analysis platform, whether the recent threats were already judged in a reported phishing."""
    from common.suspicious import SuspiciousUnavailable, domain_verdict, is_enabled
    close_old_connections()
    if not is_enabled():
        return
    now = timezone.now()
    recent = Alert.objects.filter(created_at__gte=now - timedelta(days=SUSPICIOUS_RECENT_DAYS)).values('dns_twisted_id')
    # Never asked first, then the oldest answer; a verdict already found is kept
    todo = DnsTwisted.objects.filter(pk__in=recent).filter(
        Q(suspicious_checked_at__isnull=True)
        | Q(suspicious_verdict__isnull=True, suspicious_checked_at__lt=now - timedelta(hours=SUSPICIOUS_RECHECK_HOURS))
        | Q(suspicious_verdict='', suspicious_checked_at__lt=now - timedelta(hours=SUSPICIOUS_RECHECK_HOURS))
    ).order_by(F('suspicious_checked_at').asc(nulls_first=True))[:SUSPICIOUS_BATCH]
    for threat in todo:
        try:
            found = domain_verdict(threat.domain_name)
        except SuspiciousUnavailable as exc:
            logger.warning(f"Suspicious not asked: {exc}")
            job_log.job_count('errors')
            break  # not reachable: the next run tries again
        threat.suspicious_checked_at = now
        threat.suspicious_verdict = found['verdict'] if found else None
        analyzed = parse_datetime(found['last_analyzed']) if found and found.get('last_analyzed') else None
        # The database keeps local dates (USE_TZ is off)
        threat.suspicious_analyzed_at = timezone.make_naive(analyzed) if analyzed and timezone.is_aware(analyzed) else analyzed
        threat.save(update_fields=['suspicious_checked_at', 'suspicious_verdict', 'suspicious_analyzed_at'])
        job_log.job_count('found' if found else 'unknown')


def certificate_domains(message):
    """
    Domains a certificate is about: its CN, or its SAN list when it has none (multi-tenant certificates list hundreds of unrelated SANs).
    Lowercased, without the leading ``*.``.

    :param message: CertStream event (Dict).
    :rtype: list[str]
    """
    leaf_cert = (message.get('data') or {}).get('leaf_cert') or {}
    common_name = (leaf_cert.get('subject') or {}).get('CN')
    names = [common_name] if common_name else (leaf_cert.get('all_domains') or [])
    domains = (clean_wildcard_domain(str(name).strip()).lower() for name in names if name)
    return list(dict.fromkeys(domain for domain in domains if domain))


_paused_check = {'at': 0.0, 'value': False}


def certstream_paused():
    """The pause of the connector, looked up at most every 5 seconds: the stream is one message after another."""
    if time.monotonic() - _paused_check['at'] > 5:
        _paused_check.update(at=time.monotonic(), value=is_paused('certstream'))
    return _paused_check['value']


def print_callback(message, context):
    """
    Runs CertStream scan.

    :param message: event from CertStream.
    :param context: parameter from CertStream.
    """
    try:
        if certstream_paused():
            return
        domains = certificate_domains(message)
        keywords = get_monitored()[1] if domains else ()
        for domain in domains:
            scan_certificate_domain(message, domain, keywords)
    except (OperationalError, InterfaceError):
        try:
            close_old_connections()
        except Exception:
            pass 
        raise


def scan_certificate_domain(message, domain, keywords):
    """
    Check one domain of a certificate against the monitored keywords and alert on a match.

    :param message: event from CertStream (Dict).
    :param domain: Domain to check (Str).
    :param keywords: Monitored keywords, as (id, name) tuples (see get_monitored).
    """
    # Read once, and only for a domain that matters: the feed is hundreds of certificates a second
    cert = functools.cache(lambda: extract_certificate_metadata(message))
    try:
        track_dangling_subdomain(domain, cert)
    except Exception as e:
        logger.error(f"Dangling DNS tracking failed for {domain}: {str(e)}")

    for keyword_id, keyword_name in keywords:
        if keyword_name.lower() not in domain:
            continue
        known = DnsTwisted.objects.filter(domain_name=domain).first()
        if known:
            store_certificate(known, cert)
            break
        if not in_dns_monitored(domain):

            # Check if domain is legitimate before creating alert
            if is_legitimate_domain(domain):
                logger.info(f"Skipping alert for {domain} - domain is in Legitimate Domains")
                continue

            logger.info(f"Keyword {keyword_name} detected in: {domain}")
            cert_metadata = cert()
            dns_twisted = DnsTwisted.objects.create(
                domain_name=domain, keyword_monitored_id=keyword_id, issuer=cert_metadata['issuer'],
                san_list=cert_metadata['san_list'], cert_info=certificate.merge(None, cert_metadata),
            )
            alert = Alert.objects.create(dns_twisted=dns_twisted, source=Alert.SOURCE_CERTSTREAM_KEYWORD)
            send_dns_finder_notifications(alert)


def main_certificate_transparency():
    """
    Launch CertStream scan using internal certstream-server-go.
    """
    if is_paused('certstream'):
        logger.info("The certstream connector is paused: nothing to do.")
        return
    certstream_url = get_certstream_config()['url']
    logger.info(f"Starting CertStream monitoring on {certstream_url}")
    try:
        certstream_client.listen_for_events(print_callback, url=certstream_url)
    except Exception as e:
        logger.error(f"CertStream connection failed: {e}")
        raise


@job_log.logged_job("DNS twist scan", logger)
def main_dns_twist():
    """
    Launch dnstwist algorithm.
    """
    for dns_monitored in DnsMonitored.objects.all():
        job_log.job_count('domains')
        try:
            check_dnstwist(dns_monitored)
        except Exception as e:
            # One failing domain must not stop the scan of the others
            logger.error(f"dnstwist failed for {dns_monitored.domain_name}: {e}")


def check_dnstwist(dns_monitored):
    """
    Runs dnstwist.

    :param dns_monitored: DnsMonitored Object.
    :return:
    """
    logger.info(f'Runs dnstwist for: {dns_monitored.domain_name}')
    logger.info('-----------------------------')
    alerts_list = list()
    filepath_tlds = "./dns_finder/data/abused_tlds.dict"

    # The output goes to a temporary directory: the application directory may be read-only.
    tmp_dir = tempfile.mkdtemp(prefix='dnstwist_')
    try:
        filepath_out = os.path.join(tmp_dir, 'list.json')
        subprocess.run([
            'dnstwist',
            '--registered',
            '--format=json',
            f'--output={filepath_out}',
            f'--tld={filepath_tlds}',
            str(dns_monitored.domain_name),
        ], check=True)
        with open(filepath_out) as f:
            raw_output = f.read()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    with io.StringIO(raw_output) as json_file:
        try:
            domains = json.load(json_file)
            for twisted_website_dict in domains:
                twisted_domain = clean_wildcard_domain(twisted_website_dict['domain'])
                dns_ns = False
                dns_a = False
                dns_aaaa = False
                dns_mx = False
                if 'dns_a' in twisted_website_dict:
                    if twisted_website_dict['dns_a'] != ['!ServFail']:
                        dns_a = True
                if 'dns_aaaa' in twisted_website_dict:
                    if twisted_website_dict['dns_aaaa'] != ['!ServFail']:
                        dns_aaaa = True
                if 'dns_mx' in twisted_website_dict:
                    if twisted_website_dict['dns_mx'] != ['!ServFail']:
                        dns_mx = True
                if 'dns_ns' in twisted_website_dict:
                    if twisted_website_dict['dns_ns'] != ['!ServFail']:
                        dns_ns = True
                # Check if there is at least one DNS entry
                if dns_ns or dns_a or dns_aaaa or dns_mx:
                    if twisted_website_dict['domain'] != dns_monitored.domain_name:
                        # Check if domain is legitimate before creating alert
                        if is_legitimate_domain(twisted_domain):
                            logger.info(f"Skipping alert for {twisted_domain} - domain is in Legitimate Domains")
                            continue
                        
                        # If it is a new domain name, we create it
                        if not DnsTwisted.objects.filter(domain_name=twisted_website_dict['domain']):
                            dns_twisted = DnsTwisted.objects.create(domain_name=twisted_website_dict['domain'],
                                                                    dns_monitored=dns_monitored,
                                                                    fuzzer=twisted_website_dict['fuzzer'])
                            alert = Alert.objects.create(dns_twisted=dns_twisted, source=Alert.SOURCE_DNSTWIST)
                            alerts_list.append(alert)

            # Send email alerts
            if len(alerts_list) < 6:
                for alert in alerts_list:
                    send_dns_finder_notifications(alert)
            if len(alerts_list) >= 6:
                send_dns_finder_notifications_group(dns_monitored, len(alerts_list), alerts_list)
        except ValueError:
            logger.error('Decoding JSON has failed')

    logger.info(f"dnstwist: Successfully processed: {dns_monitored.domain_name}")


def send_dns_finder_notifications(alert):
    """
    Notify a DNS Threats alert on Slack, Citadel, TheHive and e-mail: the first three follow the Notifications tab, the e-mail
    goes to the subscribers who ticked it. A subdomain_takeover alert uses the 'dns_finder_dangling' notification.

    :param alert: Alert Object.
    """
    subscribers = Subscriber.objects.all()

    if not alert or not alert.dns_twisted or not alert.dns_twisted.domain_name:
        logger.error(f"Invalid alert object or missing domain_name in dns_twisted for alert: {alert}")
        return

    if alert.source == Alert.SOURCE_SUBDOMAIN_TAKEOVER:
        send_app_specific_notifications('dns_finder_dangling', {'alert': alert}, subscribers)
        return

    context_data = {
        'alert': alert,
        'source': alert.source,
    }

    send_app_specific_notifications('dns_finder', context_data, subscribers)


def send_dns_finder_notifications_group(dns_monitored, alerts_number, alerts):
    """
    Sends grouped notifications to Slack, Citadel, TheHive or Email based on dns_finder_group.
    If the application is TheHive, individual notifications are sent for each alert.

    :param dns_monitored: The DNS Threats Monitored (the domain or keyword the alerts are about).
    :param alerts_number: The total number of alerts in the group.
    :param alerts: The list of individual alerts to be processed and sent to TheHive.
    """
    subscribers = Subscriber.objects.all()

    context_data_group = {
        'dns_monitored': dns_monitored,
        'alerts_number': alerts_number,
        'alerts': alerts,
    }

    send_app_specific_notifications_group('dns_finder_group', context_data_group, subscribers)

    for alert in alerts:

        context_data_thehive = {
            'alert': alert,
        }

        send_only_thehive_notifications('dns_finder', context_data_thehive, subscribers)
