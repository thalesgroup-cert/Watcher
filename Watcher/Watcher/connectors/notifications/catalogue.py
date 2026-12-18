"""What every notification says on every channel, and which parts of it a superuser can choose."""
import html
import re
from dataclasses import dataclass, field
from typing import Callable

from django.utils import timezone

from common.utils.text import defang_url

from .template import has_value, resolve

CHANNELS = ('slack', 'citadel', 'thehive', 'email')
# Channels whose message is assembled from fields (email keeps its own HTML layout).
TEXT_CHANNELS = ('slack', 'citadel', 'thehive')
# The connector that carries each channel: its status and health are shown next to the switch.
CHANNEL_CONNECTORS = {'slack': 'slack', 'citadel': 'citadel', 'thehive': 'thehive', 'email': 'smtp'}


@dataclass(frozen=True)
class Field:
    """One line of a message. A channel the field has no line for does not show it."""
    id: str
    label: str
    slack: str | None = None
    citadel: str | None = None
    thehive: str | None = None
    required: bool = False
    # A line that is left out of the message when the value it shows is missing.
    optional: bool = False

    def line(self, channel):
        return getattr(self, channel, None)


@dataclass(frozen=True)
class Layout:
    """Message of one channel: `head`, then one line per selected field, then `tail`. TheHive also has a `title`."""
    head: str
    tail: str = ''
    title: str = ''
    # Slack/Citadel: the title line, written once; `{title_line}` in the head is this text (plain, it is not a link)
    headline: str = ''


@dataclass(frozen=True)
class EmailSpec:
    """Subject of the email (a format string) and a function that builds the sample body with the existing template."""
    subject: str
    sample_body: Callable[[dict], str]


@dataclass(frozen=True)
class NotificationType:
    id: str
    label: str
    module: str
    url_suffix: str
    sample: Callable[[], dict]
    fields: tuple = ()
    layouts: dict = field(default_factory=dict)
    email: EmailSpec | None = None
    thehive_meta: dict = field(default_factory=dict)
    # DNS Finder opens one TheHive alert per alert of a group notification, with its own fixed description.
    thehive_per_alert: Layout | None = None
    # About a monitored website that may have a TheHive case: Slack/Citadel can be kept out of the room once it exists.
    ticket_aware: bool = False
    # A notification that only exists as the grouped form of another one: until someone sets it, it is on or off like that one.
    follows: str | None = None
    # Values from a source nobody vetted (a leak, a feed): defanged on Slack and Citadel, so that no preview visits them.
    defang: tuple = ()
    # Same for a word an admin chose, but only when it looks like a domain (a client would turn it into a link)
    defang_domains: tuple = ()
    # The address `[[...]]` links to instead of the object's page (a breaking news links to its word)
    link_from: str | None = None

    @property
    def channels(self):
        found = [c for c in TEXT_CHANNELS if c in self.layouts]
        if self.email:
            found.append('email')
        return tuple(found)

    def fields_for(self, channel):
        return tuple(f for f in self.fields if f.line(channel) is not None)

    def default_fields(self, channel):
        return [f.id for f in self.fields_for(channel)]


_PLACEHOLDER = re.compile(r'\{([A-Za-z_][\w.]*)\}')
# What the modules put in a message when they have nothing to say.
_NO_VALUE = ('', 'none', 'n/a', 'unknown', '-')


def _is_blank(line, ctx):
    """True when every value a line shows is missing (a line with no value at all is never blank)."""
    names = _PLACEHOLDER.findall(line)
    if not names:
        return False
    for name in names:
        value = resolve(ctx, name)
        if has_value(value) and str(value).strip().lower() not in _NO_VALUE:
            return False
    return True


def stamp():
    """The time shown under the headline of a Slack or Citadel message (server time), e.g. 27 Nov 16:42."""
    return timezone.now().strftime('%d %b %H:%M')


_ENTITY = re.compile(r'&(?!(?:amp|lt|gt|quot|#\d+|#x[0-9a-fA-F]+);)')


def _safe(channel, text):
    """A label for a link: markup escaped, and what a sender already escaped left as it is."""
    # The spaces at each end are kept: they separate a piece of text from the one next to it
    lead = ' ' if text[:1].isspace() else ''
    trail = ' ' if text[-1:].isspace() else ''
    text = lead + ' '.join(text.split()) + trail
    text = _ENTITY.sub('&amp;', text).replace('<', '&lt;').replace('>', '&gt;')
    return text.replace("'", '&#x27;').replace('"', '&quot;') if channel == 'citadel' else text


def link(channel, url, text):
    """`text` (already safe) as a link on Slack or Citadel; the bare text when there is no web address."""
    if not isinstance(url, str) or not url.startswith(('http://', 'https://')):
        return text
    if channel == 'slack':
        return '<' + re.sub(r'[\s<>|]', lambda m: '%%%02X' % ord(m.group()), url) + '|' + text + '>'
    return "<a href='" + html.escape(url, quote=True) + "'>" + text + '</a>'


def _words_block(channel, words):
    """One line per trendy word, each linking to its page in Watcher, with how often it was seen."""
    lines = []
    for word in words:
        label = link(channel, word.get('url'), _safe(channel, str(word['name'])))
        count = str(word.get('occurrences') or '')
        if count:
            label += ': ' + (count if channel == 'slack' else '<strong>' + count + '</strong>')
        lines.append(('• ' if channel == 'slack' else '') + label)
    return '\n'.join(lines)


