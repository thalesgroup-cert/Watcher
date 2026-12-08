from django.test import TestCase
from unittest.mock import patch

from llm_gateway.router import LLMRouter
from llm_gateway.router import LLMConnectionError
from connectors.core import connector_encrypt


class RouterGenerateTextTests(TestCase):
    """Test generate_text: the router is APIs-only and returns None instead of raising."""

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_success_returns_the_text(self, mock_call):
        mock_call.return_value = "generated"
        self.assertEqual(LLMRouter().generate_text("prompt", provider_name="openai"), "generated")
        mock_call.assert_called_once()

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_a_failing_connector_is_followed_by_the_local_ai(self, mock_call):
        mock_call.side_effect = [LLMConnectionError("down"), "from the local AI"]
        router = LLMRouter()
        self.assertEqual(router.generate_text("prompt", provider_name="openai"), "from the local AI")
        self.assertEqual([c.args[1] for c in mock_call.call_args_list], ['openai', 'local_llm'])

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_nothing_answers_returns_none(self, mock_call):
        mock_call.side_effect = LLMConnectionError("down")
        self.assertIsNone(LLMRouter().generate_text("prompt", provider_name="openai"))
        self.assertEqual([c.args[1] for c in mock_call.call_args_list], ['openai', 'local_llm'])

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_the_local_ai_asked_for_has_no_fallback(self, mock_call):
        mock_call.side_effect = LLMConnectionError("down")
        self.assertIsNone(LLMRouter().generate_text("", provider_name="local_llm"))
        mock_call.assert_called_once()

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_failure_switches_to_fallback_connector(self, mock_call):
        mock_call.side_effect = [LLMConnectionError("down"), "from fallback"]
        router = LLMRouter()
        with self.settings(FALLBACK_LLM_PROVIDER='gemini'):
            result = router.generate_text("prompt", provider_name="openai")
        self.assertEqual(result, "from fallback")
        self.assertEqual(mock_call.call_args_list[1].args[1], 'gemini')

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_failing_fallback_connector_goes_on_to_the_local_ai(self, mock_call):
        mock_call.side_effect = [LLMConnectionError("down"), LLMConnectionError("also down"), "local"]
        with self.settings(FALLBACK_LLM_PROVIDER='gemini'):
            self.assertEqual(LLMRouter().generate_text("prompt", provider_name="openai"), "local")

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_without_a_default_ai_the_local_ai_answers(self, mock_call):
        mock_call.return_value = "ok"
        self.assertEqual(LLMRouter().generate_text("prompt"), "ok")
        mock_call.assert_called_once()
        self.assertEqual(mock_call.call_args.args[1], 'local_llm')

    def test_has_primary_only_when_another_ai_than_the_local_one_is_set_up(self):
        from connectors.models import ConnectorOverride
        self.assertFalse(LLMRouter().has_primary())
        ConnectorOverride.objects.create(connector_id='anthropic', is_default_llm=True)
        self.assertTrue(LLMRouter().has_primary())
        ConnectorOverride.objects.filter(connector_id='anthropic').update(paused=True)
        self.assertFalse(LLMRouter().has_primary())

    @patch('llm_gateway.router.LLMRouter._call_litellm')
    def test_default_provider_comes_from_the_default_llm_override(self, mock_call):
        from connectors.models import ConnectorOverride
        ConnectorOverride.objects.create(connector_id='anthropic', is_default_llm=True)
        mock_call.return_value = "ok"
        LLMRouter().generate_text("prompt")
        self.assertEqual(mock_call.call_args.args[1], 'anthropic')


