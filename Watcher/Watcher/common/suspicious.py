"""Reading Suspicious, the phishing analysis platform of the CERT. Read only: only a verdict or a count crosses over, never a reporter or a mail."""
import logging

import requests

from connectors.core import get_suspicious_config, is_paused

logger = logging.getLogger(__name__)

TIMEOUT = 5
# What Suspicious calls its verdicts, and what Watcher shows; the other verdicts are not shown (Safe is not a proof of anything)
SHOWN_VERDICTS = {'malicious': 'Dangerous', 'suspicious': 'Suspicious'}


class SuspiciousUnavailable(Exception):
    """Suspicious is not configured, is paused or did not answer: nothing is known, which is not "unknown to Suspicious"."""


def _get(path, params):
    if is_paused('suspicious'):
        raise SuspiciousUnavailable('paused')
    config = get_suspicious_config()
    if not config['url'] or not config['api_key']:
        raise SuspiciousUnavailable('not configured')
    try:
        response = requests.get(
            f"{config['url'].rstrip('/')}{path}", params=params, timeout=TIMEOUT, verify=config['verify_ssl'],
            headers={'Authorization': f"Token {config['api_key']}", 'Accept': 'application/json'},
        )
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        raise SuspiciousUnavailable(str(exc)) from exc


def is_enabled():
    """Configured and not paused (no call is made)."""
    config = get_suspicious_config()
    return bool(config['url'] and config['api_key']) and not is_paused('suspicious')


def domain_verdict(domain):
    """
    The verdict Suspicious already holds for a domain, only when it is worth showing.

    :return: {'verdict': 'Dangerous'|'Suspicious', 'last_analyzed': ISO date} or None (unknown, safe or inconclusive).
    :raises SuspiciousUnavailable: nothing could be asked.
    """
    data = _get('/api/lookup/', {'type': 'domain', 'value': domain})
    verdict = SHOWN_VERDICTS.get(data.get('verdict')) if data.get('known') else None
    return {'verdict': verdict, 'last_analyzed': data.get('last_analyzed')} if verdict else None


def phishing_summary(days=7):
    """
    The phishing reported to Suspicious over the last days, counts only (no subject, no case, no reporter).

    :raises SuspiciousUnavailable: nothing could be asked.
    """
    data = _get('/api/campaigns/summary/', {'days': days})
    return {
        'days': days,
        'messages': data.get('messages', 0),
        'previous_messages': data.get('previous_messages', 0),
        'dangerous': data.get('dangerous', 0),
        'previous_dangerous': data.get('previous_dangerous', 0),
        'dangerous_share': data.get('dangerous_share'),
        'active_campaigns': data.get('active_campaigns', 0),
        'campaigns_total': data.get('campaigns_total', 0),
        'campaigns': [
            {'name': c.get('name', ''), 'messages': c.get('messages', 0), 'dangerous': c.get('dangerous', 0),
             'last_seen': c.get('last_seen'), 'active': bool(c.get('active'))}
            for c in (data.get('campaigns') or [])[:3]
        ],
    }
