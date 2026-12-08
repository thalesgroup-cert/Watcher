import importlib
import logging
import os
import pkgutil
import time

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.utils import timezone
from common.utils.job_log import logged_job, job_count
from functools import lru_cache

logger = logging.getLogger('watcher.connectors')


def record_event(connector_id, kind, ok, message='', subject='', duration=None):
    """
    Keep one thing a connector did. It never raises: a journal that cannot be written must not stop a notification, an
    AI call or a test, which is what it is a journal of.
    """
    try:
        from .models import ConnectorEvent
        ConnectorEvent.objects.create(
            connector_id=connector_id, kind=kind, ok=bool(ok), message=(message or '')[:300],
            subject=(subject or '')[:150], duration=duration,
        )
        old = list(ConnectorEvent.objects.filter(connector_id=connector_id).values_list('pk', flat=True)[ConnectorEvent.KEEP:])
        if old:
            ConnectorEvent.objects.filter(pk__in=old).delete()
    except Exception as exc:
        logger.debug("Could not keep the event of connector '%s': %s", connector_id, exc)

def record_ai_usage(connector_id, ok, prompt_tokens=0, completion_tokens=0, cost=0.0):
    """Add one AI call to the figures of its day. It never raises, like record_event."""
    try:
        from datetime import date, timedelta
        from django.db.models import F
        from .models import AIUsage
        today = date.today()
        row, created = AIUsage.objects.get_or_create(connector_id=connector_id, day=today)
        AIUsage.objects.filter(pk=row.pk).update(
            calls=F('calls') + 1, failed=F('failed') + (0 if ok else 1),
            prompt_tokens=F('prompt_tokens') + int(prompt_tokens or 0), completion_tokens=F('completion_tokens') + int(completion_tokens or 0),
            cost=F('cost') + float(cost or 0),
        )
        if created:
            AIUsage.objects.filter(day__lt=today - timedelta(days=AIUsage.KEEP_DAYS)).delete()
    except Exception as exc:
        logger.debug("Could not keep the usage of connector '%s': %s", connector_id, exc)


# Process-level cache, filled on the first call to _get_registry(): each worker has its own copy, and a race on the
# one-time seed only repeats an upsert.
_REGISTRY = {}
_connectors_seeded = False

_SENSITIVE_SUBSTRINGS = ('password', 'secret', 'token', 'key', 'api_key', '_pw', '_pass')


def _is_sensitive(field_name: str) -> bool:
    lower = field_name.lower()
    return any(s in lower for s in _SENSITIVE_SUBSTRINGS)


def _get_settings_value(field: dict) -> str:
    """Return the settings.py / env fallback value for a field definition."""
    settings_key = field.get('settings_key', '')
    if not settings_key:
        return str(field.get('default', ''))
    # Special case: DATABASES_* keys map to settings.DATABASES['default'][key]
    if settings_key.startswith('DATABASES_'):
        db_key = settings_key[len('DATABASES_'):]  # e.g. 'HOST', 'PORT', 'NAME', 'USER'
        return str(getattr(settings, 'DATABASES', {}).get('default', {}).get(db_key, field.get('default', '')))
    return str(getattr(settings, settings_key, field.get('default', '')))


def _get_fernet() -> Fernet:
    return Fernet(settings.CONNECTORS_ENCRYPTION_KEY)


def connector_encrypt(value: str) -> str:
    """Encrypt a secret with the connectors key (CONNECTORS_ENCRYPTION_KEY)."""
    return _get_fernet().encrypt(value.encode()).decode()


def connector_decrypt(value: str) -> str:
    """The plain text of a value made by connector_encrypt."""
    try:
        return _get_fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        logger.warning(
            'connector_decrypt: decryption failed (CONNECTORS_ENCRYPTION_KEY may have changed) - returning raw value'
        )
        return value