def _items_block(channel, items):
    """One line per item of a grouped message: its label linking to its page in Watcher, then what it adds."""
    lines = []
    for item in items:
        label = link(channel, item.get('url'), _safe(channel, str(item['label'])))
        if item.get('detail'):
            label += ': ' + _safe(channel, str(item['detail']))
        lines.append(('• ' if channel == 'slack' else '') + label)
    return '\n'.join(lines)


def _health_block(channel, ctx):
    """The problems of a health message: a heading and a line per problem, for Slack or Citadel."""
    slack = channel == 'slack'
    lines = []
    for heading, key in (('New', 'new'), ('Still open', 'still'), ('Recovered', 'recovered')):
        if not ctx.get(key):
            continue
        lines.append(f"*{heading}*" if slack else f"<strong>{heading}</strong>")
        for item in ctx[key]:
            detail = f": {_safe(channel, item['detail'])}" if item.get('detail') else ''
            lines.append(('• ' if slack else '') + _safe(channel, item['title']) + detail)
    return ('\n' if slack else '<br>').join(lines)


def _channel_values(layout, channel, ctx):
    """What only Slack and Citadel need: the title, the list of words, the items of a group."""
    if channel not in ('slack', 'citadel'):
        return {}
    safe = {k: _safe(channel, v) if isinstance(v, str) else v for k, v in ctx.items()}
    out = {}
    if layout.headline:
        out['title_line'] = layout.headline.format(**safe)
    if any(ctx.get(k) for k in ('new', 'still', 'recovered')):
        out['health_text'] = _health_block(channel, ctx)
    if ctx.get('words'):
        out['words_list'] = _words_block(channel, ctx['words'])
    if ctx.get('items'):
        out['items_list'] = _items_block(channel, ctx['items'])
    return out


# In a template, [[...]] is what links to the object in Watcher (the title is plain text)
_MARK = re.compile(r'\[\[(.*?)\]\]', re.DOTALL)


def _apply_marks(channel, template, url, ctx):
    """Turn each [[...]] into a link to `url` on Slack and Citadel, and into its plain text without an address."""
    linked = channel in ('slack', 'citadel') and isinstance(url, str) and url.startswith(('http://', 'https://'))
    if linked:
        # The address goes through str.format with the rest of the template: its braces are doubled
        if channel == 'slack':
            target = re.sub(r'[\s<>|]', lambda m: '%%%02X' % ord(m.group()), url)
        else:
            target = html.escape(url, quote=True)
        target = target.replace('{', '{{').replace('}', '}}')

    def wrap(match):
        inner = match.group(1)
        if not linked:
            return inner
        for name in _PLACEHOLDER.findall(inner):
            if name in ctx:
                ctx[name] = _safe(channel, str(ctx[name]))
        return '<' + target + '|' + inner + '>' if channel == 'slack' else "<a href='" + target + "'>" + inner + '</a>'

    return _MARK.sub(wrap, template)


_DOMAIN_LIKE = re.compile(r'(?:[\w-]+\.)+[a-z]{2,}', re.IGNORECASE)


def render_text(ntype, channel, ctx, selected=None):
    """Message of a type on a text channel. `selected` are the field ids to show (None: every field)."""
    layout = ntype.layouts[channel]
    # Without a link to the object itself, a message links to the page of its module
    ctx = {'object_url': ctx.get('details_url'), 'sent_at': stamp(), 'items_list': '', **ctx}
    if channel in ('slack', 'citadel'):
        ctx.update({key: defang_url(ctx[key]) for key in ntype.defang if ctx.get(key)})
        ctx.update({key: defang_url(ctx[key]) for key in ntype.defang_domains
                    if ctx.get(key) and _DOMAIN_LIKE.fullmatch(str(ctx[key]).strip())})
    ctx.update(_channel_values(layout, channel, ctx))
    ids = ntype.default_fields(channel) if selected is None else selected
    lines = ''.join(f.line(channel) for f in ntype.fields_for(channel)
                    if f.id in ids and not (f.optional and _is_blank(f.line(channel), ctx)))
    text = _apply_marks(channel, layout.head + lines + layout.tail, (ntype.link_from and ctx.get(ntype.link_from)) or ctx.get('object_url'), ctx)
    # One format call over the whole text: values that contain braces are inserted as they are.
    return text.format(**ctx)


def render_title(ntype, ctx):
    """Title of the TheHive alert, from the catalogue layout."""
    return ntype.layouts['thehive'].title.format(**ctx)


_TYPES: dict[str, NotificationType] = {}


def register(*types):
    """Add notification types to the catalogue."""
    for ntype in types:
        _TYPES[ntype.id] = ntype


def find_type(type_id):
    """The notification type of this id, or None."""
    return _TYPES.get(type_id)


def get_type(type_id):
    """The notification type of this id. KeyError: unknown notification."""
    try:
        return _TYPES[type_id]
    except KeyError:
        raise KeyError(f"Notification '{type_id}' not found") from None


def all_types():
    """Every notification type, in the order they were registered."""
    return list(_TYPES.values())
