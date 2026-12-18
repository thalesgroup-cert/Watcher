import hashlib
import io
import re

from PIL import Image, ImageOps, UnidentifiedImageError
from knox.auth import TokenAuthentication
from rest_framework import exceptions
from rest_framework.authentication import CSRFCheck

# The themes a user can pick, in the order the profile page shows them. The ids and labels are the ones of
# frontend/src/styles/themes.ts: change both together.
THEME_CHOICES = [
    ('light', 'Light'),
    ('paper', 'Paper'),
    ('sunrise', 'Sunrise'),
    ('clay_light', 'Clay Light'),
    ('darkly', 'Darkly'),
    ('clay', 'Clay'),
    ('christmas', 'Christmas'),
    ('graphite', 'Graphite'),
    ('midnight', 'Midnight'),
    ('slate', 'Slate'),
    ('high_contrast', 'High contrast'),
    ('cyber', 'Cyber'),
    ('the_one', 'The One'),
    ('metal', 'Metal'),
]

THEME_IDS = [theme_id for theme_id, _ in THEME_CHOICES]

# How much the themes with a backdrop (Clay) move: the ids of frontend/src/styles/effects.ts.
EFFECT_LEVELS = ('full', 'calm', 'off')
# The preferences of an account are a small JSON document the interface keeps (effects, blocks of the home page...)
MAX_PREFERENCES_BYTES = 8 * 1024

# The avatar a user builds on their profile: a DiceBear style, a seed and options, drawn by the browser.
# The keys of frontend/src/features/auth/avatar.ts: change both together.
AVATAR_STYLES = ('bottts', 'identicon', 'initials', 'avataaars', 'funEmoji', 'thumbs', 'shapes', 'notionists')

MAX_SEED_LENGTH = 64
MAX_OPTIONS = 40
MAX_VALUES_PER_OPTION = 12
_OPTION_KEY = re.compile(r'^[A-Za-z][A-Za-z0-9]{0,39}$')
# A palette colour (hex, no #) or the name of a part ("variant01", "happy").
_OPTION_VALUE = re.compile(r'^[A-Za-z0-9_-]{1,40}$')


def validate_avatar(value):
    """The avatar config to store, or None to go back to the coloured initials. ValueError for anything else."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("The avatar must be an object")
    style = value.get('style')
    if style not in AVATAR_STYLES:
        raise ValueError(f"Unknown avatar style: {style!r}")
    seed = value.get('seed')
    if not isinstance(seed, str) or not seed.strip() or len(seed) > MAX_SEED_LENGTH:
        raise ValueError(f"The seed must be a text of 1 to {MAX_SEED_LENGTH} characters")
    options = value.get('options')
    if options is None:
        options = {}
    if not isinstance(options, dict) or len(options) > MAX_OPTIONS:
        raise ValueError("The options must be an object")
    clean = {}
    for key, values in options.items():
        if not isinstance(key, str) or not _OPTION_KEY.match(key):
            raise ValueError(f"Invalid option name: {key!r}")
        if not isinstance(values, list) or not values or len(values) > MAX_VALUES_PER_OPTION:
            raise ValueError(f"Option '{key}' must be a short list of values")
        if not all(isinstance(v, str) and _OPTION_VALUE.match(v) for v in values):
            raise ValueError(f"Option '{key}' has an invalid value")
        clean[key] = values
    return {'style': style, 'seed': seed, 'options': clean}


# A photo uploaded on the profile: checked, cut square and written again as a small JPEG (what strips its metadata)
UPLOAD_STYLE = 'upload'
AVATAR_MAX_BYTES = 2 * 1024 * 1024
AVATAR_FORMATS = ('JPEG', 'PNG', 'WEBP')
AVATAR_SIZE = 256
AVATAR_MAX_PIXELS = 25_000_000  # a small file can hold a huge picture: it is refused before it is decoded


class InvalidAvatarImage(ValueError):
    """The file is not a photo Watcher accepts."""


def process_avatar_image(raw: bytes) -> bytes:
    """The JPEG to store for an uploaded photo; InvalidAvatarImage when it is too big or not a JPEG, PNG or WebP image."""
    if len(raw) > AVATAR_MAX_BYTES:
        raise InvalidAvatarImage(f"The photo is larger than {AVATAR_MAX_BYTES // (1024 * 1024)} MB")
    try:
        probe = Image.open(io.BytesIO(raw))
        if probe.format not in AVATAR_FORMATS:
            raise InvalidAvatarImage("The photo must be a JPEG, PNG or WebP image")
        if probe.width * probe.height > AVATAR_MAX_PIXELS:
            raise InvalidAvatarImage("The photo is too large in pixels")
        probe.verify()
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        if image.mode in ('RGBA', 'LA', 'P'):
            image = image.convert('RGBA')
            background = Image.new('RGBA', image.size, (255, 255, 255, 255))
            background.alpha_composite(image)
            image = background
        image = ImageOps.fit(image.convert('RGB'), (AVATAR_SIZE, AVATAR_SIZE), Image.LANCZOS)
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise InvalidAvatarImage("The file is not a valid image") from exc
    out = io.BytesIO()
    image.save(out, format='JPEG', quality=85)
    return out.getvalue()


def upload_config(image: bytes) -> dict:
    """What the profile keeps of an uploaded photo: its version, to tell the browser when it changes."""
    return {'style': UPLOAD_STYLE, 'seed': hashlib.sha256(image).hexdigest()[:12], 'options': {}}


def avatar_of(user):
    """The avatar config of a user, or None (no profile, or still the coloured initials)."""
    try:
        return user.profile.avatar or None
    except Exception:
        return None


# The Knox token of the browser is kept in a cookie the page cannot read, so that a script injected in a page cannot steal it.
# `session_active` only tells the page that there is a session (the interface asks for the user when it is there).
KNOX_COOKIE = 'knox_token'
SESSION_COOKIE = 'session_active'


class KnoxCookieAuthentication(TokenAuthentication):
    """
    The Knox token of the httpOnly cookie (without it, the next class reads the `Authorization` header). An unknown cookie
    is a visitor, not a refusal, or it would lock its owner out of the sign-in page. A request that changes something
    must carry the CSRF token, since the browser sends the cookie by itself.
    """

    def authenticate(self, request):
        token = request.COOKIES.get(KNOX_COOKIE)
        if not token:
            return None
        try:
            user_auth = self.authenticate_credentials(token.encode('utf-8'))
        except exceptions.AuthenticationFailed:
            return None
        self.enforce_csrf(request)
        return user_auth

    @staticmethod
    def enforce_csrf(request):
        check = CSRFCheck(lambda request: None)
        check.process_request(request)
        reason = check.process_view(request, None, (), {})
        if reason:
            raise exceptions.PermissionDenied(f'CSRF Failed: {reason}')


def set_auth_cookies(request, response, token):
    """The token cookie and the session indicator, kept as long as the token lives; Secure when the request came in HTTPS."""
    from django.conf import settings
    ttl = settings.REST_KNOX.get('TOKEN_TTL')
    options = {'max_age': int(ttl.total_seconds()) if ttl else None, 'secure': request.is_secure(), 'samesite': 'Strict', 'path': '/'}
    response.set_cookie(KNOX_COOKIE, token, httponly=True, **options)
    response.set_cookie(SESSION_COOKIE, '1', httponly=False, **options)


def clear_auth_cookies(response):
    """Remove the cookies of the session (token and "session active" marker)."""
    for name in (KNOX_COOKIE, SESSION_COOKIE):
        response.delete_cookie(name, path='/', samesite='Strict')
