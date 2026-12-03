import requests

DEFINITION = {
    'id': 'suspicious',
    'name': 'Suspicious',
    'logo': '🎣',
    'category': 'Threat Intelligence',
    'description': "Suspicious, the phishing analysis platform of the CERT, read-only: DNS Finder shows when a detected domain was already judged dangerous in a reported phishing, and the Overview shows the phishing reported this week. Needs an account allowed to read through the API. Leave the address empty to switch it off.",
    'readonly': False,
    'version': '1.0.0',
    'author': 'Thales CERT',
    'fields': [
        {'name': 'SUSPICIOUS_URL', 'label': 'Suspicious URL', 'type': 'text', 'placeholder': 'https://suspicious.example.com', 'settings_key': 'SUSPICIOUS_URL', 'required': True, 'default': ''},
        {'name': 'SUSPICIOUS_API_KEY', 'label': 'API token', 'type': 'password', 'placeholder': '9f2b6c1e4a7d03b85e1f6a92c4d7083be5a1f9c2d6e8403b7a5c1d9e2f604b8a', 'settings_key': 'SUSPICIOUS_API_KEY', 'required': True},
        {'name': 'SUSPICIOUS_VERIFY_SSL', 'label': 'Verify SSL', 'type': 'boolean', 'settings_key': 'SUSPICIOUS_VERIFY_SSL', 'required': False, 'default': 'True'},
    ],
}


def health_check(plain):
    url = plain('SUSPICIOUS_URL').rstrip('/')
    key = plain('SUSPICIOUS_API_KEY')
    if not url or not key:
        return {'success': False, 'message': 'Suspicious URL or API token not configured'}
    verify = plain('SUSPICIOUS_VERIFY_SSL').lower() not in ('false', '0', 'no')
    try:
        # The health route of Suspicious is public: a verdict lookup also proves the token and the right to read
        resp = requests.get(f'{url}/api/lookup/', params={'type': 'domain', 'value': 'example.com'},
                            headers={'Authorization': f'Token {key}', 'Accept': 'application/json'}, verify=verify, timeout=5)
        if resp.status_code == 200:
            return {'success': True, 'message': f'Suspicious reachable at {url}, the account can read verdicts'}
        if resp.status_code in (401, 403):
            return {'success': False, 'message': f'HTTP {resp.status_code}: the token is wrong or the account may not read verdicts'}
        return {'success': False, 'message': f'HTTP {resp.status_code}'}
    except Exception as exc:
        return {'success': False, 'message': str(exc)}