def _get_registry() -> dict:
    if _REGISTRY:
        return _REGISTRY

    import connectors.contrib as contrib_pkg
    contrib_path = os.path.dirname(contrib_pkg.__file__)

    for finder, name, ispkg in pkgutil.iter_modules([contrib_path]):
        if not ispkg:
            continue
        if name.startswith('_'):
            # Documentation-only packages (e.g. contrib/_template) are never
            # auto-registered as real connectors.
            continue
        module_path = f'connectors.contrib.{name}.connector'
        try:
            mod = importlib.import_module(module_path)
            definition = getattr(mod, 'DEFINITION', None)
            health_check = getattr(mod, 'health_check', None)
            if definition and health_check and 'id' in definition:
                _REGISTRY[definition['id']] = {
                    'definition': definition,
                    'health_check': health_check,
                    'module': mod,
                }
                logger.debug("Loaded connector plugin: %s", definition['id'])
        except Exception as exc:
            logger.error("Failed to load connector plugin '%s': %s", name, exc)

    return _REGISTRY


def _ensure_connectors_seeded() -> None:
    """Once per process, fill the fields a connector row does not have yet from settings.py / env, never overwriting a saved one."""
    global _connectors_seeded
    if _connectors_seeded:
        return

    from .models import ConnectorOverride

    registry = _get_registry()
    for connector_id, entry in registry.items():
        definition = entry['definition']
        obj, _ = ConnectorOverride.objects.get_or_create(connector_id=connector_id)
        changed = False
        for field in definition.get('fields', []):
            if field['name'] in obj.overrides:
                continue
            value = _get_settings_value(field)
            if not value:
                continue
            if _is_sensitive(field['name']):
                value = connector_encrypt(value)
            obj.overrides[field['name']] = value
            if field['name'] not in obj.auto_seeded_fields:
                obj.auto_seeded_fields.append(field['name'])
            changed = True
        if changed:
            obj.save()

    _connectors_seeded = True


_environment_warned = set()


def _warn_if_environment_ignored(connector_id: str, field: dict, stored: str) -> None:
    """
    The environment only seeds a connector's fields, the first time Watcher starts: afterwards the value saved in
    Connectors wins. Someone who changes an environment variable and restarts gets no effect and no hint, so say it, once
    per process and field. The names are logged, never the values (a URL can carry credentials), and the fields that
    hold a secret are not compared.
    """
    key = (connector_id, field['name'])
    if key in _environment_warned:
        return
    _environment_warned.add(key)
    env_name = field.get('settings_key', '')
    if not env_name or env_name.startswith('DATABASES_') or _is_sensitive(field['name']):
        return
    from_env = os.environ.get(env_name, '')
    if from_env and from_env != stored:
        logger.warning(f"Connector '{connector_id}', field '{field['name']}': the environment variable {env_name} is set to a value "
                       f"that is not the one saved in Connectors. The saved value is used; change it in Connectors > {connector_id}.")


@lru_cache(maxsize=None)
def litellm_default_api_base(provider: str) -> str:
    """Return the API URL that LiteLLM uses for a provider when no api_base is given, or '' if unavailable."""
    try:
        from litellm.types.utils import LlmProviders
        from litellm.utils import ProviderConfigManager
        info = ProviderConfigManager.get_provider_model_info(model=None, provider=LlmProviders(provider))
        url = (info.get_api_base() if info else None) or ''
    except Exception:
        return ''
    return url


def _resolve_raw(connector_id: str, field: dict) -> str:
    """Return the stored (possibly encrypted) raw value for a field."""
    from .models import ConnectorOverride
    try:
        override = ConnectorOverride.objects.get(connector_id=connector_id)
        stored = override.overrides.get(field['name'])
        if stored is not None:
            _warn_if_environment_ignored(connector_id, field, stored)
            return stored
    except ConnectorOverride.DoesNotExist:
        pass
    # Fallback to settings.py / env
    value = _get_settings_value(field)
    if not value and field.get('litellm_provider'):
        value = litellm_default_api_base(field['litellm_provider'])
    if value and _is_sensitive(field['name']):
        return connector_encrypt(value)
    return value


