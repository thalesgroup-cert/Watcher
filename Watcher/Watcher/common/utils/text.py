"""Small text helpers shared by the notifications."""


def shorten(text, limit=300):
    """
    A text cut to `limit` characters at most, on a whole word, with an ellipsis. Whitespace is folded to single spaces.

    :param text: The text (Str or None).
    :param limit: The longest result, ellipsis included (Int).
    :return: The text, shortened when it is longer than `limit`; '' for nothing.
    :rtype: str
    """
    text = ' '.join(str(text or '').split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    if not text[limit - 1].isspace() and ' ' in cut:
        cut = cut.rsplit(' ', 1)[0]
    return cut.rstrip(' ,;:.-') + '…'


def defang_url(url):
    """
    An address written so that no client turns it into a link or fetches a preview of it: hxxps://example[.]com/page.
    Used for what comes from a source nobody vetted (a leak, a feed, a suspicious domain).

    :param url: The address (Str or None).
    :return: The defanged text; '' for nothing.
    :rtype: str
    """
    text = str(url or '').strip()
    if text[:7].lower() == 'http://':
        text = 'hxxp://' + text[7:]
    elif text[:8].lower() == 'https://':
        text = 'hxxps://' + text[8:]
    return text.replace('.', '[.]')
