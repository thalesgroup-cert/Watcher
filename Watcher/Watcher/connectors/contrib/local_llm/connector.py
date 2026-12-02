import requests

DEFINITION = {
    'id': 'local_llm',
    'name': 'Local AI',
    'logo': '🧠',
    'category': 'Artificial Intelligence',
    'description': 'The small model of the llm container. It writes the summaries when no other AI answers.',
    'readonly': False,
    'version': '1.0.0',
    'author': 'Thales CERT',
    'fields': [
        {'name': 'LOCAL_LLM_URL', 'label': 'Base URL', 'type': 'text', 'settings_key': 'LOCAL_LLM_URL', 'required': True, 'placeholder': 'http://llm:8080/v1'},
        {'name': 'LOCAL_LLM_MODEL', 'label': 'Model Name', 'type': 'text', 'settings_key': 'LOCAL_LLM_MODEL', 'required': True, 'placeholder': 'openai/local-model', 'help': 'The model is chosen in the .env: see LOCAL_LLM_HF_REPO.'},
        {'name': 'LOCAL_LLM_KEY', 'label': 'API Key', 'type': 'password', 'settings_key': 'LOCAL_LLM_KEY', 'required': False, 'placeholder': 'Leave empty: the service needs none'},
    ],
}


def probe(base_url):
    """(ready, message): /health answers 200 once the model is loaded, 503 while it loads."""
    root = (base_url or '').rstrip('/')
    root = root[:-3] if root.endswith('/v1') else root
    session = requests.Session()
    session.trust_env = False  # an internal service: never through the proxy
    try:
        response = session.get(f'{root}/health', timeout=5)
    except requests.exceptions.RequestException:
        return False, 'The local AI does not answer. It downloads its model (about 500 MB) at the first start: wait, then check the llm container.'
    if response.status_code == 200:
        return True, 'The local AI is ready.'
    if response.status_code == 503:
        return False, 'The local AI is loading its model.'
    return False, f'The local AI answered {response.status_code}.'


def health_check(plain):
    ready, message = probe(plain('LOCAL_LLM_URL'))
    return {'success': ready, 'message': message}