def is_paused(connector_id: str) -> bool:
    """A paused connector keeps its settings but does nothing until it is resumed."""
    from .models import ConnectorOverride
    return ConnectorOverride.objects.filter(connector_id=connector_id, paused=True).exists()


def set_paused(connector_id: str, paused: bool) -> None:
    """Pause or resume a connector. KeyError: unknown connector. PermissionError: read-only connector."""
    from .models import ConnectorOverride

    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")
    if registry[connector_id]['definition'].get('readonly'):
        raise PermissionError(f"Connector '{connector_id}' is read-only and cannot be paused")
    ConnectorOverride.objects.update_or_create(connector_id=connector_id, defaults={'paused': paused})
    if paused:
        remove_from_llm_fallback_order(connector_id)
    elif is_ready_for_fallback(connector_id):
        add_to_llm_fallback_order(connector_id)


# The local AI (llm container) is always the last resort: it never takes a rank in the fallback chain.
LOCAL_AI = 'local_llm'


def is_connector_configured(connector_id: str) -> bool:
    """Whether every required field of the connector has a value (saved, .env or LiteLLM default)."""
    registry = _get_registry()
    if connector_id not in registry:
        return False
    definition = registry[connector_id]['definition']
    filled_map = {f['name']: bool(_resolve_raw(connector_id, f)) for f in definition.get('fields', [])}
    return _compute_status(definition, filled_map) == 'configured'


def set_llm_fallback_order(connector_ids: list) -> None:
    """
    Replace the whole AI fallback chain: connector_ids[0] gets rank 1, the next rank 2, and so on.
    Every AI connector left out loses its rank and no longer takes part in the fallback.
    ValueError: not a list of distinct ids. KeyError: an id that is not a rankable AI connector.
    """
    from django.db import transaction
    from .contrib.common_llm import LLM_FIELDS
    from .models import ConnectorOverride

    if not isinstance(connector_ids, list) or not all(isinstance(c, str) for c in connector_ids):
        raise ValueError("'order' must be a list of connector ids")
    if len(set(connector_ids)) != len(connector_ids):
        raise ValueError("'order' contains the same connector twice")
    rankable = set(LLM_FIELDS) - {LOCAL_AI}
    unknown = [c for c in connector_ids if c not in rankable or c not in _get_registry()]
    if unknown:
        raise KeyError(f"Not a rankable AI connector: {', '.join(unknown)}")

    with transaction.atomic():
        ConnectorOverride.objects.filter(llm_fallback_order__isnull=False).exclude(
            connector_id__in=connector_ids).update(llm_fallback_order=None)
        for rank, connector_id in enumerate(connector_ids, start=1):
            ConnectorOverride.objects.update_or_create(connector_id=connector_id, defaults={'llm_fallback_order': rank})


def get_llm_fallback_order() -> list:
    """The ranked AI connectors, rank 1 first (configured or not, paused or not)."""
    from .models import ConnectorOverride
    return list(ConnectorOverride.objects.filter(llm_fallback_order__isnull=False)
                .exclude(connector_id=LOCAL_AI)
                .order_by('llm_fallback_order', 'connector_id')
                .values_list('connector_id', flat=True))

def _is_rankable(connector_id: str) -> bool:
    """An AI connector other than the local AI, which is always last and never takes a rank."""
    from .contrib.common_llm import LLM_FIELDS
    return connector_id in LLM_FIELDS and connector_id != LOCAL_AI


def is_ready_for_fallback(connector_id: str) -> bool:
    """
    Whether an AI may take a rank in the fallback order: configured, not paused, and its last test succeeded
    after its configuration last changed.
    """
    from .models import ConnectorHealthCheck, ConnectorOverride
    if not _is_rankable(connector_id) or not is_connector_configured(connector_id) or is_paused(connector_id):
        return False
    check = ConnectorHealthCheck.objects.filter(connector_id=connector_id).first()
    if check is None or not check.healthy or check.checked_at is None:
        return False
    changed_at = (ConnectorOverride.objects.filter(connector_id=connector_id)
                  .values_list('config_changed_at', flat=True).first())
    return changed_at is None or check.checked_at >= changed_at