class RouterConfigTests(TestCase):
    """The router reads the LLM connector fields through connectors.core, like the Connectors page."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_generic_llm_provider_falls_back_to_generic_settings(self):
        with self.settings(GENERIC_LLM_MODEL='m', GENERIC_LLM_KEY='k', GENERIC_LLM_URL='http://u'):
            config = LLMRouter()._get_llm_config('generic_llm_provider')
        self.assertEqual(config, {'model': 'm', 'api_key': 'k', 'base_url': 'http://u'})

    def test_database_override_takes_precedence_over_settings(self):
        from connectors.models import ConnectorOverride
        ConnectorOverride.objects.create(connector_id='generic_llm_provider', overrides={'GENERIC_LLM_MODEL': 'db-model'})
        with self.settings(GENERIC_LLM_MODEL='settings-model'):
            config = LLMRouter()._get_llm_config('generic_llm_provider')
        self.assertEqual(config['model'], 'db-model')

    def test_encrypted_api_key_is_decrypted(self):
        from connectors.models import ConnectorOverride
        ConnectorOverride.objects.create(connector_id='openai', overrides={'OPENAI_API_KEY': connector_encrypt('sk-secret')})
        config = LLMRouter()._get_llm_config('openai')
        self.assertEqual(config['api_key'], 'sk-secret')

    def test_unknown_connector_returns_empty_config(self):
        self.assertEqual(LLMRouter()._get_llm_config('smtp'), {})


def _configure(connector_id):
    """Fill the required fields of an AI connector so that it counts as configured."""
    from connectors.contrib.common_llm import LLM_FIELDS
    from connectors.core import save_connector_overrides
    fields = LLM_FIELDS[connector_id]
    save_connector_overrides(connector_id, {fields['api_key']: 'key', fields['model']: f'{connector_id}/model'})


@patch('llm_gateway.router.LLMRouter._call_litellm')
class RouterFallbackOrderTests(TestCase):
    """The default AI, then the AIs ranked on the Connectors page, then the local AI."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    @staticmethod
    def _rank(*connector_ids, configure=True):
        from connectors.core import set_llm_fallback_order
        if configure:
            for connector_id in connector_ids:
                _configure(connector_id)
        set_llm_fallback_order(list(connector_ids))

    @staticmethod
    def _called(mock_call):
        return [c.args[1] for c in mock_call.call_args_list]

    def test_follows_the_ranks_then_the_local_ai(self, mock_call):
        self._rank('anthropic', 'gemini')
        mock_call.side_effect = LLMConnectionError("down")
        self.assertIsNone(LLMRouter().generate_text("prompt", provider_name="openai"))
        self.assertEqual(self._called(mock_call), ['openai', 'anthropic', 'gemini', 'local_llm'])

    def test_stops_at_the_first_that_answers(self, mock_call):
        self._rank('anthropic', 'gemini')
        mock_call.side_effect = [LLMConnectionError("down"), "from anthropic"]
        self.assertEqual(LLMRouter().generate_text("prompt", provider_name="openai"), "from anthropic")
        self.assertEqual(self._called(mock_call), ['openai', 'anthropic'])

    def test_every_gateway_error_moves_on(self, mock_call):
        from llm_gateway.router import LLMAuthenticationError, LLMQuotaExceededError
        self._rank('anthropic', 'gemini')
        mock_call.side_effect = [LLMAuthenticationError("bad key"), LLMQuotaExceededError("quota"), "ok"]
        self.assertEqual(LLMRouter().generate_text("prompt", provider_name="openai"), "ok")

    def test_an_unconfigured_ranked_ai_is_skipped(self, mock_call):
        _configure('gemini')
        mock_call.side_effect = LLMConnectionError("down")
        with self.settings(ANTHROPIC_API_KEY='', ANTHROPIC_MODEL=''):
            self._rank('anthropic', 'gemini', configure=False)
            LLMRouter().generate_text("prompt", provider_name="openai")
        self.assertEqual(self._called(mock_call), ['openai', 'gemini', 'local_llm'])

    def test_an_unranked_configured_ai_does_not_take_part(self, mock_call):
        _configure('gemini')
        self._rank('anthropic')
        mock_call.side_effect = LLMConnectionError("down")
        LLMRouter().generate_text("prompt", provider_name="openai")
        self.assertEqual(self._called(mock_call), ['openai', 'anthropic', 'local_llm'])

    def test_the_default_ai_is_not_tried_twice(self, mock_call):
        from connectors.models import ConnectorOverride
        self._rank('anthropic', 'openai')
        ConnectorOverride.objects.filter(connector_id='openai').update(is_default_llm=True)
        mock_call.side_effect = LLMConnectionError("down")
        LLMRouter().generate_text("prompt")
        self.assertEqual(self._called(mock_call), ['openai', 'anthropic', 'local_llm'])

    def test_ranks_replace_the_env_fallback(self, mock_call):
        self._rank('anthropic')
        mock_call.side_effect = LLMConnectionError("down")
        with self.settings(FALLBACK_LLM_PROVIDER='gemini'):
            LLMRouter().generate_text("prompt", provider_name="openai")
        self.assertEqual(self._called(mock_call), ['openai', 'anthropic', 'local_llm'])

    def test_the_local_ai_asked_for_stays_alone(self, mock_call):
        self._rank('anthropic')
        mock_call.side_effect = LLMConnectionError("down")
        LLMRouter().generate_text("", provider_name="local_llm")
        self.assertEqual(self._called(mock_call), ['local_llm'])

    def test_a_ranked_ai_makes_has_primary_true(self, mock_call):
        self._rank('anthropic')
        self.assertTrue(LLMRouter().has_primary())

    def test_fallback_apis_get_the_fallback_timeout(self, mock_call):
        self._rank('anthropic')
        mock_call.side_effect = LLMConnectionError("down")
        with self.settings(LLM_FALLBACK_TIMEOUT=15):
            LLMRouter().generate_text("prompt", provider_name="openai")
        timeouts = [c.kwargs.get('timeout') for c in mock_call.call_args_list]
        self.assertEqual(timeouts, [None, 15, None])


