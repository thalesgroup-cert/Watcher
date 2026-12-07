"""
The proxy of the browser as Playwright wants it: the login of `http://user:password@host:port` goes in keys of its own, the
browser does not read it from the address.
"""
from urllib.parse import unquote, urlsplit


def proxy_settings(url):
    """`{'server': ...}` for a proxy address, plus `username` and `password` (percent-decoded) when it carries a login."""
    if '@' not in url:
        return {'server': url}
    parts = urlsplit(url)
    host = f'[{parts.hostname}]' if ':' in (parts.hostname or '') else (parts.hostname or '')
    settings = {'server': f'{parts.scheme}://{host}' + (f':{parts.port}' if parts.port else '')}
    if parts.username is not None:
        settings['username'] = unquote(parts.username)
        settings['password'] = unquote(parts.password or '')
    return settings