def add_to_llm_fallback_order(connector_id: str, first: bool = False) -> None:
    """Give an AI a rank: the last one, or the first (the former default AI). Nothing for the default AI or an AI already ranked."""
    from .models import ConnectorOverride
    if not _is_rankable(connector_id):
        return
    if ConnectorOverride.objects.filter(connector_id=connector_id, is_default_llm=True).exists():
        return
    order = get_llm_fallback_order()
    if connector_id in order:
        return
    set_llm_fallback_order([connector_id] + order if first else order + [connector_id])


def remove_from_llm_fallback_order(connector_id: str) -> None:
    """Take an AI out of the fallback order; the ones after it move up one rank."""
    order = get_llm_fallback_order()
    if connector_id in order:
        set_llm_fallback_order([c for c in order if c != connector_id])


def reorder_llm_fallback(connector_ids: list) -> None:
    """
    Put the ranked AIs in another order: the only change made by hand, since an AI joins the order once its test
    succeeds and leaves it when it is paused, changed or fails its test.
    ValueError: not exactly the AIs already ranked.
    """
    current = get_llm_fallback_order()
    if (not isinstance(connector_ids, list) or not all(isinstance(c, str) for c in connector_ids)
            or len(connector_ids) != len(current) or set(connector_ids) != set(current)):
        raise ValueError("'order' must list the ranked AIs, only in another order")
    set_llm_fallback_order(connector_ids)


def set_default_llm(connector_id: str, is_default: bool) -> None:
    """
    Make an AI connector the default AI, or stop it being so. The default AI and the fallback order swap places:
    the former default AI takes rank 1 when it works (the others move down one), the new default AI leaves the order.
    KeyError: not an AI connector.
    """
    from django.db import transaction
    from .contrib.common_llm import LLM_FIELDS
    from .models import ConnectorOverride

    if connector_id not in LLM_FIELDS or connector_id not in _get_registry():
        raise KeyError(f"'{connector_id}' is not an AI connector")

    with transaction.atomic():
        former = (ConnectorOverride.objects.filter(is_default_llm=True)
                  .values_list('connector_id', flat=True).first())
        if is_default:
            if former == connector_id:
                return
            obj, _ = ConnectorOverride.objects.get_or_create(connector_id=connector_id)
            obj.is_default_llm = True
            obj.save()  # takes the mark away from the former default AI
            order = [c for c in get_llm_fallback_order() if c not in (connector_id, former)]
            if former and is_ready_for_fallback(former):
                order.insert(0, former)
            set_llm_fallback_order(order)
        else:
            ConnectorOverride.objects.filter(connector_id=connector_id).update(is_default_llm=False)
            if former == connector_id and is_ready_for_fallback(connector_id):
                add_to_llm_fallback_order(connector_id, first=True)


def _compute_status(definition: dict, filled_map: dict) -> str:
    """configured / partial / disabled, from which required fields are filled (not whether the service answers: see get_connector_health)."""
    required = [f['name'] for f in definition.get('fields', []) if f.get('required', False)]
    if not required:
        return 'configured'
    filled = [name for name in required if filled_map.get(name)]
    if not filled:
        return 'disabled'
    if len(filled) < len(required):
        return 'partial'
    return 'configured'


def _get_override_and_auto_seeded(connector_id: str) -> tuple:
    """Return (overrides dict, auto-seeded field names, is_default_llm, llm_fallback_order)."""
    from .models import ConnectorOverride
    try:
        obj = ConnectorOverride.objects.get(connector_id=connector_id)
        return obj.overrides, set(obj.auto_seeded_fields), obj.is_default_llm, obj.llm_fallback_order
    except ConnectorOverride.DoesNotExist:
        return {}, set(), False, None


