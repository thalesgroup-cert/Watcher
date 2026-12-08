"""One router for every AI connector (LiteLLM): the default AI first, then the fallback."""
import logging
import time

import litellm
from connectors.core import record_ai_usage, record_event
from django.conf import settings
logger = logging.getLogger(__name__)

LOCAL_AI = 'local_llm'  # the llm container, always tried last


class LLMGatewayError(Exception):
    """Base class for all LLM Gateway exceptions."""
    pass

class LLMConnectionError(LLMGatewayError):
    """Raised when an LLM provider is unreachable (timeout, network issues, etc.)."""
    pass

class LLMAuthenticationError(LLMGatewayError):
    """Raised when there is an authentication issue (invalid API key, missing permissions)."""
    pass

class LLMQuotaExceededError(LLMGatewayError):
    """Raised when the provider's API rate limit or billing quota has been exceeded."""
    pass


class LLMRouter:
    """Central router that dispatches requests via LiteLLM based on active Watcher connectors."""
    model_used = None  # the model of the last answer
    
    def _get_llm_config(self, connector_id: str) -> dict:
        """Read the connector's API key, model and base URL as the Connectors page resolves them (saved value, .env, LiteLLM default)."""
        from connectors.contrib.common_llm import LLM_FIELDS
        from connectors.core import get_config_value

        fields = LLM_FIELDS.get(connector_id)
        if not fields:
            return {}
        return {role: get_config_value(connector_id, name) for role, name in fields.items()}

    def _call_litellm(self, prompt: str, connector_id: str, **kwargs) -> str:
        """Prepares and executes the request to any LLM via LiteLLM."""
        from connectors.core import is_connector_configured, is_paused
        if is_paused(connector_id):
            raise LLMGatewayError(f"Connector '{connector_id}' is paused.")
        if not is_connector_configured(connector_id):
            raise LLMGatewayError(f"Connector '{connector_id}' is missing a required field: not called.")

        config = self._get_llm_config(connector_id)
        
        if not config:
            raise LLMGatewayError(f"Connector '{connector_id}' is not an LLM connector configured in Watcher.")

        model = config.get('model')
        api_key = config.get('api_key')
        base_url = config.get('base_url')
        if connector_id == LOCAL_AI and not api_key:
            api_key = 'none'  # the server needs none, the client library does

        if not model:
            raise LLMGatewayError(f"The model name is missing for {connector_id}.")

        call_kwargs = {
            "model": model,
            "messages": kwargs.get("messages") or [{"role": "user", "content": prompt}],
            "timeout": kwargs.get("timeout", 120)
        }
        for option in ("max_tokens", "temperature", "extra_body"):
            if option in kwargs:
                call_kwargs[option] = kwargs[option]
        
        if api_key:
            call_kwargs["api_key"] = api_key

        from connectors.core import litellm_default_api_base
        if base_url and base_url != litellm_default_api_base(connector_id):
            call_kwargs["api_base"] = base_url

        import os
        import httpx
        from urllib.parse import urlparse
        
        is_local = False
        if base_url:
            hostname = urlparse(base_url).hostname
            if hostname in ['127.0.0.1', 'localhost', '0.0.0.0', '172.17.0.1'] or str(hostname).startswith('10.') or str(hostname).startswith('192.168.'):
                is_local = True
        elif connector_id == 'ollama':
            is_local = True
        if connector_id == LOCAL_AI:
            is_local = True  # internal service: no proxy

        cert_path = getattr(settings, 'CA_PATH', os.environ.get('CA_PATH', ''))
        ssl_setting = str(getattr(settings, 'LITELLM_VERIFY_SSL', 'True')).strip().lower()

        if cert_path and os.path.exists(cert_path):
            verify = cert_path
        elif ssl_setting == 'false':
            verify = False
        else:
            verify = True

        if is_local:
            logger.info(f"Local destination detected for '{connector_id}'. Bypassing corporate proxy.")
            litellm.client_session = httpx.Client(verify=verify, trust_env=False)
        elif verify is False:
            litellm.client_session = httpx.Client(verify=False)
        else:
            litellm.client_session = None
        litellm.ssl_verify = verify

        started = time.monotonic()
        try:
            response = litellm.completion(**call_kwargs)
            text = response.choices[0].message.content
            # Only the model that answered: a failed attempt must not leave its name behind
            self.model_used = f"local/{model.split('/')[-1]}" if connector_id == LOCAL_AI else model
            record_event(connector_id, 'ai', True, subject=model, duration=time.monotonic() - started)
            usage = getattr(response, 'usage', None)
            record_ai_usage(connector_id, True, getattr(usage, 'prompt_tokens', 0), getattr(usage, 'completion_tokens', 0), self._cost(response))
            return text

        except Exception as e:
            record_event(connector_id, 'ai', False, f"{type(e).__name__}: {e}", subject=model, duration=time.monotonic() - started)
            record_ai_usage(connector_id, False)
            if isinstance(e, litellm.APIConnectionError):
                raise LLMConnectionError(f"Unable to reach API ({connector_id}): {str(e)}")
            if isinstance(e, litellm.AuthenticationError):
                raise LLMAuthenticationError(f"Authentication error ({connector_id}): {str(e)}")
            if isinstance(e, litellm.RateLimitError):
                raise LLMQuotaExceededError(f"Quota or rate limit exceeded ({connector_id}): {str(e)}")
            raise LLMGatewayError(f"Unexpected error with {connector_id}: {str(e)}")

    @staticmethod
    def _cost(response) -> float:
        """The price of a call from the LiteLLM list, 0 for a model it does not price (the local AI, a private model)."""
        try:
            return float(litellm.completion_cost(completion_response=response) or 0)
        except Exception:
            return 0.0

    def _fallbacks(self) -> list:
        """
        What follows the first connector, the local AI always last.

        - The AIs ranked on the Connectors page (rank 1, 2, ...) that are fully configured: an AI without
          a rank never takes part, even when configured. A paused one is skipped when its turn comes.
        - While no AI is ranked, FALLBACK_LLM_PROVIDER from the .env, as before.
        """
        from connectors.core import get_llm_fallback_order, is_connector_configured
        try:
            ranked = get_llm_fallback_order()
        except Exception as e:
            logger.warning(f"Failed to fetch the AI fallback order from DB: {str(e)}")
            ranked = []
        if ranked:
            middle = []
            for connector_id in ranked:
                if is_connector_configured(connector_id):
                    middle.append(connector_id)
                else:
                    logger.info(f"Fallback AI '{connector_id}' is ranked but not configured: skipped.")
        else:
            name = getattr(settings, 'FALLBACK_LLM_PROVIDER', LOCAL_AI)
            middle = [] if name in ('', 'huggingface_local', LOCAL_AI) else [name]
        return list(dict.fromkeys(middle + [LOCAL_AI]))

    def _chain(self) -> list:
        """The connectors to try, in order: the default AI, the fallbacks, the local AI."""
        chain = []
        try:
            from connectors.models import ConnectorOverride
            row = ConnectorOverride.objects.filter(is_default_llm=True).first()
            if row:
                chain.append(row.connector_id)
        except Exception as e:
            logger.warning(f"Failed to fetch default AI from DB: {str(e)}")
        if getattr(settings, 'DEFAULT_LLM_PROVIDER', ''):
            chain.append(settings.DEFAULT_LLM_PROVIDER)
        return list(dict.fromkeys(chain + self._fallbacks()))

    def has_primary(self) -> bool:
        """Whether an AI other than the local one is set up and not paused."""
        from connectors.core import is_paused
        return any(c != LOCAL_AI and not is_paused(c) for c in self._chain())

    def generate_text(self, prompt: str, provider_name: str = None, **kwargs) -> str:
        """
        Text from the first connector that answers, None if none does. With provider_name, that connector
        first then the fallbacks; the local AI asked for by name is tried alone.
        """
        self.model_used = None
        if provider_name == LOCAL_AI:
            chain = [LOCAL_AI]
        elif provider_name:
            chain = list(dict.fromkeys([provider_name] + self._fallbacks()))
        else:
            chain = self._chain()
        fallback_timeout = getattr(settings, 'LLM_FALLBACK_TIMEOUT', 60)

        for position, connector_id in enumerate(chain):
            call_kwargs = dict(kwargs)
            if position > 0:
                logger.info(f"Falling back to '{connector_id}'.")
                if connector_id != LOCAL_AI:
                    call_kwargs.setdefault('timeout', fallback_timeout)
            try:
                return self._call_litellm(prompt, connector_id, **call_kwargs)
            except LLMGatewayError as e:
                logger.warning(f"Connector '{connector_id}' did not answer: {e}")
        return None

    def summarize(self, text: str, provider_name: str = None, **kwargs) -> str:
        """Summarizes text, automatically switching to fallback if the main provider fails."""
        prompt = f"Please summarize the following text comprehensively:\n\n{text}"
        return self.generate_text(prompt, provider_name, **kwargs)

llm_router = LLMRouter()