# coding=utf-8
import os
import subprocess
import json
import logging
import re
import time
from datetime import timedelta
import dns.resolver
import dns.exception
import requests
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.db.models import F, Q
from django.db import close_old_connections, InterfaceError, OperationalError
from connectors.core import get_certstream_config, is_paused
from apscheduler.schedulers.background import BackgroundScheduler
import tzlocal
from .models import Alert, DnsMonitored, DnsTwisted, Subscriber, KeywordMonitored
from common.models import LegitimateDomain
from . import certstream_client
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


def extract_certificate_metadata(message):
    """
    Issuer and SAN of a CertStream certificate_update message. Every field is read defensively: a different payload omits data, never raises.

    :param message: CertStream event (Dict).
    :rtype: dict
    """
    leaf_cert = (message.get('data') or {}).get('leaf_cert') or {}
    chain = (message.get('data') or {}).get('chain') or []

    issuer = None
    if chain:
        issuer_subject = chain[0].get('subject') or {}
        issuer = issuer_subject.get('O') or issuer_subject.get('CN')

    return {
        'issuer': issuer,
        'san_list': leaf_cert.get('all_domains') or None,
    }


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
    Load (and cache) the dangling-DNS provider fingerprint list.

    :rtype: list[dict]
    """
    global _fingerprints_cache
    if _fingerprints_cache is None:
        with open(_FINGERPRINTS_PATH) as fingerprints_file:
            _fingerprints_cache = json.load(fingerprints_file)
    return _fingerprints_cache


def match_fingerprint(cname_target):
    """
    Find the fingerprint entry whose cname_pattern is contained in cname_target.

    :param cname_target: Terminal CNAME hostname (Str) or None.
    :rtype: dict or None
    """
    if not cname_target:
        return None
    for fingerprint in load_dangling_fingerprints():
        if fingerprint['cname_pattern'] in cname_target:
            return fingerprint
    return None


def resolve_cname_chain(subdomain, max_hops=5):
    """
    Follow the CNAME chain for a subdomain up to max_hops, returning the
    terminal target hostname, or None if there is no CNAME record.

    :param subdomain: Subdomain to resolve (Str).
    :param max_hops: Maximum CNAME hops to follow (Int).
    :rtype: str or None
    """
    current = subdomain
    target = None
    for _ in range(max_hops):
        try:
            answer = dns.resolver.resolve(current, 'CNAME')
            target = str(answer[0].target).rstrip('.')
            current = target
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN,
                dns.resolver.NoNameservers, dns.exception.Timeout):
            break
    return target


def check_dangling_status(dns_twisted):
    """
    Resolve a DnsTwisted row's CNAME chain, match it against known
    takeover-able provider fingerprints, and confirm via DNS/HTTP.
    Updates the DnsTwisted row's technical probe fields in place.

    :param dns_twisted: DnsTwisted Object.
    :return: The raw probe verdict: 'ok', 'dangling_suspected', or 'dangling_confirmed' (Str).
    """
    cname_target = resolve_cname_chain(dns_twisted.domain_name)
    fingerprint = match_fingerprint(cname_target)

    new_status = 'ok'
    http_status_code = None
    provider = None

    if fingerprint:
        provider = fingerprint['provider']
        terminal_resolves = True
        try:
            dns.resolver.resolve(cname_target, 'A')
        except (dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
            terminal_resolves = False
        except (dns.resolver.NoAnswer, dns.exception.Timeout):
            pass  # inconclusive at the DNS level, fall through to the HTTP probe

        if not terminal_resolves and fingerprint.get('nxdomain_is_vulnerable'):
            new_status = 'dangling_confirmed'
        else:
            try:
                # The probed host may belong to an attacker: bound the time, refuse redirects, cap the body read.
                response = requests.get(
                    f"https://{dns_twisted.domain_name}",
                    timeout=(3, 5),
                    verify=False,
                    allow_redirects=False,
                    stream=True,
                )
                http_status_code = response.status_code
                body = response.raw.read(_HTTP_BODY_READ_LIMIT, decode_content=True)
                body_text = body.decode('utf-8', errors='ignore')
                if fingerprint['http_body_signature'] in body_text:
                    new_status = 'dangling_confirmed'
                else:
                    new_status = 'ok'
            except requests.exceptions.RequestException:
                new_status = 'dangling_suspected'

    DnsTwisted.objects.filter(pk=dns_twisted.pk).update(
        last_checked_at=timezone.now(),
        cname_target=cname_target,
        provider=provider,
        http_status_code=http_status_code,
    )

    return new_status


DETECTION_TO_ALERT_STATUS = {
    'ok': 'resolved',
    'dangling_suspected': 'suspected',
    'dangling_confirmed': 'confirmed',
}


def evaluate_dangling_subdomain(dns_twisted, source):
    """
    Run check_dangling_status and create or update the subdomain_takeover Alert of the domain.

    Notifies on the first verdict ('pending' to 'suspected') and when the status becomes 'confirmed', not again
    for a flapping subdomain.

    :param dns_twisted: DnsTwisted Object.
    :param source: 'certstream' or 'periodic_recheck' (Str).
    """
    raw_status = check_dangling_status(dns_twisted)
    new_status = DETECTION_TO_ALERT_STATUS[raw_status]

    alert, created = Alert.objects.get_or_create(
        dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
        defaults={'status': Alert.STATUS_PENDING, 'trigger': source},
    )
    previous_status = Alert.STATUS_PENDING if created else alert.status

    if new_status != previous_status:
        Alert.objects.filter(pk=alert.pk).update(status=new_status, trigger=source)
        alert.status = new_status

    newly_confirmed = new_status == Alert.STATUS_CONFIRMED and previous_status != Alert.STATUS_CONFIRMED
    newly_suspected = new_status == Alert.STATUS_SUSPECTED and previous_status == Alert.STATUS_PENDING
    if newly_confirmed or newly_suspected:
        send_dns_finder_notifications(alert)


def track_dangling_subdomain(domain):
    """
    Catalog a subdomain of a monitored root domain for dangling-DNS tracking (a DnsTwisted row and its Alert).

    Nothing is probed here: the CertStream callback has no queue, so blocking it would drop certificates. The
    recheck job verifies the 'pending' rows. The suffix check is strict (not a substring) because this writes rows.

    :param domain: Domain from a CertStream event (Str).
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
            break