def _build_connector_dict(connector_id: str, reveal: bool = False) -> dict:
    registry = _get_registry()
    entry = registry[connector_id]
    definition = entry['definition']
    override_dict, auto_seeded, is_default_llm, llm_fallback_order = _get_override_and_auto_seeded(connector_id)

    fields_out = []
    filled_map = {}
    for field in definition.get('fields', []):
        raw = _resolve_raw(connector_id, field)
        sensitive = _is_sensitive(field['name'])
        filled_map[field['name']] = bool(raw)
        if sensitive and not reveal:
            display_value = '••••••••' if raw else ''
        elif sensitive and reveal:
            display_value = connector_decrypt(raw) if raw else ''
        else:
            display_value = raw

        provider = field.get('litellm_provider')
        from_default = bool(provider) and bool(raw) and field['name'] not in override_dict \
            and raw == litellm_default_api_base(provider)

        fields_out.append({
            'name': field['name'],
            'label': field.get('label', field['name']),
            'type': field.get('type', 'text'),
            'value': display_value,
            'sensitive': sensitive,
            'required': field.get('required', False),
            'placeholder': field.get('placeholder', ''),
            'help': field.get('help', ''),
            'settings_key': field.get('settings_key', field['name']),
            'litellm_provider': field.get('litellm_provider'),
            'from_default': from_default,
            'has_default': bool(provider),
            'overridden': field['name'] in override_dict and field['name'] not in auto_seeded,
        })

    return {
        'id': connector_id,
        'name': definition.get('name', connector_id),
        'logo': definition.get('logo', '🔌'),
        'category': definition.get('category', 'Other'),
        'description': definition.get('description', ''),
        'readonly': definition.get('readonly', False),
        'version': definition.get('version', '1.0.0'),
        'author': definition.get('author', ''),
        'status': _compute_status(definition, filled_map),
        'health': get_connector_health(connector_id),
        'is_default_llm': is_default_llm,
        'llm_fallback_order': llm_fallback_order,
        'paused': is_paused(connector_id),
        'fields': fields_out,
    }


def get_all_connectors() -> list:
    """Every connector, by id, with its masked values, its state and its last health check."""
    _ensure_connectors_seeded()
    return [_build_connector_dict(cid) for cid in sorted(_get_registry().keys())]


def get_connector_by_id(connector_id: str, reveal: bool = False) -> dict:
    """One connector; `reveal` decrypts its secrets. KeyError: unknown connector."""
    _ensure_connectors_seeded()
    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")
    return _build_connector_dict(connector_id, reveal=reveal)


def connector_exists(connector_id: str) -> bool:
    """Whether a connector of this id is registered."""
    return connector_id in _get_registry()


def get_connector_count() -> int:
    """How many connectors are registered."""
    return len(_get_registry())

def _stored_differs(name: str, stored, new) -> bool:
    """Whether a save changes a field: a secret is encrypted anew at each save, so its plain value is compared."""
    if stored and new and _is_sensitive(name):
        return connector_decrypt(stored) != connector_decrypt(new)
    return stored != new

