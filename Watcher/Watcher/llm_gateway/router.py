"""One router for every AI connector (LiteLLM): the default AI first, then the fallback."""
import logging
import time

import litellm
from connectors.core import record_event
from django.conf import settings
logger = logging.getLogger(__name__)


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
        from connectors.core import is_paused
        if is_paused(connector_id):
            raise LLMGatewayError(f"Connector '{connector_id}' is paused.")

        config = self._get_llm_config(connector_id)
        
        if not config:
            raise LLMGatewayError(f"Connector '{connector_id}' is not an LLM connector configured in Watcher.")

        model = config.get('model')
        self.model_used = model
        api_key = config.get('api_key')
        base_url = config.get('base_url')

        if not model:
            raise LLMGatewayError(f"The model name is missing for {connector_id}.")

        call_kwargs = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "timeout": kwargs.get("timeout", 120)
        }
        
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
            record_event(connector_id, 'ai', True, subject=model, duration=time.monotonic() - started)
            return text

        except Exception as e:
            record_event(connector_id, 'ai', False, f"{type(e).__name__}: {e}", subject=model, duration=time.monotonic() - started)
            if isinstance(e, litellm.APIConnectionError):
                raise LLMConnectionError(f"Unable to reach API ({connector_id}): {str(e)}")
            if isinstance(e, litellm.AuthenticationError):
                raise LLMAuthenticationError(f"Authentication error ({connector_id}): {str(e)}")
            if isinstance(e, litellm.RateLimitError):
                raise LLMQuotaExceededError(f"Quota or rate limit exceeded ({connector_id}): {str(e)}")
            raise LLMGatewayError(f"Unexpected error with {connector_id}: {str(e)}")

    def generate_text(self, prompt: str, provider_name: str = None, **kwargs) -> str:
        """Generates text, delegating local fallback handling to the caller if all APIs fail."""

        if not provider_name:
            try:
                from connectors.models import ConnectorOverride
                default_override = ConnectorOverride.objects.filter(is_default_llm=True).first()
                
                if default_override:
                    connector_id = default_override.connector_id
                else:
                    connector_id = getattr(settings, 'DEFAULT_LLM_PROVIDER', 'None')
            except Exception as e:
                logger.warning(f"Failed to fetch default AI from DB: {str(e)}")
                connector_id = getattr(settings, 'DEFAULT_LLM_PROVIDER', 'None')
        else:
            connector_id = provider_name
        
        try:
            return self._call_litellm(prompt, connector_id, **kwargs)
            
        except (LLMConnectionError, LLMGatewayError) as e:
            fallback_name = getattr(settings, 'FALLBACK_LLM_PROVIDER', 'huggingface_local')
            
            logger.warning(f"Main connector '{connector_id}' failed. Reason: {str(e)}")
            
            if fallback_name == 'huggingface_local':
                # Routeur is for APIs only. Local fallback is handled by the caller (summary_manager).
                logger.info("Delegating execution to local fallback engine.")
                return None
            else:
                logger.warning(f"Attempting to switch to fallback connector: '{fallback_name}'.")
                try:
                    self.model_used = fallback_name
                    return self._call_litellm(prompt, fallback_name, **kwargs)
                except Exception as fallback_e:
                    logger.error(f"Fallback connector also failed: {str(fallback_e)}")
                    return None

    def summarize(self, text: str, provider_name: str = None, **kwargs) -> str:
        """Summarizes text, automatically switching to fallback if the main provider fails."""
        prompt = f"Please summarize the following text comprehensively:\n\n{text}"
        return self.generate_text(prompt, provider_name, **kwargs)

llm_router = LLMRouter()