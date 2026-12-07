import requests

DEFINITION = {
    'id': 'first_epss',
    'name': 'FIRST EPSS',
    'logo': '📈',
    'category': 'Threat Intelligence',
    'description': 'EPSS scores of FIRST.org: the probability that a CVE is exploited in the next 30 days, read once a day. Leave the URL empty to switch it off.',
    'readonly': False,
    'version': '1.0.0',
    'author': 'Thales CERT',
    'fields': [
        {'name': 'CYBER_WATCH_EPSS_API_URL', 'placeholder': 'https://api.first.org/data/v1/epss', 'label': 'EPSS API URL', 'type': 'text', 'settings_key': 'CYBER_WATCH_EPSS_API_URL', 'required': False, 'default': 'https://api.first.org/data/v1/epss'},
    ],
}


def health_check(plain):
    url = plain('CYBER_WATCH_EPSS_API_URL')
    if not url:
        return {'success': False, 'message': 'EPSS API URL not configured (CVEs get no EPSS score)'}
    # A well-known CVE: the answer holds its score when the service works. The service is sometimes slow: two tries, 10 s each.
    reason = ''
    for _ in range(2):
        try:
            resp = requests.get(url, params={'cve': 'CVE-2021-44228'}, timeout=10)
        except requests.exceptions.Timeout:
            reason = 'No answer from the EPSS service in 10 seconds (slow, or blocked by a firewall or a proxy)'
            continue
        except requests.exceptions.RequestException as exc:
            reason = f'The EPSS service cannot be reached: {exc}'
            continue
        if resp.status_code == 429:
            return {'success': False, 'message': 'HTTP 429: the EPSS service limits its requests, try again in a few minutes'}
        if resp.status_code != 200:
            return {'success': False, 'message': f'HTTP {resp.status_code} from the EPSS service'}
        try:
            has_score = bool(resp.json().get('data'))
        except ValueError:
            has_score = False
        if not has_score:
            return {'success': False, 'message': 'The EPSS service answered without a score (not the expected format)'}
        return {'success': True, 'message': f'EPSS API reachable at {url}'}
    return {'success': False, 'message': reason}