def save_connector_overrides(connector_id: str, fields: dict) -> None:
    """
    Save field overrides for a connector. Sensitive fields are encrypted before storage.
    `fields` is a dict {field_name: plain_value}.
    """
    from .models import ConnectorOverride

    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")

    definition = registry[connector_id]['definition']
    if definition.get('readonly'):
        raise PermissionError(f"Connector '{connector_id}' is read-only and cannot be overridden")
    known_names = {f['name'] for f in definition.get('fields', [])}
    field_defs = {f['name']: f for f in definition.get('fields', [])}

    obj, created = ConnectorOverride.objects.get_or_create(connector_id=connector_id)

    to_store = {}
    for name, value in fields.items():
        if name not in known_names:
            continue
        provider = field_defs[name].get('litellm_provider')
        if provider and value and value == litellm_default_api_base(provider) and name not in obj.overrides:
            continue
        # Untouched masked placeholder - keep the existing stored value as-is.
        if value == '••••••••':
            continue
        # Cleared on purpose: keep the key with an empty value, so it never falls back to settings.py / env again.
        if value in ('', None):
            to_store[name] = ''
            continue
        if _is_sensitive(name):
            to_store[name] = connector_encrypt(value)
        else:
            to_store[name] = value

    changed = any(_stored_differs(name, obj.overrides.get(name), value) for name, value in to_store.items())
    obj.overrides.update(to_store)
    # Any field touched in this save (set or cleared) is now a deliberate
    # human choice, not an auto-seeded settings.py default.
    obj.auto_seeded_fields = [f for f in obj.auto_seeded_fields if f not in to_store]
    if changed:
        obj.config_changed_at = timezone.now()
    obj.save()
    # A changed AI leaves the fallback order until a new test succeeds
    if changed:
        remove_from_llm_fallback_order(connector_id)


def reset_connector_field(connector_id: str, field_name: str) -> None:
    """
    Remove a field's override entirely so it goes back to tracking
    settings.py/env live, instead of staying frozen at whatever value (even
    empty) was last saved for it.
    """
    from .models import ConnectorOverride

    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")

    definition = registry[connector_id]['definition']
    if definition.get('readonly'):
        raise PermissionError(f"Connector '{connector_id}' is read-only and cannot be overridden")
    known_names = {f['name'] for f in definition.get('fields', [])}
    if field_name not in known_names:
        raise KeyError(f"Field '{field_name}' not found on connector '{connector_id}'")

    try:
        obj = ConnectorOverride.objects.get(connector_id=connector_id)
    except ConnectorOverride.DoesNotExist:
        return
    changed = False
    if field_name in obj.overrides:
        del obj.overrides[field_name]
        changed = True
    if field_name in obj.auto_seeded_fields:
        obj.auto_seeded_fields = [f for f in obj.auto_seeded_fields if f != field_name]
        changed = True
    if changed:
        obj.config_changed_at = timezone.now()
        obj.save()
        remove_from_llm_fallback_order(connector_id)


def get_connector_health(connector_id: str) -> dict:
    """Outcome of the last test: {'status': 'healthy' | 'unhealthy' | 'unknown' (never tested), 'message', 'checked_at'}."""
    from .models import ConnectorHealthCheck
    try:
        hc = ConnectorHealthCheck.objects.get(connector_id=connector_id)
    except ConnectorHealthCheck.DoesNotExist:
        return {'status': 'unknown', 'message': '', 'checked_at': None}

    if hc.healthy is None:
        status_str = 'unknown'
    else:
        status_str = 'healthy' if hc.healthy else 'unhealthy'
    return {
        'status': status_str,
        'message': hc.message,
        'checked_at': hc.checked_at.isoformat() if hc.checked_at else None,
    }


def record_health_check(connector_id: str, success: bool, message: str) -> None:
    """Persist the outcome of a connectivity test (manual or scheduled)."""
    from .models import ConnectorHealthCheck
    ConnectorHealthCheck.objects.update_or_create(
        connector_id=connector_id,
        defaults={'healthy': success, 'message': message, 'checked_at': timezone.now()},
    )


