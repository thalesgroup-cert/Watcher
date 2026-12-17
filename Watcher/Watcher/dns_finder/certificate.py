"""What is kept of the certificate that revealed a detected domain (DnsTwisted.cert_info), and how it is told."""

# A multi-tenant certificate lists hundreds of names: the page shows three
MAX_SANS = 100

_KEYS = ('issuer', 'not_before', 'not_after', 'validity_days', 'serial_number', 'fingerprint', 'wildcard', 'san_list',
         'san_count', 'ct_log', 'seen')


def snapshot(meta):
    """
    The part of the certificate details that is kept.

    :param meta: The result of core.extract_certificate_metadata (Dict).
    :return: The details, or None when the message carried none of the identifying ones.
    :rtype: dict or None
    """
    snap = {key: meta.get(key) for key in _KEYS}
    names = meta.get('san_list') or []
    snap['san_count'] = len(names)
    snap['san_list'] = names[:MAX_SANS] or None
    return snap if any(snap[key] for key in ('issuer', 'not_before', 'serial_number', 'fingerprint')) else None


def _same(a, b):
    """The same certificate: the serial is shared by a precertificate and its final certificate, which differ by hash."""
    for key in ('serial_number', 'fingerprint'):
        if a.get(key) and b.get(key):
            return a[key] == b[key]
    return (a.get('issuer'), a.get('not_before'), a.get('not_after')) == (b.get('issuer'), b.get('not_before'), b.get('not_after'))


def merge(info, meta):
    """
    The cert_info after a certificate was seen for a domain.

    A certificate issued later than the current one replaces it, and the old one is kept as the previous. The same
    certificate again, or an older one, changes nothing.

    :param info: The cert_info the domain has now (Dict or None).
    :param meta: The result of core.extract_certificate_metadata (Dict).
    :return: The new cert_info, or None when there is nothing to write.
    :rtype: dict or None
    """
    new = snapshot(meta)
    if new is None:
        return None
    info = info or {}
    current = info.get('current')
    if not current:
        return {'current': new, 'previous': info.get('previous')}
    if _same(current, new):
        return None
    if (new['not_before'] or '') > (current['not_before'] or ''):
        return {'current': new, 'previous': current}
    return None


def _day(value):
    return (value or '')[:10]


def summary(info, domain=None, defang=lambda text: text):
    """
    The certificate in one short line, for the TheHive alert and the MISP export.

    :param info: The cert_info of a domain (Dict or None).
    :param domain: The domain itself, left out of the other names (Str).
    :param defang: What makes a domain harmless in the text (callable).
    :return: The line, or an empty string when there is no certificate.
    :rtype: str
    """
    current = (info or {}).get('current')
    if not current:
        return ''
    parts = []
    if current.get('issuer'):
        parts.append(f"Issuer {current['issuer']}")
    if current.get('not_before'):
        parts.append(f"issued {_day(current['not_before'])}")
    if current.get('not_after'):
        days = f" ({current['validity_days']} days)" if current.get('validity_days') else ''
        parts.append(f"expires {_day(current['not_after'])}{days}")
    previous = info.get('previous') or {}
    if previous.get('issuer') and previous['issuer'] != current.get('issuer'):
        parts.append(f"previous issuer {previous['issuer']}")
    others = [name for name in (current.get('san_list') or []) if name != domain]
    if others:
        shown = ', '.join(defang(name) for name in others[:5])
        # Names beyond the ones kept are counted too
        more = len(others) + max((current.get('san_count') or 0) - len(current['san_list']), 0) - 5
        parts.append(f"other names {shown}" + (f" (+{more})" if more > 0 else ''))
    return ' · '.join(parts).replace('|', '/')