class RouterModelUsedTests(TestCase):
    """model_used names the model that answered, never one that failed."""

    @patch('connectors.core.is_connector_configured', return_value=True)
    @patch('llm_gateway.router.record_ai_usage')
    @patch('llm_gateway.router.record_event')
    @patch('llm_gateway.router.litellm.completion')
    @patch('llm_gateway.router.LLMRouter._get_llm_config')
    def test_model_used_is_the_model_that_answered(self, mock_config, mock_completion, *_):
        import litellm
        from unittest.mock import MagicMock
        mock_config.side_effect = lambda cid: {'model': f'{cid}/m', 'api_key': 'k', 'base_url': ''}
        answer = MagicMock()
        answer.choices[0].message.content = "ok"
        mock_completion.side_effect = [litellm.APIConnectionError(message="down", llm_provider="openai", model="m"), answer]
        router = LLMRouter()
        with self.settings(FALLBACK_LLM_PROVIDER='gemini'):
            self.assertEqual(router.generate_text("prompt", provider_name="openai"), "ok")
        self.assertEqual(router.model_used, 'gemini/m')

    @patch('llm_gateway.router.LLMRouter._call_litellm', side_effect=LLMConnectionError("down"))
    def test_model_used_is_none_when_nothing_answered(self, _):
        router = LLMRouter()
        router.model_used = 'stale'
        router.generate_text("prompt", provider_name="openai")
        self.assertIsNone(router.model_used)

class RouterUnconfiguredConnectorTests(TestCase):
    """A connector missing a required field is never called, even as the default AI: without its URL,
    LiteLLM would send its key to the provider's public address."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def _default_without_url(self):
        from connectors.core import save_connector_overrides, set_llm_fallback_order
        from connectors.models import ConnectorOverride
        save_connector_overrides('generic_llm_provider', {'GENERIC_LLM_KEY': 'corp-key', 'GENERIC_LLM_MODEL': 'mistral/corp-model'})
        ConnectorOverride.objects.filter(connector_id='generic_llm_provider').update(is_default_llm=True)
        _configure('anthropic')
        set_llm_fallback_order(['anthropic'])

    @patch('llm_gateway.router.record_ai_usage')
    @patch('llm_gateway.router.record_event')
    @patch('llm_gateway.router.litellm.completion')
    def test_unconfigured_default_ai_is_skipped_without_a_call(self, mock_completion, *_):
        from unittest.mock import MagicMock
        answer = MagicMock()
        answer.choices[0].message.content = "ok"
        mock_completion.return_value = answer
        with self.settings(GENERIC_LLM_URL='', DEFAULT_LLM_PROVIDER=''):
            self._default_without_url()
            router = LLMRouter()
            self.assertEqual(router.generate_text("prompt"), "ok")
        self.assertEqual([c.kwargs['model'] for c in mock_completion.call_args_list], ['anthropic/model'])
        self.assertEqual(router.model_used, 'anthropic/model')

    @patch('llm_gateway.router.record_ai_usage')
    @patch('llm_gateway.router.record_event')
    @patch('llm_gateway.router.litellm.completion')
    def test_unconfigured_connector_asked_by_name_is_skipped_without_a_call(self, mock_completion, *_):
        mock_completion.side_effect = AssertionError("no call expected for an unconfigured connector")
        with self.settings(GENERIC_LLM_URL='', FALLBACK_LLM_PROVIDER='local_llm', LOCAL_LLM_MODEL=''):
            self._default_without_url()
            from connectors.core import set_llm_fallback_order
            set_llm_fallback_order([])
            self.assertIsNone(LLMRouter().generate_text("prompt", provider_name='generic_llm_provider'))
        mock_completion.assert_not_called()