def test_connector(connector_id: str, kind: str = 'test') -> dict:
    """
    Call the plugin's health_check, persist the outcome, and return {'success': bool, 'message': str}.
    `kind` is what the Deliveries tab says it was: 'test' (the button) or 'health' (the weekly check).
    """
    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")

    entry = registry[connector_id]
    if is_paused(connector_id):
        return {'success': False, 'message': 'The connector is paused. Resume it to test it.'}

    def plain(field_name: str) -> str:
        try:
            return get_config_value(connector_id, field_name)
        except KeyError:
            return ''

    started = time.monotonic()
    try:
        result = entry['health_check'](plain)
    except Exception as exc:
        logger.error("health_check failed for connector '%s': %s", connector_id, exc)
        result = {'success': False, 'message': str(exc)}

    record_health_check(connector_id, bool(result.get('success')), result.get('message', ''))
    record_event(connector_id, kind, bool(result.get('success')), result.get('message', ''), duration=time.monotonic() - started)
    if kind == 'test' and _is_rankable(connector_id):
        if is_ready_for_fallback(connector_id):
            add_to_llm_fallback_order(connector_id)
        else:
            remove_from_llm_fallback_order(connector_id)
    return result


@logged_job("Weekly connector health checks", logger)
def run_weekly_health_checks() -> None:
    """Test every connector so its badge stays current; only a configured, unpaused one that fails queues a PendingAction."""
    from common.models import PendingAction

    registry = _get_registry()
    for connector_id in sorted(registry.keys()):
        connector = get_connector_by_id(connector_id)
        result = test_connector(connector_id, kind='health')
        job_count('tested')

        if result.get('success') or connector['status'] != 'configured' or connector['paused']:
            continue
        job_count('failed')

        already_queued = any(
            pa.metadata.get('connector_id') == connector_id
            for pa in PendingAction.objects.filter(
                action_type='connector_health_check', status='pending'
            )
        )
        if already_queued:
            continue

        connector_name = connector['name']
        message = result.get('message', 'Health check failed')
        PendingAction.objects.create(
            action_type='connector_health_check',
            title=f"⚠️ {connector_name} is unhealthy",
            description=(
                f"The weekly automatic health check for '{connector_name}' failed, even though it's fully "
                f"configured:\n\n"
                f"{message}\n\n"
                f"This usually means the external service is unreachable, or a credential has expired or been "
                f"rotated. Check its configuration on the /connectors page, then resolve this alert."
            ),
            metadata={'connector_id': connector_id, 'connector_name': connector_name, 'message': message},
        )
        logger.warning(
            "Connector '%s' is configured but failed its weekly health check: %s", connector_id, message,
        )


def get_config_value(connector_id: str, field_name: str) -> str:
    """The live, decrypted value of a field: the one saved on the Connectors page, else settings.py / env. Read it here, not from settings."""
    registry = _get_registry()
    if connector_id not in registry:
        raise KeyError(f"Connector '{connector_id}' not found")
    definition = registry[connector_id]['definition']
    for field in definition.get('fields', []):
        if field['name'] == field_name:
            raw = _resolve_raw(connector_id, field)
            if _is_sensitive(field_name) and raw:
                return connector_decrypt(raw)
            return raw
    raise KeyError(f"Field '{field_name}' not found on connector '{connector_id}'")


def _as_bool(value: str) -> bool:
    return str(value).lower() in ('true', '1', 'yes')


def get_smtp_config() -> dict:
    """Settings of the SMTP connector, as saved on the Connectors page or read from the environment."""
    return {
        'host': get_config_value('smtp', 'EMAIL_HOST'),
        'port': int(get_config_value('smtp', 'EMAIL_PORT') or 25),
        'use_tls': _as_bool(get_config_value('smtp', 'EMAIL_USE_TLS')),
        'use_ssl': _as_bool(get_config_value('smtp', 'EMAIL_USE_SSL')),
        'user': get_config_value('smtp', 'EMAIL_HOST_USER'),
        'password': get_config_value('smtp', 'EMAIL_HOST_PASSWORD'),
        'from_email': get_config_value('smtp', 'EMAIL_FROM'),
    }


def get_slack_config() -> dict:
    """Settings of the Slack connector."""
    return {
        'token': get_config_value('slack', 'SLACK_API_TOKEN'),
        'channel': get_config_value('slack', 'SLACK_CHANNEL'),
    }