@job_log.logged_job("Dangling DNS re-check", logger)
def recheck_dangling_subdomains():
    """
    Re-check every subdomain_takeover Alert that hasn't been triaged as
    resolved/false_positive, to catch takeovers that appear long after the
    subdomain was first discovered.
    """
    close_old_connections()
    logger.info("CRON TASK: Dangling DNS re-check")

    alerts = Alert.objects.filter(source=Alert.SOURCE_SUBDOMAIN_TAKEOVER).exclude(
        status__in=[Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE]
    ).select_related('dns_twisted')

    for alert in alerts:
        try:
            evaluate_dangling_subdomain(alert.dns_twisted, 'periodic_recheck')
            job_log.job_count('rechecked')
            time.sleep(1)  # Rate limiting
        except Exception as e:
            job_log.job_count('errors')
            logger.error(f"Error rechecking dangling subdomain {alert.dns_twisted.domain_name}: {str(e)}")

    logger.info("Dangling DNS re-check completed")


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
    try:
        track_dangling_subdomain(domain)
    except Exception as e:
        logger.error(f"Dangling DNS tracking failed for {domain}: {str(e)}")

    for keyword_id, keyword_name in keywords:
        if keyword_name.lower() in domain and not DnsTwisted.objects.filter(domain_name=domain) and \
                not in_dns_monitored(domain):

            # Check if domain is legitimate before creating alert
            if is_legitimate_domain(domain):
                logger.info(f"Skipping alert for {domain} - domain is in Legitimate Domains")
                continue

            logger.info(f"Keyword {keyword_name} detected in: {domain}")
            cert_metadata = extract_certificate_metadata(message)
            dns_twisted = DnsTwisted.objects.create(
                domain_name=domain, keyword_monitored_id=keyword_id, **cert_metadata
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
        check_dnstwist(dns_monitored)


def check_dnstwist(dns_monitored):
    """
    Runs dnstwist.

    :param dns_monitored: DnsMonitored Object.
    :return:
    """
    logger.info(f'Runs dnstwist for: {dns_monitored.domain_name}')
    logger.info('-----------------------------')
    alerts_list = list()
    filepath_out = "./dns_finder/data/list.json"
    filepath_tlds = "./dns_finder/data/abused_tlds.dict"

    if os.path.exists(filepath_out):
        os.remove(filepath_out)

    subprocess.check_output(map(str, [
        'dnstwist',
        '--registered',
        '--format={}'.format("json"),
        '--output={}'.format(filepath_out),
        '--tld={}'.format(filepath_tlds),
        '{}'.format(dns_monitored.domain_name),
    ]))

    with open('dns_finder/data/list.json') as json_file:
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
    }

    send_app_specific_notifications_group('dns_finder_group', context_data_group, subscribers)

    for alert in alerts:

        context_data_thehive = {
            'alert': alert,
        }

        send_only_thehive_notifications('dns_finder', context_data_thehive, subscribers)
