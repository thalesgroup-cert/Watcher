"""
The notifications about the expiry date of a legitimate domain (all off until a superuser switches them on, in
Connectors > Notifications): a domain close to expiry, a date the registry moved earlier, and a domain that has expired.
"""
import html
import logging
import re

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger('watcher.common')

EXPIRING_DAYS = 30  # the threshold the interface uses for "expiring soon"
EXPIRING = 'legitimate_domain_expiring'
EXPIRING_GROUP = 'legitimate_domain_expiring_group'
REGRESSION = 'legitimate_domain_expiry_regression'
EXPIRED = 'legitimate_domain_expired'

EXPIRED_WINDOW_DAYS = 30  # an alert is sent from the day after the expiry date to this many days after it
GROUP_FROM = 3  # more domains than this in one pass: a single grouped message instead of one each
GROUP_LISTED = 10  # domains named in the grouped message, the closest to expiry first
EXPIRED_MAX_PER_PASS = 5  # alerts per run of the job: the others wait for the next run, so TheHive is not flooded
ACTIVE_ONLY_DAYS = 7  # a date passed this long ago while the registry says only "active": renewal is not confirmed
# Level -> (what the alert says, severity of its TheHive alert). Worse levels come last: one alert per level and date.
EXPIRED_LEVELS = {
    'passed': ('Expiry date passed, renewal not confirmed', 1),
    'expired': ('Expired, not renewed', 2),
    'available': ('Domain available, can be registered by anyone', 3),
}
_RANK = {level: i for i, level in enumerate(EXPIRED_LEVELS, start=1)}
# Letters only, so that "pending delete", "pendingDelete" and "pending-delete" are the same
_GRACE_MARKERS = ('redemption', 'pendingdelete', 'pendingrestore', 'renewperiod', 'expired')


MAX_REGISTRATION_YEARS = 10  # no registry sells a domain for longer: a date further away is not a real expiry date


def implausible_expiry(expiry, today=None):
    """
    A stored expiry date no registration can have (a placeholder such as 2108): a registry that says "not registered" while
    the domain has one contradicts itself, so that answer is not enough to announce that the domain is available.

    :param expiry: Date or None.
    :param today: Date.
    :return: True when the date is further away than the longest registration.
    :rtype: bool
    """
    today = today or timezone.now().date()
    return expiry is not None and (expiry - today).days > 366 * MAX_REGISTRATION_YEARS


def _days_text(days):
    return 'today' if days == 0 else 'tomorrow' if days == 1 else f'in {days} days'