def get_citadel_config() -> dict:
    """Settings of the Citadel connector."""
    return {
        'url': get_config_value('citadel', 'CITADEL_URL'),
        'token': get_config_value('citadel', 'CITADEL_API_TOKEN'),
        'room_id': get_config_value('citadel', 'CITADEL_ROOM_ID'),
    }


def _split_tags(value: str) -> list:
    """Tags of a comma separated setting, also when it was saved as the text of a list: ['a', 'b']."""
    return [tag for tag in (t.strip("[]'\" ") for t in (value or '').split(',')) if tag]


def get_thehive_config() -> dict:
    """Settings of the TheHive connector."""
    tags = get_config_value('thehive', 'THE_HIVE_TAGS')
    return {
        'url': get_config_value('thehive', 'THE_HIVE_URL'),
        'key': get_config_value('thehive', 'THE_HIVE_KEY'),
        'verify_ssl': _as_bool(get_config_value('thehive', 'THE_HIVE_VERIFY_SSL')),
        'custom_field': get_config_value('thehive', 'THE_HIVE_CUSTOM_FIELD'),
        'email_sender': get_config_value('thehive', 'THE_HIVE_EMAIL_SENDER'),
        'tags': _split_tags(tags),
    }


def get_misp_config() -> dict:
    """Settings of the MISP connector."""
    tags_list = _split_tags(get_config_value('misp', 'MISP_TAGS'))
    return {
        'url': get_config_value('misp', 'MISP_URL'),
        'key': get_config_value('misp', 'MISP_KEY'),
        'verify_ssl': _as_bool(get_config_value('misp', 'MISP_VERIFY_SSL')),
        'ticketing_url': get_config_value('misp', 'MISP_TICKETING_URL'),
        'tags': tags_list,
    }


def get_certstream_config() -> dict:
    """Settings of the CertStream connector."""
    return {'url': get_config_value('certstream', 'CERT_STREAM_URL')}


def get_suspicious_config() -> dict:
    """Settings of the Suspicious connector (an empty address switches it off)."""
    return {
        'url': get_config_value('suspicious', 'SUSPICIOUS_URL'),
        'api_key': get_config_value('suspicious', 'SUSPICIOUS_API_KEY'),
        'verify_ssl': _as_bool(get_config_value('suspicious', 'SUSPICIOUS_VERIFY_SSL') or 'True'),
    }


def get_searxng_config() -> dict:
    """Settings of the SearXNG connector."""
    return {'url': get_config_value('searxng', 'DATA_LEAK_SEARX_URL')}


def get_cyberwatch_cve_config() -> dict:
    """Addresses of the CVE feed, the CISA catalogue and the EPSS scores; an empty one switches its feed off."""
    # The CISA catalogue and the EPSS scores are connectors of their own: an address left empty switches them off
    return {
        'cve_api_url': get_config_value('cyberwatch_cve', 'CYBER_WATCH_CVE_API_URL'),
        'kev_url': get_config_value('cisa_kev', 'CYBER_WATCH_KEV_URL'),
        'epss_url': get_config_value('first_epss', 'CYBER_WATCH_EPSS_API_URL'),
    }


def get_ransomware_live_config() -> dict:
    """Addresses of the ransomware.live API."""
    return {
        'groups_url': get_config_value('ransomware_live', 'CYBER_WATCH_RANSOMWARE_GROUPS_URL'),
        'victims_url': get_config_value('ransomware_live', 'CYBER_WATCH_RANSOMWARE_VICTIMS_URL'),
    }


def get_ransomlook_config() -> dict:
    """Addresses of the RansomLook API."""
    return {
        'groups_url': get_config_value('ransomlook', 'CYBER_WATCH_RANSOMLOOK_GROUPS_URL'),
        'recent_url': get_config_value('ransomlook', 'CYBER_WATCH_RANSOMLOOK_RECENT_URL'),
        'actors_url': get_config_value('ransomlook', 'CYBER_WATCH_RANSOMLOOK_ACTORS_URL'),
    }