def _checked_text(domain, prefix='expiry'):
    at = getattr(domain, f'{prefix}_checked_at')
    if at is None:
        return 'never'
    hours = max(0, int((timezone.now() - at).total_seconds() // 3600))
    return f"{getattr(domain, f'{prefix}_source') or 'registry'}, " + ('less than an hour ago' if hours < 1 else f'{hours} h ago')


def _details_url(type_id):
    from connectors.notifications import get_type
    return settings.WATCHER_URL.rstrip('/') + '/' + get_type(type_id).url_suffix


def _object_url(path):
    return settings.WATCHER_URL.rstrip('/') + '/#/' + path


def expiring_context(domain, today):
    days = (domain.expiry - today).days
    return {
        'domain_name_sanitized': domain.domain_name.replace('.', '[.]'), 'expiry': domain.expiry.isoformat(),
        'days_left': str(days), 'days_text': _days_text(days), 'checked': _checked_text(domain),
        'details_url': _details_url(EXPIRING), 'object_url': _object_url(f'legitimate_domains?domain={domain.pk}'),
    }


def regression_context(domain, old_expiry, today):
    return {
        'domain_name_sanitized': domain.domain_name.replace('.', '[.]'), 'old_expiry': old_expiry.isoformat(),
        'new_expiry': domain.expiry.isoformat(), 'status_text': 'Expired' if domain.expiry < today else 'Still valid',
        'details_url': _details_url(REGRESSION), 'object_url': _object_url(f'legitimate_domains?domain={domain.pk}'),
    }


def _thehive_comment_text(type_id, ctx):
    if type_id == SITE_EXPIRING:
        lines = ["**[SITE EXPIRY]**", f"*Domain:* {ctx['domain_name_sanitized']}",
                 f"*Expires on:* {ctx['expiry']} ({ctx['days_text']})"]
    else:
        lines = ["**[SITE AVAILABLE]**", f"*Domain:* {ctx['domain_name_sanitized']}",
                 "*Status:* no longer registered, available"]
        if ctx.get('expiry'):
            lines.append(f"*Last expiry date:* {ctx['expiry']}")
    if ctx.get('registrar'):
        lines.append(f"*Registrar:* {ctx['registrar']}")
    lines += [f"*Actions in progress:* {ctx['actions']}", f"*Checked with the registry:* {ctx['checked']}"]
    return "\n".join(lines)


def _comment_thehive(type_id, ctx, site):
    """
    Comment the TheHive case (else alert) of the website's ticket, as the UDRP decision does; never opens an alert.
    True when the comment was added.
    """
    from common.utils.update_thehive import add_comment_to_item, search_thehive_for_ticket_id
    from connectors.core import get_thehive_config, is_paused

    cfg = get_thehive_config()
    if not cfg.get('url') or not cfg.get('key') or is_paused('thehive'):
        logger.debug("TheHive not configured: no comment for %s on %s.", type_id, site.domain_name)
        return False
    comment = _thehive_comment_text(type_id, ctx)
    for item_type in ('case', 'alert'):
        found_type, item = search_thehive_for_ticket_id(site.ticket_id, cfg['url'], cfg['key'], item_type=item_type)
        if item:
            item_id = item.get('_id') or item.get('id')
            ok = add_comment_to_item(found_type, item_id, comment, cfg['url'], cfg['key'])
            if ok:
                logger.info("TheHive comment added on %s %s for %s on %s.", found_type, item_id, type_id, site.domain_name)
            return bool(ok)
    logger.info("No TheHive case/alert found for ticket %s (%s): no comment.", site.ticket_id, site.domain_name)
    return False


def _send(type_id, ctx, domain_name, site=None):
    """
    Every channel the instance switched on for this notification; a failing one does not stop the next. With the
    monitored `site`: Slack/Citadel may stay out of the room when a TheHive case exists (setting of the channel), and
    the TheHive case or alert of its ticket gets a comment when at least one channel is on.
    True when at least one thing went out (Slack, Citadel, the email or the TheHive comment); False only when nothing
    did, so that the next run tries again.
    """
    from common.utils.job_log import report_channel, run_channel
    from common.utils.update_thehive import CASE_SKIPPED, CaseGate
    from common.utils.send_citadel_messages import send_citadel_message
    from common.utils.send_email_notifications import send_email_notifications
    from common.utils.send_slack_messages import send_slack_message
    from connectors.core import get_citadel_config, get_slack_config
    from connectors.notifications import email_subject, get_type, is_enabled, render_message
    from site_monitoring.models import Subscriber

    ntype = get_type(type_id)

    def escaped(channel):
        return escape_for(channel, ctx) if type_id == EXPIRED else ctx

    def slack():
        send_slack_message(render_message(type_id, 'slack', escaped('slack')), get_slack_config()['channel'], app_name=type_id)

    def citadel():
        from common.core import citadel_content
        send_citadel_message(content=citadel_content(type_id, escaped('citadel')),
                             room_id=get_citadel_config()['room_id'], app_name=type_id)

    def email():
        recipients = [s.user_rec.email for s in Subscriber.objects.filter(email=True) if s.user_rec.email]
        if recipients:
            send_email_notifications(email_subject(type_id, ctx), ntype.email.sample_body(ctx), recipients, app_name=type_id)

    def thehive():
        # Only the "expired" notification opens a TheHive alert: a legitimate domain has no ticket to comment
        from common.core import thehive_alert_tags
        from common.utils.update_thehive import create_new_alert
        from connectors.core import get_thehive_config
        from connectors.notifications import render_thehive_title
        cfg = get_thehive_config()
        if not cfg.get('url') or not cfg.get('key'):
            raise RuntimeError('TheHive is not configured')
        data = escaped('thehive')
        created = create_new_alert(
            ticket_id=None, title=render_thehive_title(type_id, data), description=render_message(type_id, 'thehive', data),
            severity=ctx['severity_level'], tlp=ntype.thehive_meta['tlp'], pap=ntype.thehive_meta['pap'],
            tags=thehive_alert_tags('legitimate_domains', {}, cfg['tags']), app_name='legitimate_domains', observables=[],
            customFields=None, comment=None, thehive_url=cfg['url'], api_key=cfg['key'], external_link=ctx['details_url'])
        if not created:
            raise RuntimeError('TheHive did not accept the alert')

    gate = CaseGate(type_id, site.ticket_id) if site is not None else None

    def room_skipped(channel):
        if gate is None or channel not in ('slack', 'citadel'):
            return False
        try:
            return gate.skips(channel)
        except Exception as exc:
            # Any doubt: the room gets the message, as before
            logger.error("Could not check the TheHive case of %s on %s for %s: %s", type_id, channel, domain_name, exc)
            return False

    sent = active = False
    channels = [('slack', slack), ('citadel', citadel), ('email', email)]
    if type_id == EXPIRED:
        channels.append(('thehive', thehive))
    for channel, send in channels:
        try:
            if not is_enabled(type_id, channel):
                continue
            active = True
            if room_skipped(channel):
                report_channel(channel, CASE_SKIPPED)
                logger.info("%s notification not sent on %s for %s: a TheHive case exists.", type_id, channel, domain_name)
                continue
            run_channel(channel, send)
            sent = True
        except Exception as exc:
            logger.error("%s notification on %s failed for %s: %s", type_id, channel, domain_name, exc)

    if site is None or not active or not site.ticket_id:
        return sent
    try:
        commented = _comment_thehive(type_id, ctx, site)
    except Exception as exc:
        logger.error("TheHive comment of %s failed for %s: %s", type_id, domain_name, exc)
        commented = False
    return sent or commented


def is_expiring(domain, today):
    """A domain to tell about: close to expiry, by a date the registry gave lately, and not told for this date yet."""
    if domain.expiry is None or not domain.expiry_confirmed or domain.expiry_alerted == domain.expiry:
        return False
    return 0 <= (domain.expiry - today).days <= EXPIRING_DAYS


def expiring_group_context(domains, today):
    """The grouped message: the domains by days left, the closest first, ten of them named and linked to their page."""
    ordered = sorted(domains, key=lambda d: (d.expiry, d.domain_name))
    items = [{'label': d.domain_name.replace('.', '[.]'), 'url': _object_url(f'legitimate_domains?domain={d.pk}'),
              'detail': f"{_days_text((d.expiry - today).days)} ({d.expiry.isoformat()})"} for d in ordered[:GROUP_LISTED]]
    more = len(ordered) - len(items)
    if more > 0:
        items.append({'label': f'+{more} more', 'url': _details_url(EXPIRING)})
    return {'domains_number': str(len(ordered)), 'items': items, 'details_url': _details_url(EXPIRING),
            'object_url': _details_url(EXPIRING)}


def notify_expiring_batch(domains, today=None):
    """
    Tell about the domains close to expiry found in one pass: one message each, or one for all of them when there are more
    than `GROUP_FROM - 1` (the first pass after the notification is switched on finds the whole stock at once). A domain is
    marked as told only when something went out. Returns the number of domains told.
    """
    from common.models import LegitimateDomain
    today = today or timezone.now().date()
    domains = [d for d in domains if is_expiring(d, today)]
    if len(domains) < GROUP_FROM:
        return sum(1 for d in domains if notify_expiring(d, today))
    try:
        sent = _send(EXPIRING_GROUP, expiring_group_context(domains, today), f'{len(domains)} domains')
    except Exception as exc:
        logger.error("Could not notify that %s legitimate domains expire soon: %s", len(domains), exc)
        return 0
    if not sent:
        return 0
    for domain in domains:
        LegitimateDomain.objects.filter(pk=domain.pk).update(expiry_alerted=domain.expiry)
        domain.expiry_alerted = domain.expiry
    return len(domains)


def notify_expiring(domain, today=None):
    """
    Tell that a domain is close to expiry, once per expiry date. Only a date the registry gave lately counts: a date typed
    by hand may be what is wrong. Returns True when a notification went out.
    """
    from common.models import LegitimateDomain
    today = today or timezone.now().date()
    if not is_expiring(domain, today):
        return False
    try:
        sent = _send(EXPIRING, expiring_context(domain, today), domain.domain_name)
    except Exception as exc:
        logger.error("Could not notify that %s expires soon: %s", domain.domain_name, exc)
        return False
    if sent:
        # Marked only when something went out: with every channel off, switching one on later still alerts
        LegitimateDomain.objects.filter(pk=domain.pk).update(expiry_alerted=domain.expiry)
        domain.expiry_alerted = domain.expiry
    return sent


def notify_regression(domain, old_expiry, today=None):
    """
    Tell that the registry moved the expiry date of a domain earlier (twice the same answer). Only a date that is strictly
    earlier is news. The message also says how close the domain is, so it stands for the "close to expiry" one of this date.
    True when sent.
    """
    from common.models import LegitimateDomain
    today = today or timezone.now().date()
    if domain.expiry is None or old_expiry is None or not domain.expiry < old_expiry:
        return False
    try:
        sent = _send(REGRESSION, regression_context(domain, old_expiry, today), domain.domain_name)
    except Exception as exc:
        logger.error("Could not notify the earlier expiry date of %s: %s", domain.domain_name, exc)
        return False
    if sent and 0 <= (domain.expiry - today).days <= EXPIRING_DAYS:
        LegitimateDomain.objects.filter(pk=domain.pk).update(expiry_alerted=domain.expiry)
        domain.expiry_alerted = domain.expiry
    return sent


SITE_EXPIRING = 'site_domain_expiring'


def _site_actions(site):
    names = [label for flag, label in ((site.takedown_request, 'Takedown requested'), (site.legal_team, 'Legal team'),
                                       (site.blocking_request, 'Blocking requested')) if flag]
    return ', '.join(names) or 'None'


def site_expiring_context(site, today):
    days = (site.domain_expiry - today).days
    return {
        'domain_name_sanitized': site.domain_name.replace('.', '[.]'), 'legitimacy_label': site.get_legitimacy_display() or 'Unknown',
        'expiry': site.domain_expiry.isoformat(), 'days_left': str(days), 'days_text': _days_text(days),
        'registrar': site.registrar, 'actions': _site_actions(site), 'ticket': site.ticket_id,
        'checked': _checked_text(site, prefix='domain_expiry'), 'details_url': _details_url(SITE_EXPIRING),
        'object_url': _object_url(f'website_monitoring?site={site.pk}'),
    }


def notify_site_expiring(site, today=None):
    """
    Tell that the domain of a monitored website is close to expiry, once per expiry date: once it lapses it may become
    available, and the team decides whether to register it. Same conditions as for a legitimate domain: only a date the
    registry gave lately counts. Returns True when a notification went out.
    """
    from site_monitoring.models import Site
    today = today or timezone.now().date()
    if site.domain_expiry is None or not site.domain_expiry_confirmed or site.domain_expiry_alerted == site.domain_expiry:
        return False
    if not 0 <= (site.domain_expiry - today).days <= EXPIRING_DAYS:
        return False
    try:
        sent = _send(SITE_EXPIRING, site_expiring_context(site, today), site.domain_name, site=site)
    except Exception as exc:
        logger.error("Could not notify that the domain of %s expires soon: %s", site.domain_name, exc)
        return False
    if sent:
        Site.objects.filter(pk=site.pk).update(domain_expiry_alerted=site.domain_expiry)
        site.domain_expiry_alerted = site.domain_expiry
    return sent


SITE_AVAILABLE = 'site_domain_available'


def site_was_registered(site):
    """
    The registry has known this domain: it answered with a record (with or without a date) or a registrar was stored.
    A domain that never was registered has nothing to announce when the registry says it does not exist.
    """
    return site.domain_expiry_check in ('ok', 'contradicted', 'no_date') or bool(site.registrar)


def site_available_context(site):
    return {
        'domain_name_sanitized': site.domain_name.replace('.', '[.]'), 'legitimacy_label': site.get_legitimacy_display() or 'Unknown',
        'registrar': site.registrar, 'expiry': site.domain_expiry.isoformat() if site.domain_expiry else None,
        'actions': _site_actions(site), 'ticket': site.ticket_id,
        'checked': _checked_text(site, prefix='domain_expiry'), 'details_url': _details_url(SITE_AVAILABLE),
        'object_url': _object_url(f'website_monitoring?site={site.pk}'),
    }


def notify_site_available(site):
    """Tell that the domain of a monitored website, registered until now, is available. True when it went out."""
    try:
        return _send(SITE_AVAILABLE, site_available_context(site), site.domain_name, site=site)
    except Exception as exc:
        logger.error("Could not notify that the domain of %s is available: %s", site.domain_name, exc)
        return False


def _flat(status):
    return re.sub(r'[^a-z]', '', status.lower())


def _days_since_expiry(domain, today):
    return None if domain.expiry is None else (today - domain.expiry).days


def registry_level(domain, statuses, today):
    """
    What a pass of the registry says about a domain whose date has passed. None when there is nothing to alert yet:
    inside the window (1 to EXPIRED_WINDOW_DAYS days after the date) and with an answer that is sure.

    :param domain: LegitimateDomain, already updated with the answer of this pass.
    :param statuses: The RDAP status values of the answer (list of Str).
    :param today: Date.
    :return: 'passed', 'expired', 'available' or None.
    :rtype: str or None
    """
    from common.utils import registration_actions
    days = _days_since_expiry(domain, today)
    if days is None or not 1 <= days <= EXPIRED_WINDOW_DAYS:
        return None
    if domain.expiry_check == 'not_registered':  # the registry said it twice: see _record_domain_not_registered
        return 'available' if registration_actions.domain_was_registered(domain) else None
    if domain.expiry_check != 'ok' or domain.expiry_source != 'RDAP':
        return None
    flat = [_flat(s) for s in statuses]
    if any(marker in s for s in flat for marker in _GRACE_MARKERS):
        return 'expired'
    if days >= ACTIVE_ONLY_DAYS and ('active' in flat or 'ok' in flat):
        return 'passed'
    return None


def expired_context(domain, level, today, statuses=(), registrar=''):
    headline, severity = EXPIRED_LEVELS[level]
    from common.core import AUTOMATIC_CREATOR
    status_text = ', '.join(statuses) or ('Not registered: the registry does not know the domain' if level == 'available' else '')
    return {
        'domain_name_sanitized': domain.domain_name.replace('.', '[.]'), 'headline': headline, 'severity_level': severity,
        'expiry': domain.expiry.isoformat(), 'days_since': str(_days_since_expiry(domain, today)),
        'rdap_status': status_text, 'registrar': registrar or '', 'source': domain.expiry_source or 'manual',
        'checked': _checked_text(domain), 'created_by': AUTOMATIC_CREATOR, 'details_url': _details_url(EXPIRED),
        'gravity_dot': {'passed': '🟡 ', 'expired': '🟠 ', 'available': '🔴 '}[level],
        'object_url': _object_url(f'legitimate_domains?domain={domain.pk}'),
    }


def escape_for(channel, ctx):
    """The text a registry wrote (registrar, status) made safe for the channel: Slack and Citadel entities, TheHive markdown."""
    from common.core import escape_note
    out = dict(ctx)
    for key in ('registrar', 'rdap_status'):
        if channel in ('slack', 'citadel'):
            out[key] = html.escape(out[key], quote=False)
        elif channel == 'thehive':
            out[key] = escape_note(out[key])
    return out


def notify_expired(domain, level, today=None, statuses=(), registrar='', budget=None):
    """
    Tell that a domain has expired (or may have), once per level and expiry date: "passed", then "expired", then
    "available" can each go out once. `budget` is a one-item list, the alerts left for this run of the job.
    Returns True when a notification went out.
    """
    from common.models import LegitimateDomain
    today = today or timezone.now().date()
    if domain.expiry is None or level not in _RANK:  # no level: nothing to say yet
        return False
    if domain.expired_alerted == domain.expiry and _RANK.get(domain.expired_alerted_as, 0) >= _RANK[level]:
        return False
    if budget is not None and budget[0] <= 0:
        logger.info("Expired alert of %s waits for the next run: %s alerts already sent in this one.", domain.domain_name,
                    EXPIRED_MAX_PER_PASS)
        return False
    try:
        sent = _send(EXPIRED, expired_context(domain, level, today, statuses, registrar), domain.domain_name)
    except Exception as exc:
        logger.error("Could not notify that %s has expired: %s", domain.domain_name, exc)
        return False
    if sent:
        # Marked only when something went out: with every channel off, switching one on later still alerts
        LegitimateDomain.objects.filter(pk=domain.pk).update(expired_alerted=domain.expiry, expired_alerted_as=level)
        domain.expired_alerted, domain.expired_alerted_as = domain.expiry, level
        if budget is not None:
            budget[0] -= 1
    return sent
