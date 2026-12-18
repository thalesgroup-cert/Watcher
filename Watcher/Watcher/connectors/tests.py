from unittest.mock import patch, MagicMock

from django.test import TestCase, SimpleTestCase, TransactionTestCase, override_settings
from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from rest_framework import status
from knox.models import AuthToken

import connectors.core as core_mod

from connectors.core import record_event
from connectors.models import ConnectorEvent, ConnectorOverride, ConnectorHealthCheck, NotificationSetting
from connectors.core import (get_all_connectors, get_connector_by_id, connector_exists, save_connector_overrides,
                             reset_connector_field, get_connector_count, test_connector, connector_encrypt,
                             connector_decrypt, _compute_status, get_connector_health, record_health_check,
                             run_weekly_health_checks, get_misp_config, get_thehive_config)
from common.models import PendingAction
from connectors.notifications import (all_types, get_type, render_per_alert, render_text, render_title, EmailSpec,
                                      Field, Layout, NotificationType, email_subject, get_setting, is_enabled,
                                      catalogue, render_message, render_thehive_title, save_setting, thehive_meta,
                                      template)
from common.core import (send_app_specific_notifications, send_app_specific_notifications_group,
                         send_only_thehive_notifications)
from data_leak.models import Alert, Keyword, Subscriber
from dns_finder.models import Alert as DnsAlert, DnsMonitored, DnsTwisted
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
import json
import os
from datetime import date
import re
import importlib
import common.core as common_core


class ConnectorOverrideModelTest(TestCase):
    """ConnectorOverride model creation and field storage."""

    def test_create_and_retrieve(self):
        ConnectorOverride.objects.create(
            connector_id='test_connector',
            overrides={'HOST': 'localhost', 'PORT': '5432'},
        )
        fetched = ConnectorOverride.objects.get(connector_id='test_connector')
        self.assertEqual(fetched.overrides['HOST'], 'localhost')
        self.assertEqual(str(fetched), 'test_connector')

    def test_default_overrides_is_empty_dict(self):
        obj = ConnectorOverride.objects.create(connector_id='empty_connector')
        self.assertEqual(obj.overrides, {})


class ConnectorEncryptionTest(TestCase):
    """
    connector_encrypt / connector_decrypt round-trip using Fernet (real symmetric
    encryption), and behavior on an invalid/corrupt token.
    """

    def test_roundtrip(self):
        plain = 'super-secret-value'
        encrypted = connector_encrypt(plain)
        self.assertNotEqual(encrypted, plain)
        self.assertEqual(connector_decrypt(encrypted), plain)

    def test_decrypt_invalid_token_returns_raw_and_logs_warning(self):
        with self.assertLogs('watcher.connectors', level='WARNING') as cm:
            result = connector_decrypt('not-a-valid-fernet-token')
        self.assertEqual(result, 'not-a-valid-fernet-token')
        self.assertTrue(any('decryption failed' in msg for msg in cm.output))

    def test_ciphertext_does_not_trivially_reveal_plaintext(self):
        """The old django.core.signing scheme was base64 + HMAC, readable without the key: a Fernet token must not leak through base64."""
        import base64
        plain = 'super-secret-value'
        encrypted = connector_encrypt(plain)
        try:
            decoded = base64.urlsafe_b64decode(encrypted + '=' * (-len(encrypted) % 4))
        except Exception:
            decoded = b''
        self.assertNotIn(plain.encode(), decoded)


class ReencryptionMigrationTest(TestCase):
    """
    Migration 0004 re-encrypts sensitive fields that were stored with the old
    django.core.signing scheme (base64+HMAC, not real encryption) into Fernet
    tokens, in place, without touching non-sensitive or already-migrated values.
    """

    def test_legacy_signed_value_is_reencrypted_with_fernet(self):
        from django.core import signing
        import importlib
        migration_module = importlib.import_module(
            'connectors.migrations.0004_reencrypt_sensitive_fields_with_fernet'
        )

        legacy_value = signing.dumps('mail.example.com-password', salt='connectors')
        obj = ConnectorOverride.objects.create(
            connector_id='smtp',
            overrides={'EMAIL_HOST_PASSWORD': legacy_value, 'EMAIL_HOST': 'mail.example.com'},
        )

        class _FakeApps:
            @staticmethod
            def get_model(app_label, model_name):
                return ConnectorOverride

        migration_module.reencrypt_with_fernet(_FakeApps(), None)

        obj.refresh_from_db()
        self.assertEqual(obj.overrides['EMAIL_HOST'], 'mail.example.com')
        self.assertNotEqual(obj.overrides['EMAIL_HOST_PASSWORD'], legacy_value)
        self.assertEqual(connector_decrypt(obj.overrides['EMAIL_HOST_PASSWORD']), 'mail.example.com-password')

    def test_already_migrated_value_is_left_untouched(self):
        import importlib
        migration_module = importlib.import_module(
            'connectors.migrations.0004_reencrypt_sensitive_fields_with_fernet'
        )

        fernet_value = connector_encrypt('already-fernet')
        obj = ConnectorOverride.objects.create(
            connector_id='smtp', overrides={'EMAIL_HOST_PASSWORD': fernet_value},
        )

        class _FakeApps:
            @staticmethod
            def get_model(app_label, model_name):
                return ConnectorOverride

        migration_module.reencrypt_with_fernet(_FakeApps(), None)

        obj.refresh_from_db()
        self.assertEqual(obj.overrides['EMAIL_HOST_PASSWORD'], fernet_value)


class CoreAPITest(TestCase):
    """Tests for core.py public functions - uses the real plugin registry."""

    def setUp(self):
        # Reset registry and seeded flag before each test
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_get_connector_count_returns_integer(self):
        count = get_connector_count()
        self.assertIsInstance(count, int)
        self.assertGreater(count, 0)

    def test_get_all_connectors_length_matches_count(self):
        connectors = get_all_connectors()
        self.assertEqual(len(connectors), get_connector_count())

    def test_get_all_connectors_structure(self):
        connectors = get_all_connectors()
        for c in connectors:
            self.assertIn('id', c)
            self.assertIn('name', c)
            self.assertIn('fields', c)
            self.assertIn('readonly', c)

    def test_connector_exists_known(self):
        self.assertTrue(connector_exists('smtp'))

    def test_connector_exists_unknown(self):
        self.assertFalse(connector_exists('does_not_exist_xyz'))

    def test_underscore_prefixed_packages_are_excluded_from_discovery(self):
        """contrib/_template must never be auto-registered as a real connector."""
        self.assertFalse(connector_exists('my_service'))
        self.assertEqual(get_connector_count(), 23)  # 16 before the LLM gateway + OpenAI, Anthropic, Gemini, Ollama, the generic provider and the local AI, then Suspicious

    def test_get_connector_by_id_returns_correct_connector(self):
        connector = get_connector_by_id('smtp')
        self.assertEqual(connector['id'], 'smtp')
        self.assertEqual(connector['name'], 'SMTP Email')

    def test_get_connector_by_id_raises_key_error_for_unknown(self):
        with self.assertRaises(KeyError):
            get_connector_by_id('does_not_exist_xyz')

    def test_sensitive_fields_masked_by_default(self):
        """Sensitive field values must not appear in plain text in the default list view."""
        # Save a known secret
        save_connector_overrides('smtp', {'EMAIL_HOST_PASSWORD': 'my-secret-password'})
        connector = get_connector_by_id('smtp')
        password_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST_PASSWORD')
        self.assertNotEqual(password_field['value'], 'my-secret-password')
        self.assertTrue(password_field['sensitive'])

    def test_save_connector_overrides_encrypts_sensitive_field(self):
        """Sensitive values must be encrypted in the DB."""
        save_connector_overrides('smtp', {'EMAIL_HOST_PASSWORD': 'plain-text-secret'})
        db_obj = ConnectorOverride.objects.get(connector_id='smtp')
        stored = db_obj.overrides.get('EMAIL_HOST_PASSWORD', '')
        # The stored value should NOT be the plain-text password
        self.assertNotEqual(stored, 'plain-text-secret')
        # But decrypting it should yield the plain-text password
        self.assertEqual(connector_decrypt(stored), 'plain-text-secret')

    def test_reveal_true_decrypts_sensitive_field(self):
        """get_connector_by_id with reveal=True must return the decrypted value."""
        save_connector_overrides('smtp', {'EMAIL_HOST_PASSWORD': 'revealed-secret'})
        connector = get_connector_by_id('smtp', reveal=True)
        password_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST_PASSWORD')
        self.assertEqual(password_field['value'], 'revealed-secret')

    def test_mysql_connector_is_readonly(self):
        connector = get_connector_by_id('mysql')
        self.assertTrue(connector['readonly'])

    def test_connector_dict_includes_status(self):
        connector = get_connector_by_id('smtp')
        self.assertIn('status', connector)


class StatusComputationTest(TestCase):
    """_compute_status derives configured/partial/disabled from required fields."""

    def test_no_required_fields_is_configured(self):
        definition = {'fields': [{'name': 'X', 'required': False}]}
        self.assertEqual(_compute_status(definition, {'X': ''}), 'configured')

    def test_no_required_fields_filled_is_disabled(self):
        definition = {'fields': [
            {'name': 'A', 'required': True},
            {'name': 'B', 'required': True},
        ]}
        self.assertEqual(_compute_status(definition, {'A': '', 'B': ''}), 'disabled')

    def test_some_required_fields_filled_is_partial(self):
        definition = {'fields': [
            {'name': 'A', 'required': True},
            {'name': 'B', 'required': True},
        ]}
        self.assertEqual(_compute_status(definition, {'A': 'value', 'B': ''}), 'partial')

    def test_all_required_fields_filled_is_configured(self):
        definition = {'fields': [
            {'name': 'A', 'required': True},
            {'name': 'B', 'required': True},
        ]}
        self.assertEqual(_compute_status(definition, {'A': 'value', 'B': 'value'}), 'configured')


class FieldClearAndResetTest(TestCase):
    """Clearing a field freezes it (no more settings.py fallback); resetting unfreezes it."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_clearing_a_field_stores_explicit_empty_value(self):
        save_connector_overrides('smtp', {'EMAIL_HOST': 'mail.example.com'})
        save_connector_overrides('smtp', {'EMAIL_HOST': ''})
        db_obj = ConnectorOverride.objects.get(connector_id='smtp')
        self.assertIn('EMAIL_HOST', db_obj.overrides)
        self.assertEqual(db_obj.overrides['EMAIL_HOST'], '')

    def test_cleared_field_does_not_fall_back_to_settings(self):
        from django.test import override_settings
        save_connector_overrides('smtp', {'EMAIL_HOST': 'mail.example.com'})
        save_connector_overrides('smtp', {'EMAIL_HOST': ''})
        with override_settings(EMAIL_HOST='should-not-be-used.example.com'):
            connector = get_connector_by_id('smtp')
        host_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST')
        self.assertEqual(host_field['value'], '')

    def test_field_marked_overridden_once_saved(self):
        from django.test import override_settings
        # Prime the once-per-process seeding with an empty value, as the first dashboard load does.
        with override_settings(EMAIL_HOST=''):
            get_connector_by_id('smtp')

        connector = get_connector_by_id('smtp')
        host_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST')
        self.assertFalse(host_field['overridden'])

        save_connector_overrides('smtp', {'EMAIL_HOST': 'mail.example.com'})
        connector = get_connector_by_id('smtp')
        host_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST')
        self.assertTrue(host_field['overridden'])

    def test_reset_field_restores_settings_fallback(self):
        from django.test import override_settings
        # Prime seeding once (per-process flag) so it won't fire again below
        # and immediately re-freeze the field right after we reset it.
        with override_settings(EMAIL_HOST=''):
            get_connector_by_id('smtp')

        save_connector_overrides('smtp', {'EMAIL_HOST': 'mail.example.com'})
        reset_connector_field('smtp', 'EMAIL_HOST')

        db_obj = ConnectorOverride.objects.get(connector_id='smtp')
        self.assertNotIn('EMAIL_HOST', db_obj.overrides)

        with override_settings(EMAIL_HOST='from-settings.example.com'):
            connector = get_connector_by_id('smtp')
        host_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_HOST')
        self.assertEqual(host_field['value'], 'from-settings.example.com')
        self.assertFalse(host_field['overridden'])

    def test_reset_field_on_readonly_connector_raises(self):
        with self.assertRaises(PermissionError):
            reset_connector_field('mysql', 'DB_HOST')

    def test_reset_unknown_field_raises_key_error(self):
        with self.assertRaises(KeyError):
            reset_connector_field('smtp', 'NOT_A_REAL_FIELD')


class AutoSeededFieldsTest(TestCase):
    """A settings.py / .env default is copied into `overrides` on first load, but that is not a human choice: the badge stays 'From .env'."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_auto_seeded_non_empty_default_is_not_overridden(self):
        from django.test import override_settings
        with override_settings(EMAIL_PORT='25'):
            connector = get_connector_by_id('smtp')
        port_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_PORT')
        self.assertEqual(port_field['value'], '25')
        self.assertFalse(port_field['overridden'])

        db_obj = ConnectorOverride.objects.get(connector_id='smtp')
        self.assertIn('EMAIL_PORT', db_obj.overrides)
        self.assertIn('EMAIL_PORT', db_obj.auto_seeded_fields)

    def test_human_save_after_auto_seed_marks_overridden(self):
        from django.test import override_settings
        with override_settings(EMAIL_PORT='25'):
            get_connector_by_id('smtp')

        save_connector_overrides('smtp', {'EMAIL_PORT': '587'})
        connector = get_connector_by_id('smtp')
        port_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_PORT')
        self.assertTrue(port_field['overridden'])

        db_obj = ConnectorOverride.objects.get(connector_id='smtp')
        self.assertNotIn('EMAIL_PORT', db_obj.auto_seeded_fields)

    def test_reset_after_human_save_returns_to_from_env(self):
        from django.test import override_settings
        with override_settings(EMAIL_PORT='25'):
            get_connector_by_id('smtp')

        save_connector_overrides('smtp', {'EMAIL_PORT': '587'})
        reset_connector_field('smtp', 'EMAIL_PORT')

        with override_settings(EMAIL_PORT='25'):
            connector = get_connector_by_id('smtp')
        port_field = next(f for f in connector['fields'] if f['name'] == 'EMAIL_PORT')
        self.assertEqual(port_field['value'], '25')
        self.assertFalse(port_field['overridden'])


class ConnectorTestEndpointTest(TestCase):
    """test_connector() calls the plugin's health_check."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_test_connector_returns_dict_with_success_key(self):
        with patch('connectors.contrib.smtp.connector.health_check', return_value={'success': True, 'message': 'ok'}):
            # We test via the core test_connector which calls health_check from the registry
            result = test_connector('smtp')
        self.assertIn('success', result)
        self.assertIn('message', result)

    def test_test_connector_unknown_raises_key_error(self):
        with self.assertRaises(KeyError):
            test_connector('does_not_exist_xyz')


class ConnectorAPITest(APITestCase):
    """REST API endpoint tests - superuser restriction, list, retrieve, patch, test."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

        self.superuser = User.objects.create_superuser('admin', 'admin@test.com', 'password')
        self.regular_user = User.objects.create_user('user', 'user@test.com', 'password')
        _, self.super_token = AuthToken.objects.create(self.superuser)
        _, self.user_token = AuthToken.objects.create(self.regular_user)

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_list_requires_superuser(self):
        self._auth(self.user_token)
        resp = self.client.get('/api/connectors/')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_unauthenticated_forbidden(self):
        resp = self.client.get('/api/connectors/')
        # DRF/knox return 401 for anonymous requests (no credentials) and
        # reserve 403 for authenticated-but-not-permitted requests.
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_list_superuser_returns_connectors(self):
        self._auth(self.super_token)
        resp = self.client.get('/api/connectors/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsInstance(resp.data, list)
        self.assertGreater(len(resp.data), 0)

    def test_retrieve_returns_connector(self):
        self._auth(self.super_token)
        resp = self.client.get('/api/connectors/smtp/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['id'], 'smtp')

    def test_retrieve_unknown_returns_404(self):
        self._auth(self.super_token)
        resp = self.client.get('/api/connectors/does_not_exist/')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_reveal_requires_superuser(self):
        """?reveal=true must not work for non-superusers."""
        self._auth(self.user_token)
        resp = self.client.get('/api/connectors/smtp/?reveal=true')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_reveal_works_for_superuser(self):
        save_connector_overrides('smtp', {'EMAIL_HOST_PASSWORD': 'secret123'})
        self._auth(self.super_token)
        resp = self.client.get('/api/connectors/smtp/?reveal=true')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        password_field = next(f for f in resp.data['fields'] if f['name'] == 'EMAIL_HOST_PASSWORD')
        self.assertEqual(password_field['value'], 'secret123')

    def test_patch_saves_overrides(self):
        self._auth(self.super_token)
        resp = self.client.patch('/api/connectors/smtp/', {'fields': {'EMAIL_HOST': 'mail.example.com'}}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_test_endpoint_calls_health_check(self):
        self._auth(self.super_token)
        with patch('connectors.contrib.smtp.connector.health_check', return_value={'success': True, 'message': 'ok'}):
            resp = self.client.post('/api/connectors/smtp/test/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn('success', resp.data)

    def test_test_endpoint_returns_refreshed_connector_with_updated_health(self):
        """
        The dashboard updates the health badge from this response directly (no
        page reload needed), so it must carry the connector's fresh health
        status right after the test runs.
        """
        self._auth(self.super_token)
        with patch('connectors.contrib.smtp.connector.health_check', return_value={'success': True, 'message': 'ok'}):
            resp = self.client.post('/api/connectors/smtp/test/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn('connector', resp.data)
        self.assertEqual(resp.data['connector']['id'], 'smtp')
        self.assertEqual(resp.data['connector']['health']['status'], 'healthy')

    def test_reset_field_endpoint_clears_override(self):
        self._auth(self.super_token)
        self.client.patch('/api/connectors/smtp/', {'fields': {'EMAIL_HOST': 'mail.example.com'}}, format='json')
        resp = self.client.post('/api/connectors/smtp/reset-field/', {'field': 'EMAIL_HOST'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        host_field = next(f for f in resp.data['fields'] if f['name'] == 'EMAIL_HOST')
        self.assertFalse(host_field['overridden'])

    def test_reset_field_requires_superuser(self):
        self._auth(self.user_token)
        resp = self.client.post('/api/connectors/smtp/reset-field/', {'field': 'EMAIL_HOST'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_reset_field_on_readonly_connector_returns_403(self):
        self._auth(self.super_token)
        resp = self.client.post('/api/connectors/mysql/reset-field/', {'field': 'DB_HOST'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)


class ConnectorVersionTest(TestCase):
    """Every connector exposes a version string, defaulting to 1.0.0."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_connector_includes_version(self):
        connector = get_connector_by_id('smtp')
        self.assertEqual(connector['version'], '1.0.0')

    def test_all_connectors_have_a_version(self):
        for c in get_all_connectors():
            self.assertIn('version', c)
            self.assertTrue(c['version'])

    def test_connector_includes_author(self):
        connector = get_connector_by_id('smtp')
        self.assertEqual(connector['author'], 'Thales CERT')

    def test_all_connectors_have_an_author(self):
        for c in get_all_connectors():
            self.assertIn('author', c)
            self.assertEqual(c['author'], 'Thales CERT')


class ConnectorHealthTest(TestCase):
    """get_connector_health / record_health_check / test_connector persistence."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False
        ConnectorHealthCheck.objects.all().delete()

    def test_unknown_before_any_test(self):
        health = get_connector_health('smtp')
        self.assertEqual(health['status'], 'unknown')
        self.assertIsNone(health['checked_at'])

    def test_record_health_check_success(self):
        record_health_check('smtp', True, 'Connected to mail.example.com:25')
        health = get_connector_health('smtp')
        self.assertEqual(health['status'], 'healthy')
        self.assertEqual(health['message'], 'Connected to mail.example.com:25')
        self.assertIsNotNone(health['checked_at'])

    def test_record_health_check_failure(self):
        record_health_check('smtp', False, 'Connection refused')
        health = get_connector_health('smtp')
        self.assertEqual(health['status'], 'unhealthy')
        self.assertEqual(health['message'], 'Connection refused')

    def test_test_connector_persists_health_check_result(self):
        with patch('connectors.contrib.smtp.connector.health_check',
                   return_value={'success': True, 'message': 'all good'}):
            test_connector('smtp')
        connector = get_connector_by_id('smtp')
        self.assertEqual(connector['health']['status'], 'healthy')
        self.assertEqual(connector['health']['message'], 'all good')

    def test_connector_dict_includes_health(self):
        connector = get_connector_by_id('smtp')
        self.assertIn('health', connector)
        self.assertIn('status', connector['health'])


class WeeklyHealthCheckJobTest(TestCase):
    """
    run_weekly_health_checks tests every connector (auto-run only) and only
    queues a PendingAction alert for connectors the user has actually
    finished configuring (status == 'configured') that fail.
    """

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False
        ConnectorOverride.objects.all().delete()
        ConnectorHealthCheck.objects.all().delete()
        PendingAction.objects.filter(action_type='connector_health_check').delete()

    @staticmethod
    def _mock_registry(required=True, success=False, message='Connection refused'):
        return {
            'smtp': {
                'definition': {
                    'id': 'smtp', 'name': 'SMTP Email', 'readonly': False,
                    'fields': [{'name': 'EMAIL_HOST', 'required': required}],
                },
                'health_check': MagicMock(return_value={'success': success, 'message': message}),
            },
        }

    def test_all_healthy_creates_no_pending_action(self):
        with patch('connectors.core._get_registry', return_value=self._mock_registry(success=True)):
            run_weekly_health_checks()
        self.assertEqual(PendingAction.objects.filter(action_type='connector_health_check').count(), 0)

    def test_unconfigured_connector_failure_does_not_create_pending_action(self):
        # Required field with no override => status stays 'disabled', not 'configured'.
        with patch('connectors.core._get_registry', return_value=self._mock_registry(required=True, success=False)):
            run_weekly_health_checks()
        self.assertEqual(PendingAction.objects.filter(action_type='connector_health_check').count(), 0)

    def test_configured_connector_failure_creates_pending_action(self):
        ConnectorOverride.objects.create(connector_id='smtp', overrides={'EMAIL_HOST': 'mail.example.com'})
        with patch('connectors.core._get_registry', return_value=self._mock_registry(required=True, success=False)):
            run_weekly_health_checks()
        actions = PendingAction.objects.filter(action_type='connector_health_check')
        self.assertEqual(actions.count(), 1)
        pa = actions.first()
        self.assertEqual(pa.metadata['connector_id'], 'smtp')
        self.assertIn('Connection refused', pa.description)
        self.assertIn('SMTP Email', pa.title)

    def test_repeated_failure_does_not_duplicate_pending_action(self):
        ConnectorOverride.objects.create(connector_id='smtp', overrides={'EMAIL_HOST': 'mail.example.com'})
        with patch('connectors.core._get_registry', return_value=self._mock_registry(required=True, success=False)):
            run_weekly_health_checks()
            run_weekly_health_checks()
        self.assertEqual(PendingAction.objects.filter(action_type='connector_health_check').count(), 1)

    def test_failure_then_recovery_allows_new_alert_after_resolution(self):
        ConnectorOverride.objects.create(connector_id='smtp', overrides={'EMAIL_HOST': 'mail.example.com'})
        with patch('connectors.core._get_registry', return_value=self._mock_registry(required=True, success=False, message='down')):
            run_weekly_health_checks()

        PendingAction.objects.filter(action_type='connector_health_check').update(status='approved')

        with patch('connectors.core._get_registry', return_value=self._mock_registry(required=True, success=False, message='still down')):
            run_weekly_health_checks()

        actions = PendingAction.objects.filter(action_type='connector_health_check')
        self.assertEqual(actions.count(), 2)


# Notifications API
BASE = '/api/connectors/notifications/'


class NotificationAPITest(APITestCase):
    def setUp(self):
        NotificationSetting.objects.all().delete()
        self.superuser = User.objects.create_superuser('notif_admin', 'admin@test.com', 'password')
        self.regular_user = User.objects.create_user('notif_user', 'user@test.com', 'password')
        _, self.super_token = AuthToken.objects.create(self.superuser)
        _, self.user_token = AuthToken.objects.create(self.regular_user)

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_every_endpoint_requires_a_superuser(self):
        self._auth(self.user_token)
        self.assertEqual(self.client.get(BASE).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.patch(BASE + 'data_leak/slack/', {'enabled': True}, format='json').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.post(BASE + 'data_leak/slack/preview/', {}, format='json').status_code, status.HTTP_403_FORBIDDEN)

    def test_anonymous_is_refused(self):
        self.assertEqual(self.client.get(BASE).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_list_describes_every_type_and_channel(self):
        self._auth(self.super_token)
        resp = self.client.get(BASE)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data), 25)
        leak = next(t for t in resp.data if t['id'] == 'data_leak')
        self.assertEqual(leak['module'], 'data_leak')
        self.assertEqual(list(leak['channels']), ['slack', 'citadel', 'thehive', 'email'])
        slack = leak['channels']['slack']
        self.assertFalse(slack['enabled'])
        self.assertEqual(slack['fields'], ['alert', 'keyword_name', 'url'])
        self.assertEqual(slack['available'], [
            {'id': 'alert', 'label': 'Alert', 'required': False},
            {'id': 'keyword_name', 'label': 'Keyword', 'required': False},
            {'id': 'url', 'label': 'Source', 'required': True},
        ])
        self.assertEqual(slack['connector']['id'], 'slack')
        self.assertIn(slack['connector']['status'], ('configured', 'partial', 'disabled'))
        self.assertEqual(leak['channels']['email']['connector']['id'], 'smtp')
        self.assertEqual(leak['channels']['email']['available'], [])
        weekly = next(t for t in resp.data if t['id'] == 'threats_watcher_weeklysummary')
        self.assertNotIn('thehive', weekly['channels'])

    def test_switching_a_channel_on(self):
        self._auth(self.super_token)
        resp = self.client.patch(BASE + 'data_leak/slack/', {'enabled': True}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data['channels']['slack']['enabled'])
        self.assertFalse(resp.data['channels']['citadel']['enabled'])

    def test_choosing_the_fields(self):
        self._auth(self.super_token)
        resp = self.client.patch(BASE + 'data_leak/slack/', {'fields': ['url']}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['channels']['slack']['fields'], ['url'])

    def test_bad_requests_save_nothing(self):
        self._auth(self.super_token)
        cases = [
            ('data_leak/slack/', {'fields': ['keyword_name']}),        # required field missing
            ('data_leak/slack/', {'fields': ['url', 'nope']}),         # unknown field
            ('data_leak/slack/', {'fields': 'url'}),                   # not a list
            ('data_leak/slack/', {'enabled': 'yes'}),                  # not a boolean
            ('data_leak/email/', {'fields': ['url']}),                 # nothing to choose on email
            ('threats_watcher_weeklysummary/thehive/', {'enabled': True}),  # no TheHive message
        ]
        for path, body in cases:
            with self.subTest(path=path, body=body):
                resp = self.client.patch(BASE + path, body, format='json')
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn('error', resp.data)
        self.assertFalse(NotificationSetting.objects.exists())

    def test_unknown_type_and_channel_are_404(self):
        self._auth(self.super_token)
        self.assertEqual(self.client.patch(BASE + 'nope/slack/', {'enabled': True}, format='json').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.patch(BASE + 'data_leak/sms/', {'enabled': True}, format='json').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.post(BASE + 'nope/slack/preview/', {}, format='json').status_code, status.HTTP_404_NOT_FOUND)

    @patch('common.utils.send_citadel_messages.send_citadel_message')
    def test_a_test_goes_to_citadel_marked_as_a_test(self, send):
        send.return_value = (True, '')
        self._auth(self.super_token)
        resp = self.client.post(BASE + 'cyber_watch_cve_hit/citadel/test/')
        self.assertEqual((resp.status_code, resp.data['success']), (status.HTTP_200_OK, True))
        content = send.call_args.args[0]
        self.assertTrue(content['body'].startswith('[TEST] '))
        self.assertTrue(content['formatted_body'].startswith('<strong>[TEST]</strong>'))
        self.assertIn('CVE-2026-12345', content['body'])

    @patch('common.utils.send_slack_messages.send_slack_message')
    def test_a_test_goes_to_slack_marked_as_a_test(self, send):
        send.return_value = (True, '')
        self._auth(self.super_token)
        resp = self.client.post(BASE + 'data_leak/slack/test/')
        self.assertTrue(resp.data['success'])
        self.assertTrue(send.call_args.args[0].startswith('[TEST] '))

    @patch('common.utils.send_citadel_messages.send_citadel_message')
    def test_a_test_that_fails_says_why_and_is_kept_in_the_deliveries(self, send):
        from connectors.models import ConnectorEvent
        send.return_value = (False, '429')
        self._auth(self.super_token)
        resp = self.client.post(BASE + 'data_leak/citadel/test/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data['success'])
        self.assertIn('429', resp.data['message'])
        event = ConnectorEvent.objects.filter(connector_id='citadel').first()
        self.assertEqual((event.ok, event.subject), (False, 'data_leak (test)'))

    def test_a_test_is_only_for_slack_and_citadel_and_for_a_superuser(self):
        self._auth(self.super_token)
        self.assertEqual(self.client.post(BASE + 'data_leak/thehive/test/').status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.post(BASE + 'data_leak/email/test/').status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.post(BASE + 'nope/slack/test/').status_code, status.HTTP_404_NOT_FOUND)
        self._auth(self.user_token)
        self.assertEqual(self.client.post(BASE + 'data_leak/slack/test/').status_code, status.HTTP_403_FORBIDDEN)

    def test_the_words_of_threats_watcher_are_a_valid_paragraph_on_citadel(self):
        from common.core import citadel_content
        from connectors.notifications import get_type
        content = citadel_content('threats_watcher', get_type('threats_watcher').sample())
        self.assertNotIn('<ul>', content['formatted_body'])
        # One line per word, each linking to its page by id, and nothing else to open
        body = content['formatted_body']
        self.assertIn("<a href='https://watcher.example.com/#/threats_watcher?word=11'>ransomware</a>: <strong>6</strong><br>", body)
        self.assertEqual(body.count('<a '), 2)  # the title is not a link
        self.assertNotIn('Open', body)

    def test_preview_of_a_text_channel_uses_the_fields_sent(self):
        self._auth(self.super_token)
        resp = self.client.post(BASE + 'data_leak/slack/preview/', {'fields': ['url']}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['kind'], 'text')
        # What a search found is written so that no preview visits it
        self.assertIn('• *Source:* hxxps://pastebin[.]com/abc123', resp.data['content'])
        self.assertNotIn('*• Keyword:*', resp.data['content'])
        self.assertFalse(NotificationSetting.objects.exists())

    def test_preview_without_fields_uses_the_saved_ones(self):
        self._auth(self.super_token)
        self.client.patch(BASE + 'data_leak/slack/', {'fields': ['url']}, format='json')
        resp = self.client.post(BASE + 'data_leak/slack/preview/', {}, format='json')
        self.assertNotIn('*• Keyword:*', resp.data['content'])

    def test_preview_of_citadel_thehive_and_email(self):
        self._auth(self.super_token)
        citadel = self.client.post(BASE + 'data_leak/citadel/preview/', {}, format='json').data
        self.assertEqual(citadel['kind'], 'html')
        self.assertIn('<strong>Source</strong>: hxxps://pastebin[.]com/abc123', citadel['content'])
        thehive = self.client.post(BASE + 'data_leak/thehive/preview/', {}, format='json').data
        self.assertEqual(thehive['kind'], 'text')
        self.assertTrue(thehive['title'].startswith('New Data Leakage - Alert #'))
        email = self.client.post(BASE + 'data_leak/email/preview/', {}, format='json').data
        self.assertEqual(email['kind'], 'html')
        self.assertEqual(email['title'], '[ALERT #42] Data Leak')
        self.assertIn('<html', email['content'])

    def test_preview_refuses_what_the_save_refuses(self):
        self._auth(self.super_token)
        self.assertEqual(self.client.post(BASE + 'data_leak/slack/preview/', {'fields': ['nope']}, format='json').status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.post(BASE + 'threats_watcher_weeklysummary/thehive/preview/', {}, format='json').status_code, status.HTTP_400_BAD_REQUEST)

    def test_every_type_previews_on_every_channel(self):
        self._auth(self.super_token)
        for item in self.client.get(BASE).data:
            for channel in item['channels']:
                with self.subTest(type=item['id'], channel=channel):
                    resp = self.client.post(f"{BASE}{item['id']}/{channel}/preview/", {}, format='json')
                    self.assertEqual(resp.status_code, status.HTTP_200_OK)
                    self.assertTrue(resp.data['content'])


# Notification catalogue
with open(os.path.join(os.path.dirname(__file__), 'test_data', 'notification_golden.json'), encoding='utf-8') as _f:
    GOLDEN = json.load(_f)

MODULES = {'threats_watcher', 'cyber_watch', 'data_leak', 'dns_finder', 'website_monitoring', 'legitimate_domains', 'watcher'}


class CatalogueShapeTest(SimpleTestCase):
    def test_twenty_five_types_and_eighty_four_channel_pairs(self):
        types = all_types()
        self.assertEqual(len(types), 25)
        self.assertEqual(sum(len(t.channels) for t in types), 84)
        per_channel = {c: sum(1 for t in types if c in t.channels) for c in ('slack', 'citadel', 'thehive', 'email')}
        self.assertEqual(per_channel, {'slack': 24, 'citadel': 24, 'thehive': 11, 'email': 25})

    def test_every_type_has_a_module_and_a_link(self):
        for ntype in all_types():
            with self.subTest(type=ntype.id):
                self.assertIn(ntype.module, MODULES)
                self.assertTrue(ntype.url_suffix.startswith('#'))
                self.assertTrue(ntype.label)

    def test_field_ids_are_unique_within_a_type(self):
        for ntype in all_types():
            ids = [f.id for f in ntype.fields]
            self.assertEqual(len(ids), len(set(ids)), ntype.id)


@patch('connectors.notifications.catalogue.stamp', new=lambda: '27 Nov 16:42')
@patch('connectors.notifications.samples._today', new=lambda: date(2026, 12, 16))
class GoldenMessagesTest(SimpleTestCase):
    """With every field selected, the messages are the ones the hardcoded APP_CONFIG_* dicts produced."""

    def test_default_messages_equal_the_legacy_text(self):
        for ntype in all_types():
            ctx = ntype.sample()
            for channel in ('slack', 'citadel'):
                if channel in ntype.layouts:
                    with self.subTest(type=ntype.id, channel=channel):
                        self.assertEqual(render_text(ntype, channel, ctx), GOLDEN[f'{ntype.id}/{channel}'])
            if 'thehive' in ntype.layouts:
                with self.subTest(type=ntype.id, channel='thehive'):
                    self.assertEqual(render_text(ntype, 'thehive', ctx), GOLDEN[f'{ntype.id}/thehive'])
                    self.assertEqual(render_title(ntype, ctx), GOLDEN[f'{ntype.id}/thehive_title'])
            if ntype.email:
                with self.subTest(type=ntype.id, channel='email'):
                    self.assertEqual(ntype.email.subject.format(**ctx), GOLDEN[f'{ntype.id}/email_subject'])

    def test_the_fixed_alert_of_a_group_notification_is_unchanged(self):
        ntype = get_type('dns_finder')
        ctx = ntype.sample()
        layout = ntype.thehive_per_alert
        self.assertEqual(layout.title.format(**ctx), GOLDEN['dns_finder/per_alert_title'])
        self.assertEqual(render_per_alert("dns_finder", ctx)[1], GOLDEN["dns_finder/per_alert"])


@patch('connectors.notifications.catalogue.stamp', new=lambda: '27 Nov 16:42')
class RoomLinksTest(SimpleTestCase):
    """Slack and Citadel: a plain title, one link on the object, no date line, no intro that says nothing."""

    HREF = re.compile(r"href='([^']*)'|<([^|<>]+)\|")

    def _rooms(self):
        for ntype in all_types():
            for channel in ('slack', 'citadel'):
                if channel in ntype.layouts:
                    yield ntype, channel, render_text(ntype, channel, ntype.sample())

    def test_every_link_leads_to_watcher(self):
        for ntype, channel, text in self._rooms():
            for found in self.HREF.findall(text):
                with self.subTest(type=ntype.id, channel=channel):
                    self.assertTrue((found[0] or found[1]).startswith('https://watcher.example.com/'))

    def test_one_link_at_most_and_no_open_in_watcher_line(self):
        for ntype, channel, text in self._rooms():
            with self.subTest(type=ntype.id, channel=channel):
                self.assertNotIn('Open ', text)
                self.assertNotIn('27 Nov 16:42', text)
                # A word, or a title and a word, or a title and its first items: every link leads to Watcher (see above)
                if ntype.id == 'threats_watcher_weeklysummary':
                    self.assertEqual(len(self.HREF.findall(text)), 0)
                elif ntype.id not in ('threats_watcher', 'legitimate_domain_expiring_group', 'data_leak_group',
                                      'dns_finder_group'):
                    self.assertEqual(len(self.HREF.findall(text)), 1)  # the object, never the title

    def test_the_title_is_never_a_link_nor_a_colour(self):
        colours = '\U0001F534\U0001F7E0\U0001F7E1\U0001F535\U0001F7E2'
        for ntype, channel, text in self._rooms():
            with self.subTest(type=ntype.id, channel=channel):
                title = text.split('</h4>')[0] if channel == 'citadel' else text.split('\n')[0]
                self.assertNotIn('<http', title)
                self.assertNotIn('<a ', title)
                self.assertEqual([c for c in text if c in colours], [])  # no colour dot anywhere


    def test_a_defanged_domain_is_never_a_link_target(self):
        for ntype, channel, text in self._rooms():
            for found in self.HREF.findall(text):
                self.assertNotIn('[.]', found[0] or found[1])

    def test_the_two_short_intros_are_kept(self):
        for type_id in ('site_domain_expiring', 'site_domain_available'):
            ntype = get_type(type_id)
            self.assertIn('\n' + {'site_domain_expiring': 'It may become', 'site_domain_available': 'Register it'}[type_id],
                          render_text(ntype, 'slack', ntype.sample()))

    def test_the_headline_is_escaped_for_each_channel_once(self):
        ntype = get_type('data_leak_group')
        ctx = {**ntype.sample(), 'keyword': "a&b <i> | 'q'", 'items': []}
        slack = render_text(ntype, 'slack', ctx)
        self.assertIn('a&amp;b &lt;i&gt; | ', slack)
        self.assertEqual(slack.count('|'), 1)  # the one of the keyword: the title is not a link
        citadel = render_text(ntype, 'citadel', ctx)
        self.assertIn('a&amp;b &lt;i&gt; | &#x27;q&#x27;', citadel)
        # A value a sender already escaped is not escaped again
        done = render_text(ntype, 'citadel', {**ntype.sample(), 'keyword': 'a &amp; b', 'items': []})
        self.assertIn('a &amp; b', done)
        self.assertNotIn('&amp;amp;', done)

    def test_a_link_without_a_web_address_is_plain_text(self):
        ntype = get_type('data_leak_group')
        for bad in ('javascript:alert(1)', '', None):
            text = render_text(ntype, 'citadel', {**ntype.sample(), 'object_url': bad, 'items': []})
            self.assertNotIn('<a ', text)

    def test_the_words_come_one_per_line_with_their_link(self):
        ntype = get_type('threats_watcher')
        slack = render_text(ntype, 'slack', ntype.sample())
        self.assertIn('• <https://watcher.example.com/#/threats_watcher?word=11|ransomware>: 6', slack)
        self.assertIn('• <https://watcher.example.com/#/threats_watcher?word=12|phishing kit>: 3', slack)

    def test_the_alert_number_is_kept_as_a_field(self):
        text = render_text(get_type('data_leak'), 'slack', get_type('data_leak').sample())
        self.assertIn('Alert:* <https://watcher.example.com/#data_leak|#42>', text)


class MessageRulesTest(TestCase):
    """What every message follows: the colour and the emoji of a title, the addresses of strangers, one rendering."""

    def test_every_title_is_one_emoji_then_a_space_and_no_colour(self):
        for ntype in all_types():
            ctx = ntype.sample()
            for channel in ('slack', 'citadel'):
                if channel not in ntype.layouts:
                    continue
                head = re.sub(r'<[^>]+>', '', render_text(ntype, channel, ctx)).lstrip('*').split('\n')[0]
                with self.subTest(type=ntype.id, channel=channel):
                    self.assertRegex(head, r'^[^\x00-\x7f]+ [A-Za-z0-9"]')  # the emoji of the type, a space, the text
                    self.assertNotRegex(head, '[\U0001F534\U0001F7E0\U0001F7E1\U0001F535\U0001F7E2]')
                    self.assertNotRegex(head, r'[\U0001F300-\U0001FAFF]\w')  # an emoji never touches a letter
                    self.assertNotIn('  ', head)

    def test_what_a_stranger_wrote_is_defanged_and_what_is_ours_is_not(self):
        for type_id, key in (('data_leak', 'url'), ('article_rule_hit', 'article_url')):
            ntype = get_type(type_id)
            ctx = {**ntype.sample(), key: 'https://evil.example/path'}
            for channel in ('slack', 'citadel'):
                text = render_text(ntype, channel, ctx)
                self.assertIn('hxxps://evil[.]example/path', text)
                self.assertNotIn('https://evil.example', text)
        slack = render_text(get_type('data_leak'), 'slack', get_type('data_leak').sample())
        self.assertIn('https://watcher.example.com/', slack)  # the link to Watcher stays a link

    def test_slack_is_told_not_to_unfurl_links(self):
        from common.utils.send_slack_messages import send_slack_message
        with patch('common.utils.send_slack_messages.get_slack_config', return_value={'token': 'x', 'channel': 'c'}), \
                patch('common.utils.send_slack_messages.requests.post') as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {'ok': True}
            send_slack_message('hello', 'c', 'test')
        payload = post.call_args.kwargs['json']
        self.assertIs(payload['unfurl_links'], False)
        self.assertIs(payload['unfurl_media'], False)

    def test_a_test_is_the_message_of_a_real_one(self):
        from connectors.notifications import preview
        ntype = get_type('threats_watcher')
        for channel in ('slack', 'citadel'):
            shown = preview('threats_watcher', channel)
            content = shown['content']
            self.assertRegex(content, r'🔥 Trendy')  # the emoji of the title is there
            self.assertNotIn(' - ', content)
            self.assertNotRegex(content, r'\[[a-z.]+\.example\.com\]')
            if channel == 'citadel':
                self.assertNotRegex(content, r'(<br>)\s*$')

    def test_the_grouped_expiry_message_inherits_the_switch_of_the_single_one(self):
        from connectors.notifications import get_setting
        NotificationSetting.objects.all().delete()
        self.assertFalse(get_setting('legitimate_domain_expiring_group', 'slack')[0])
        save_setting('legitimate_domain_expiring', 'slack', enabled=True)
        self.assertTrue(get_setting('legitimate_domain_expiring_group', 'slack')[0])
        save_setting('legitimate_domain_expiring_group', 'slack', enabled=False)
        self.assertFalse(get_setting('legitimate_domain_expiring_group', 'slack')[0])  # its own choice wins

    def test_a_keyword_that_looks_like_a_domain_is_defanged_and_another_is_not(self):
        ntype = get_type('data_leak')
        for keyword, shown in (('example.com', 'example[.]com'), ('my secret', 'my secret'), ('v1.2', 'v1.2')):
            for channel in ('slack', 'citadel'):
                text = render_text(ntype, channel, {**ntype.sample(), 'keyword_name': keyword})
                self.assertIn(shown, text)

    def test_the_dates_of_an_example_follow_the_day(self):
        from connectors.notifications import samples
        with patch('connectors.notifications.samples._today', new=lambda: date(2027, 3, 1)):
            self.assertEqual(samples.legitimate_domain_expiring()['expiry'], '2027-03-13')
            self.assertEqual(samples.legitimate_domain_expired()['expiry'], '2027-02-28')

    def test_no_message_uses_a_dot_to_separate_what_it_says(self):
        for ntype in all_types():
            for channel in ('slack', 'citadel'):
                if channel in ntype.layouts and ntype.id not in ('threats_watcher_weeklysummary',):
                    with self.subTest(type=ntype.id, channel=channel):
                        self.assertNotIn(' · ', render_text(ntype, channel, ntype.sample()))

    def test_a_group_names_its_status_and_gives_three_examples(self):
        for type_id in ('data_leak_group', 'dns_finder_group'):
            ntype = get_type(type_id)
            for channel in ('slack', 'citadel'):
                text = render_text(ntype, channel, ntype.sample())
                self.assertEqual(len(re.findall(r'#/(?:data_leak|dns_finder)\?(?:alert|tab=threats&(?:amp;)?threat)=\d+', text)), 3)

    def test_a_line_without_a_value_is_left_out(self):
        ntype = get_type('site_domain_expiring')
        for blank in (None, '', 'None'):
            text = render_text(ntype, 'slack', {**ntype.sample(), 'actions': blank})
            self.assertNotIn('Actions', text)


class WatcherHealthMessageTest(SimpleTestCase):
    """The health notification: the title links to the jobs page, the lines are escaped for the channel."""

    def test_the_title_is_the_link_and_the_three_parts_are_there(self):
        ntype = get_type('watcher_health')
        slack = render_text(ntype, 'slack', ntype.sample())
        self.assertTrue(slack.startswith('*🩺 Watcher health: 1 new'))
        for part in ('*New*', '*Still open*', '*Recovered*'):
            self.assertIn(part, slack)
        citadel = render_text(ntype, 'citadel', ntype.sample())
        self.assertIn("<a href='https://watcher.example.com/#/connectors?tab=jobs'>Scheduled jobs</a>", citadel)
        self.assertNotIn('Open ', slack + citadel)

    def test_it_is_off_until_a_superuser_switches_it_on(self):
        self.assertEqual(get_type('watcher_health').module, 'watcher')


class FieldChoiceTest(SimpleTestCase):
    def test_every_field_can_be_left_out_on_its_own(self):
        for ntype in all_types():
            ctx = ntype.sample()
            for channel in ('slack', 'citadel', 'thehive'):
                if channel not in ntype.layouts:
                    continue
                full = render_text(ntype, channel, ctx)
                for f in ntype.fields_for(channel):
                    if f.required:
                        continue
                    # A field the sample leaves empty (the note of an analyst) shows nothing to leave out
                    if f.optional and catalogue._is_blank(f.line(channel), ctx):
                        continue
                    with self.subTest(type=ntype.id, channel=channel, field=f.id):
                        shown = [i for i in ntype.default_fields(channel) if i != f.id]
                        self.assertNotEqual(render_text(ntype, channel, ctx, shown), full)

    def test_only_the_required_fields_still_make_a_message(self):
        for ntype in all_types():
            ctx = ntype.sample()
            for channel in ('slack', 'citadel', 'thehive'):
                if channel not in ntype.layouts:
                    continue
                required = [f.id for f in ntype.fields_for(channel) if f.required]
                with self.subTest(type=ntype.id, channel=channel):
                    self.assertTrue(render_text(ntype, channel, ctx, required))


class EmailPreviewTest(SimpleTestCase):
    def test_every_sample_email_renders(self):
        for ntype in all_types():
            if not ntype.email:
                continue
            ctx = ntype.sample()
            with self.subTest(type=ntype.id):
                body = ntype.email.sample_body(ctx)
                self.assertIn('<html', body)
                self.assertTrue(ntype.email.subject.format(**ctx))


# Notification settings
def _sample():
    return {'name': 'example.com', 'count': 3, 'details_url': 'https://watcher.test/#/x'}


TYPE = NotificationType(
    id='test_type', label='Test type', module='data_leak', url_suffix='#/x', sample=_sample,
    fields=(
        Field('name', 'Name', slack='*• Name:* {name}\n', citadel='<li>Name: {name}</li>', thehive='Name: {name}\n', required=True),
        Field('count', 'Count', slack='*• Count:* {count}\n', citadel='<li>Count: {count}</li>', thehive='Count: {count}\n'),
        Field('note', 'Note', thehive='Note: fixed\n'),
    ),
    layouts={
        'slack': Layout(head='*Test {name}*\n\n', tail='\nMore: {details_url}'),
        'citadel': Layout(head='<ul>', tail='</ul>'),
        'thehive': Layout(head='**Alert**\n', title='Test - {name}'),
    },
    email=EmailSpec(subject='[TEST] {name}', sample_body=lambda ctx: '<html></html>'),
    thehive_meta={'severity': 2, 'tlp': 1, 'pap': 1},
    thehive_per_alert=Layout(head='per alert {name}', title='Per alert {name}'),
)

ONLY_SLACK = NotificationType(
    id='only_slack', label='Only Slack', module='data_leak', url_suffix='#/x', sample=_sample,
    layouts={'slack': Layout(head='fixed {name}')},
)


class RenderTest(SimpleTestCase):
    def test_every_field_is_shown_by_default(self):
        self.assertEqual(
            render_text(TYPE, 'slack', _sample()),
            '*Test example.com*\n\n*• Name:* example.com\n*• Count:* 3\n\nMore: https://watcher.test/#/x',
        )

    def test_only_the_selected_fields_are_shown(self):
        self.assertEqual(
            render_text(TYPE, 'slack', _sample(), ['name']),
            '*Test example.com*\n\n*• Name:* example.com\n\nMore: https://watcher.test/#/x',
        )

    def test_lines_follow_the_catalogue_order_not_the_selection_order(self):
        self.assertEqual(render_text(TYPE, 'slack', _sample(), ['count', 'name']), render_text(TYPE, 'slack', _sample()))

    def test_a_field_without_a_line_for_the_channel_is_skipped(self):
        self.assertEqual(render_text(TYPE, 'citadel', _sample()), '<ul><li>Name: example.com</li><li>Count: 3</li></ul>')
        self.assertEqual(render_text(TYPE, 'thehive', _sample()), '**Alert**\nName: example.com\nCount: 3\nNote: fixed\n')

    def test_values_that_contain_braces_are_not_formatted_again(self):
        ctx = {**_sample(), 'name': '{oops}'}
        self.assertIn('{oops}', render_text(TYPE, 'slack', ctx))

    def test_thehive_title(self):
        self.assertEqual(render_title(TYPE, _sample()), 'Test - example.com')

    def test_channels_and_fields_of_a_type(self):
        self.assertEqual(TYPE.channels, ('slack', 'citadel', 'thehive', 'email'))
        self.assertEqual(ONLY_SLACK.channels, ('slack',))
        self.assertEqual(TYPE.fields_for('email'), ())
        self.assertEqual(TYPE.default_fields('slack'), ['name', 'count'])
        self.assertEqual(TYPE.default_fields('thehive'), ['name', 'count', 'note'])


class StoreTest(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(catalogue._TYPES, {'test_type': TYPE, 'only_slack': ONLY_SLACK}))

    def test_no_row_means_off_with_every_field(self):
        self.assertEqual(get_setting('test_type', 'slack'), (False, ['name', 'count']))
        self.assertFalse(is_enabled('test_type', 'slack'))

    def test_switching_on_keeps_the_default_fields(self):
        self.assertEqual(save_setting('test_type', 'slack', enabled=True), (True, ['name', 'count']))
        self.assertTrue(is_enabled('test_type', 'slack'))
        self.assertIsNone(NotificationSetting.objects.get(notification_type='test_type', channel='slack').selected_fields)

    def test_choosing_fields(self):
        save_setting('test_type', 'slack', fields=['name'])
        self.assertEqual(get_setting('test_type', 'slack'), (False, ['name']))
        self.assertEqual(NotificationSetting.objects.get(notification_type='test_type', channel='slack').selected_fields, ['name'])

    def test_choosing_every_field_is_stored_as_not_chosen(self):
        save_setting('test_type', 'slack', fields=['count', 'name'])
        self.assertIsNone(NotificationSetting.objects.get(notification_type='test_type', channel='slack').selected_fields)

    def test_the_two_settings_are_independent(self):
        save_setting('test_type', 'slack', enabled=True, fields=['name'])
        save_setting('test_type', 'slack', enabled=False)
        self.assertEqual(get_setting('test_type', 'slack'), (False, ['name']))

    def test_a_required_field_cannot_be_removed(self):
        with self.assertRaisesMessage(ValueError, 'name'):
            save_setting('test_type', 'slack', fields=['count'])

    def test_an_unknown_field_is_refused(self):
        with self.assertRaisesMessage(ValueError, 'nope'):
            save_setting('test_type', 'slack', fields=['name', 'nope'])

    def test_fields_must_be_a_list_of_strings(self):
        with self.assertRaises(ValueError):
            save_setting('test_type', 'slack', fields='name')
        with self.assertRaises(ValueError):
            save_setting('test_type', 'slack', fields=[1])

    def test_enabled_must_be_a_boolean(self):
        with self.assertRaises(ValueError):
            save_setting('test_type', 'slack', enabled='yes')

    def test_unknown_type_and_unknown_channel(self):
        with self.assertRaises(KeyError):
            save_setting('missing', 'slack', enabled=True)
        with self.assertRaises(KeyError):
            save_setting('test_type', 'sms', enabled=True)

    def test_a_channel_the_type_does_not_have(self):
        with self.assertRaisesMessage(ValueError, 'no citadel message'):
            save_setting('only_slack', 'citadel', enabled=True)

    def test_email_has_no_fields_to_choose(self):
        with self.assertRaises(ValueError):
            save_setting('test_type', 'email', fields=['name'])
        self.assertEqual(save_setting('test_type', 'email', enabled=True), (True, []))

    def test_stale_field_ids_are_ignored_and_required_fields_always_shown(self):
        NotificationSetting.objects.create(notification_type='test_type', channel='slack', selected_fields=['gone'])
        self.assertEqual(get_setting('test_type', 'slack'), (False, ['name']))
        NotificationSetting.objects.filter(notification_type='test_type', channel='slack').update(selected_fields=['count'])
        self.assertEqual(get_setting('test_type', 'slack'), (False, ['name', 'count']))

    def test_render_message_uses_the_saved_fields(self):
        save_setting('test_type', 'slack', fields=['name'])
        self.assertNotIn('Count', render_message('test_type', 'slack', _sample()))
        self.assertIn('Name', render_message('test_type', 'slack', _sample()))

    def test_title_subject_meta_and_per_alert_text(self):
        self.assertEqual(render_thehive_title('test_type', _sample()), 'Test - example.com')
        self.assertEqual(email_subject('test_type', _sample()), '[TEST] example.com')
        self.assertEqual(thehive_meta('test_type'), {'severity': 2, 'tlp': 1, 'pap': 1})
        self.assertEqual(render_per_alert('test_type', _sample()), ('Per alert example.com', 'per alert example.com'))


# Notification delivery
class DeliveryTest(TestCase):
    def setUp(self):
        # The test database starts with every setting seeded (off): the tests switch on what they need.
        NotificationSetting.objects.all().delete()
        self.alert = Alert.objects.create(
            keyword=Keyword.objects.create(name='example.com'), url='https://pastebin.com/abc', content='leaked')
        self.user = User.objects.create_user('recipient', 'recipient@test.com', 'pass')
        self.slack = self.enterContext(patch('common.core.send_slack_message'))
        self.citadel = self.enterContext(patch('common.core.send_citadel_message'))
        self.thehive = self.enterContext(patch('common.core.send_thehive_alert'))
        self.email = self.enterContext(patch('common.core.send_email_notifications'))

    def _send(self, subscribers=None):
        send_app_specific_notifications(
            'data_leak', {'alert': self.alert}, Subscriber.objects.all() if subscribers is None else subscribers)

    def test_nothing_is_sent_until_a_channel_is_switched_on(self):
        Subscriber.objects.create(user_rec=self.user, email=True)
        self._send()
        for mock in (self.slack, self.citadel, self.thehive, self.email):
            mock.assert_not_called()

    def test_slack_goes_out_without_any_subscriber(self):
        save_setting('data_leak', 'slack', enabled=True)
        self._send(Subscriber.objects.none())
        self.slack.assert_called_once()
        self.assertIn('hxxps://pastebin[.]com/abc', self.slack.call_args[0][0])

    def test_the_message_shows_only_the_chosen_fields(self):
        save_setting('data_leak', 'slack', enabled=True, fields=['url'])
        self._send()
        text = self.slack.call_args[0][0]
        self.assertNotIn('*• Keyword:*', text)
        self.assertIn('• *Source:* hxxps://pastebin[.]com/abc', text)

    def test_citadel_and_thehive_follow_their_own_switch(self):
        save_setting('data_leak', 'citadel', enabled=True)
        save_setting('data_leak', 'thehive', enabled=True)
        self._send()
        self.citadel.assert_called_once()
        self.assertIn('hxxps://pastebin[.]com/abc', self.citadel.call_args.kwargs['content']['formatted_body'])
        self.thehive.assert_called_once()
        self.assertTrue(self.thehive.call_args.kwargs['title'].startswith('New Data Leakage - Alert #'))

    def test_email_needs_the_switch_and_a_recipient(self):
        Subscriber.objects.create(user_rec=self.user, email=True)
        self._send()
        self.email.assert_not_called()

        save_setting('data_leak', 'email', enabled=True)
        Subscriber.objects.all().update(email=False)
        self._send()
        self.email.assert_not_called()

        Subscriber.objects.all().update(email=True)
        self._send()
        self.email.assert_called_once()
        self.assertEqual(self.email.call_args[0][2], ['recipient@test.com'])

    def test_a_failing_channel_does_not_stop_the_others(self):
        Subscriber.objects.create(user_rec=self.user, email=True)
        save_setting('data_leak', 'slack', enabled=True)
        save_setting('data_leak', 'email', enabled=True)
        self.slack.side_effect = RuntimeError('Slack is down')
        self._send()
        self.email.assert_called_once()

    def test_a_failing_setting_read_does_not_raise_and_sends_nothing(self):
        Subscriber.objects.create(user_rec=self.user, email=True)
        with patch('common.core.is_enabled', side_effect=RuntimeError('db down')):
            self._send()
        for mock in (self.slack, self.citadel, self.thehive, self.email):
            mock.assert_not_called()

    def test_a_failing_setting_read_on_one_channel_does_not_stop_the_others(self):
        from connectors.notifications import is_enabled as real_is_enabled
        Subscriber.objects.create(user_rec=self.user, email=True)
        save_setting('data_leak', 'slack', enabled=True)
        save_setting('data_leak', 'email', enabled=True)

        def flaky(type_id, channel):
            if channel == 'slack':
                raise RuntimeError('db down')
            return real_is_enabled(type_id, channel)

        with patch('common.core.is_enabled', side_effect=flaky):
            self._send()
        self.slack.assert_not_called()
        self.email.assert_called_once()

    def test_group_notification_follows_the_settings(self):
        context = {'keyword': 'example.com', 'alerts_number': 3}
        send_app_specific_notifications_group('data_leak_group', context, Subscriber.objects.none())
        self.slack.assert_not_called()

        save_setting('data_leak_group', 'slack', enabled=True)
        send_app_specific_notifications_group('data_leak_group', context, Subscriber.objects.none())
        self.slack.assert_called_once()
        self.assertIn('3 data leak alerts', self.slack.call_args[0][0])

    def test_a_failing_setting_read_does_not_raise_for_the_group_thehive_alert(self):
        with patch('common.core.is_enabled', side_effect=RuntimeError('db down')):
            send_only_thehive_notifications('data_leak', {'alert': self.alert}, Subscriber.objects.none())
        self.thehive.assert_not_called()

    def test_one_thehive_alert_per_alert_of_a_group(self):
        send_only_thehive_notifications('data_leak', {'alert': self.alert}, Subscriber.objects.none())
        self.thehive.assert_not_called()

        save_setting('data_leak', 'thehive', enabled=True)
        send_only_thehive_notifications('data_leak', {'alert': self.alert}, Subscriber.objects.none())
        self.thehive.assert_called_once()
        self.assertEqual(self.thehive.call_args.kwargs['severity'], 1)


class DnsFinderTheHiveTest(TestCase):
    """DNS Finder opens its own TheHive alert (search for the parent domain first) inside the generic sender."""

    def setUp(self):
        NotificationSetting.objects.all().delete()
        monitored = DnsMonitored.objects.create(domain_name='example.com')
        twisted = DnsTwisted.objects.create(domain_name='evil.example.com', dns_monitored=monitored)
        self.alert = DnsAlert.objects.create(
            dns_twisted=twisted, source=DnsAlert.SOURCE_DNSTWIST, trigger='dnstwist')
        self.context = {'alert': self.alert, 'source': DnsAlert.SOURCE_DNSTWIST}
        self.slack = self.enterContext(patch('common.core.send_slack_message'))
        self.email = self.enterContext(patch('common.core.send_email_notifications'))
        self.search_ticket = self.enterContext(
            patch('common.utils.update_thehive.search_thehive_for_ticket_id', return_value=(None, None)))
        self.search_observable = self.enterContext(
            patch('common.utils.update_thehive.search_thehive_for_observable', return_value=(None, None)))
        self.update_alert = self.enterContext(patch('common.core.update_existing_alert_case'))
        self.create_alert = self.enterContext(patch('common.core.create_new_alert'))

    def _send(self):
        send_app_specific_notifications('dns_finder', self.context, Subscriber.objects.none())

    def test_a_new_thehive_alert_carries_the_catalogue_title_and_meta(self):
        save_setting('dns_finder', 'thehive', enabled=True)
        self._send()
        self.create_alert.assert_called_once()
        kwargs = self.create_alert.call_args.kwargs
        self.assertEqual(kwargs['title'], 'New Twisted DNS found - example[.]com')
        self.assertEqual((kwargs['severity'], kwargs['tlp'], kwargs['pap']), (1, 1, 1))

    def test_nothing_goes_to_thehive_while_it_is_switched_off(self):
        self._send()
        self.create_alert.assert_not_called()
        self.search_observable.assert_not_called()

    def test_a_failing_thehive_block_does_not_stop_slack(self):
        save_setting('dns_finder', 'thehive', enabled=True)
        save_setting('dns_finder', 'slack', enabled=True)
        self.create_alert.side_effect = RuntimeError('TheHive is down')
        self._send()
        self.slack.assert_called_once()

    def test_an_error_before_the_thehive_calls_does_not_stop_slack(self):
        save_setting('dns_finder', 'thehive', enabled=True)
        save_setting('dns_finder', 'slack', enabled=True)
        with patch('common.core.generate_ref', side_effect=RuntimeError('no reference available')):
            self._send()
        self.slack.assert_called_once()
        self.create_alert.assert_not_called()


class UdrpDeliveryTest(TestCase):
    """UDRP decisions: Slack and Citadel raised KeyError before (the legacy dicts had no channel or room)."""

    def setUp(self):
        from types import SimpleNamespace
        NotificationSetting.objects.all().delete()
        self.site = SimpleNamespace(domain_name='example.com', ticket_id='T-1')
        # The TheHive comment is not part of this feature and would call the real TheHive if it is configured.
        self.enterContext(patch('site_monitoring.udrp._notify_thehive'))
        self.slack = self.enterContext(patch('common.utils.send_slack_messages.send_slack_message'))
        self.citadel = self.enterContext(patch('common.utils.send_citadel_messages.send_citadel_message'))
        self.email = self.enterContext(patch('common.utils.send_email_notifications.send_email_notifications'))
        self.enterContext(patch('connectors.core.get_slack_config', return_value={'token': 't', 'channel': 'C1'}))
        self.enterContext(patch(
            'connectors.core.get_citadel_config', return_value={'url': 'https://c', 'token': 't', 'room_id': '!room'}))

    def _notify(self):
        from site_monitoring.udrp import notify_udrp_decision
        notify_udrp_decision(self.site, 'won')

    def test_nothing_goes_out_until_a_channel_is_switched_on(self):
        self._notify()
        for mock in (self.slack, self.citadel, self.email):
            mock.assert_not_called()

    def test_slack_uses_the_configured_channel(self):
        save_setting('udrp_decision', 'slack', enabled=True)
        self._notify()
        self.slack.assert_called_once()
        content, channel = self.slack.call_args[0][:2]
        self.assertEqual(channel, 'C1')
        self.assertIn('example[.]com', content)

    def test_citadel_uses_the_configured_room(self):
        save_setting('udrp_decision', 'citadel', enabled=True)
        self._notify()
        self.citadel.assert_called_once()
        self.assertEqual(self.citadel.call_args.kwargs['room_id'], '!room')
        self.assertIn('example[.]com', self.citadel.call_args.kwargs['content']['formatted_body'])

    def _switch_on_all_channels(self):
        from site_monitoring.models import Subscriber as SiteSubscriber
        user = User.objects.create_user('udrp_recipient', 'udrp@test.com', 'pass')
        SiteSubscriber.objects.create(user_rec=user, email=True)
        for channel in ('slack', 'citadel', 'email'):
            save_setting('udrp_decision', channel, enabled=True)

    def test_a_failing_slack_does_not_stop_citadel_and_email(self):
        self._switch_on_all_channels()
        self.slack.side_effect = RuntimeError('Slack is down')
        self._notify()
        self.citadel.assert_called_once()
        self.email.assert_called_once()

    def test_a_failing_citadel_does_not_stop_email(self):
        self._switch_on_all_channels()
        self.citadel.side_effect = RuntimeError('Citadel is down')
        self._notify()
        self.slack.assert_called_once()
        self.email.assert_called_once()

    def test_email_goes_to_the_site_monitoring_subscribers(self):
        from site_monitoring.models import Subscriber as SiteSubscriber
        user = User.objects.create_user('udrp_recipient', 'udrp@test.com', 'pass')
        SiteSubscriber.objects.create(user_rec=user, email=True)
        save_setting('udrp_decision', 'email', enabled=True)
        self._notify()
        self.email.assert_called_once()
        subject, _body, recipients = self.email.call_args[0][:3]
        self.assertEqual(subject, '[UDRP DECISION] example[.]com')
        self.assertEqual(recipients, ['udrp@test.com'])


TICKET_AWARE = {'website_monitoring', 'udrp_decision', 'dns_finder', 'site_domain_expiring', 'site_domain_available'}
THEHIVE_CFG = {'url': 'https://thehive.example', 'key': 'k', 'custom_field': 'watcher-id', 'verify_ssl': True,
               'tags': [], 'email_sender': 'watcher@example.com'}


def _case_search(case=True, alert=False):
    """A mocked search_thehive_for_ticket_id: a case and/or an alert for any ticket."""
    def search(ticket_id, url, key, item_type=None):
        if item_type == 'case' and case:
            return 'case', {'_id': 'case-1'}
        if item_type == 'alert' and alert:
            return 'alert', {'_id': 'alert-1'}
        return None, None
    return search


class TicketAwareSettingTest(APITestCase):
    """The "Notify even when a TheHive case exists" box of Slack and Citadel: saved, read, refused where it means nothing."""

    def setUp(self):
        NotificationSetting.objects.all().delete()
        self.superuser = User.objects.create_superuser('ticket_admin', 'admin@test.com', 'password')
        self.user = User.objects.create_user('ticket_user', 'user@test.com', 'password')
        _, self.super_token = AuthToken.objects.create(self.superuser)
        _, self.user_token = AuthToken.objects.create(self.user)

    def test_only_the_five_notifications_about_a_monitored_website_are_ticket_aware(self):
        self.assertEqual({t.id for t in all_types() if t.ticket_aware}, TICKET_AWARE)
        self.assertFalse(get_type('dns_finder_cert_transparency').ticket_aware)
        self.assertFalse(get_type('dns_finder_group').ticket_aware)

    def test_it_is_ticked_by_default_and_shown_on_slack_and_citadel_only(self):
        from connectors.notifications import describe, notify_if_ticket
        site = describe('website_monitoring')
        self.assertTrue(site['ticket_aware'])
        self.assertIs(site['channels']['slack']['notify_if_ticket'], True)
        self.assertIs(site['channels']['citadel']['notify_if_ticket'], True)
        self.assertNotIn('notify_if_ticket', site['channels']['thehive'])
        self.assertNotIn('notify_if_ticket', site['channels']['email'])
        leak = describe('data_leak')
        self.assertFalse(leak['ticket_aware'])
        self.assertNotIn('notify_if_ticket', leak['channels']['slack'])
        self.assertTrue(notify_if_ticket('website_monitoring', 'slack'))
        self.assertTrue(notify_if_ticket('data_leak', 'slack'))

    def test_it_is_saved_per_channel(self):
        from connectors.notifications import describe, notify_if_ticket
        save_setting('udrp_decision', 'slack', notify_if_ticket=False)
        self.assertFalse(notify_if_ticket('udrp_decision', 'slack'))
        self.assertTrue(notify_if_ticket('udrp_decision', 'citadel'))
        self.assertIs(describe('udrp_decision')['channels']['slack']['notify_if_ticket'], False)
        # Another change of the channel leaves it as it is
        save_setting('udrp_decision', 'slack', enabled=True)
        self.assertFalse(notify_if_ticket('udrp_decision', 'slack'))
        save_setting('udrp_decision', 'slack', notify_if_ticket=True)
        self.assertTrue(notify_if_ticket('udrp_decision', 'slack'))

    def test_it_is_refused_where_it_means_nothing(self):
        for type_id, channel, value in (('data_leak', 'slack', False), ('dns_finder_group', 'citadel', False),
                                        ('website_monitoring', 'thehive', False), ('website_monitoring', 'email', False),
                                        ('website_monitoring', 'slack', 'no')):
            with self.subTest(type_id=type_id, channel=channel, value=value):
                with self.assertRaises(ValueError):
                    save_setting(type_id, channel, notify_if_ticket=value)
        self.assertFalse(NotificationSetting.objects.filter(notify_if_ticket=False).exists())

    def test_the_api_saves_it_for_a_superuser_only(self):
        url = BASE + 'website_monitoring/citadel/'
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.user_token}')
        self.assertEqual(self.client.patch(url, {'notify_if_ticket': False}, format='json').status_code,
                         status.HTTP_403_FORBIDDEN)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.super_token}')
        resp = self.client.patch(url, {'notify_if_ticket': False}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIs(resp.data['channels']['citadel']['notify_if_ticket'], False)
        self.assertIs(resp.data['channels']['slack']['notify_if_ticket'], True)
        resp = self.client.patch(BASE + 'data_leak/slack/', {'notify_if_ticket': False}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class _CaseGateMixin:
    """TheHive mocked: configured, and a case exists for the ticket unless a test says otherwise."""

    def _mock_thehive(self):
        self.enterContext(patch('common.utils.update_thehive.get_thehive_config', return_value=THEHIVE_CFG))
        self.search = self.enterContext(
            patch('common.utils.update_thehive.search_thehive_for_ticket_id', side_effect=_case_search()))


class WebsiteMonitoringCaseGateTest(_CaseGateMixin, TestCase):
    """Slack/Citadel of a website change stay out of the room when the box is unticked and a TheHive case exists."""

    def setUp(self):
        from site_monitoring.models import Site
        NotificationSetting.objects.all().delete()
        self.site = Site.objects.create(domain_name='bad.example', ticket_id='T-1')
        self.slack = self.enterContext(patch('common.core.send_slack_message'))
        self.citadel = self.enterContext(patch('common.core.send_citadel_message'))
        self.thehive = self.enterContext(patch('common.core.send_thehive_alert'))
        self.email = self.enterContext(patch('common.core.send_email_notifications'))
        self.enterContext(patch('common.core.get_site_monitoring_template', return_value='<p>body</p>'))
        self.enterContext(patch('common.core.get_slack_config', return_value={'channel': 'C1'}))
        self.enterContext(patch('common.core.get_citadel_config', return_value={'room_id': '!room'}))
        self.report = self.enterContext(patch('common.core.report_channel', wraps=common_core.report_channel))
        self._mock_thehive()
        for channel in ('slack', 'citadel'):
            save_setting('website_monitoring', channel, enabled=True)

    def _send(self, subscribers=None):
        from site_monitoring.models import Subscriber as SiteSubscriber
        send_app_specific_notifications(
            'website_monitoring',
            {'site': self.site, 'alert_data': {'id': 7, 'type': 'IP address change detected',
                                               'new_ip': '203.0.113.9', 'old_ip': '198.51.100.1'}},
            SiteSubscriber.objects.none() if subscribers is None else subscribers)

    def _untick(self, *channels):
        for channel in channels:
            save_setting('website_monitoring', channel, notify_if_ticket=False)

    def test_ticked_by_default_the_room_gets_it_and_thehive_is_not_asked(self):
        self._send()
        self.slack.assert_called_once()
        self.citadel.assert_called_once()
        self.search.assert_not_called()

    def test_unticked_with_a_case_the_room_is_skipped_and_reported(self):
        from common.utils.update_thehive import CASE_SKIPPED
        self._untick('slack', 'citadel')
        with patch('common.core._send_channel', wraps=common_core._send_channel) as send_channel:
            self._send()
        self.slack.assert_not_called()
        self.citadel.assert_not_called()
        # Asked once for the two channels, for a case
        self.search.assert_called_once()
        self.assertEqual(self.search.call_args.kwargs['item_type'], 'case')
        self.assertEqual(self.search.call_args.args[0], 'T-1')
        self.report.assert_any_call('slack', CASE_SKIPPED)
        self.report.assert_any_call('citadel', CASE_SKIPPED)
        # Never handed to the sender, so never kept for the digest
        self.assertNotIn('slack', [c.args[1] for c in send_channel.call_args_list])
        self.assertNotIn('citadel', [c.args[1] for c in send_channel.call_args_list])

    def test_a_skipped_message_does_not_enter_the_digest_of_a_job(self):
        from common.utils import job_log
        self._untick('slack')
        with patch.object(job_log, 'defer_digest', return_value=True) as defer:
            self._send()
        self.assertNotIn('slack', [c.args[0][1] for c in defer.call_args_list])

    def test_only_the_unticked_channel_is_skipped(self):
        self._untick('slack')
        self._send()
        self.slack.assert_not_called()
        self.citadel.assert_called_once()

    def test_unticked_without_a_case_the_room_gets_it(self):
        self._untick('slack', 'citadel')
        self.search.side_effect = _case_search(case=False, alert=True)
        self._send()
        self.slack.assert_called_once()
        self.citadel.assert_called_once()

    def test_a_failing_thehive_sends_to_the_room(self):
        self._untick('slack', 'citadel')
        self.search.side_effect = RuntimeError('TheHive is down')
        self._send()
        self.slack.assert_called_once()
        self.citadel.assert_called_once()

    def test_thehive_not_configured_sends_to_the_room(self):
        self._untick('slack')
        with patch('common.utils.update_thehive.get_thehive_config', return_value={**THEHIVE_CFG, 'url': ''}):
            self._send()
        self.slack.assert_called_once()
        self.search.assert_not_called()

    def test_a_site_without_ticket_sends_to_the_room(self):
        self.site.ticket_id = None
        self.site.save()
        self._untick('slack')
        self._send()
        self.slack.assert_called_once()
        self.search.assert_not_called()

    def test_a_channel_that_is_off_does_not_ask_thehive(self):
        self._untick('slack', 'citadel')
        save_setting('website_monitoring', 'slack', enabled=False)
        save_setting('website_monitoring', 'citadel', enabled=False)
        self._send()
        self.search.assert_not_called()
        self.slack.assert_not_called()

    def test_thehive_and_email_are_unchanged(self):
        from site_monitoring.models import Subscriber as SiteSubscriber
        user = User.objects.create_user('site_recipient', 'site@test.com', 'pass')
        SiteSubscriber.objects.create(user_rec=user, email=True)
        save_setting('website_monitoring', 'thehive', enabled=True)
        save_setting('website_monitoring', 'email', enabled=True)
        self._untick('slack', 'citadel')
        self._send(SiteSubscriber.objects.all())
        self.slack.assert_not_called()
        self.thehive.assert_called_once()
        self.email.assert_called_once()


class DnsFinderCaseGateTest(_CaseGateMixin, TestCase):
    """DNS Finder looks for the case of the parent domain's monitored website, as its TheHive alert does."""

    def setUp(self):
        from site_monitoring.models import Site
        NotificationSetting.objects.all().delete()
        monitored = DnsMonitored.objects.create(domain_name='example.com')
        twisted = DnsTwisted.objects.create(domain_name='login.example.com', dns_monitored=monitored)
        self.alert = DnsAlert.objects.create(dns_twisted=twisted, source=DnsAlert.SOURCE_DNSTWIST, trigger='dnstwist')
        self.parent = Site.objects.create(domain_name='example.com', ticket_id='T-2')
        self.slack = self.enterContext(patch('common.core.send_slack_message'))
        self.citadel = self.enterContext(patch('common.core.send_citadel_message'))
        self.enterContext(patch('common.core.send_email_notifications'))
        self.enterContext(patch('common.core.get_slack_config', return_value={'channel': 'C1'}))
        self.enterContext(patch('common.core.get_citadel_config', return_value={'room_id': '!room'}))
        self._mock_thehive()
        for channel in ('slack', 'citadel'):
            save_setting('dns_finder', channel, enabled=True)

    def _send(self, source=DnsAlert.SOURCE_DNSTWIST):
        send_app_specific_notifications('dns_finder', {'alert': self.alert, 'source': source}, Subscriber.objects.none())

    def test_unticked_with_a_case_of_the_parent_site_the_room_is_skipped(self):
        save_setting('dns_finder', 'slack', notify_if_ticket=False)
        save_setting('dns_finder', 'citadel', notify_if_ticket=False)
        self._send()
        self.slack.assert_not_called()
        self.citadel.assert_not_called()
        self.assertEqual(self.search.call_args.args[0], 'T-2')

    def test_a_certificate_transparency_alert_follows_the_same_setting(self):
        save_setting('dns_finder', 'slack', notify_if_ticket=False)
        self._send(source='certstream_keyword')
        self.slack.assert_not_called()
        self.citadel.assert_called_once()

    def test_without_a_monitored_parent_site_the_room_gets_it(self):
        self.parent.delete()
        save_setting('dns_finder', 'slack', notify_if_ticket=False)
        self._send()
        self.slack.assert_called_once()
        self.search.assert_not_called()

    def test_ticked_the_room_gets_it(self):
        self._send()
        self.slack.assert_called_once()
        self.search.assert_not_called()


class UdrpCaseGateTest(_CaseGateMixin, TestCase):
    """UDRP decision: Slack/Citadel skipped for a case, the email and the TheHive comment unchanged."""

    def setUp(self):
        from types import SimpleNamespace
        from site_monitoring.models import Subscriber as SiteSubscriber
        NotificationSetting.objects.all().delete()
        self.site = SimpleNamespace(domain_name='bad.example', ticket_id='T-3')
        self.thehive = self.enterContext(patch('site_monitoring.udrp._notify_thehive'))
        self.slack = self.enterContext(patch('common.utils.send_slack_messages.send_slack_message'))
        self.citadel = self.enterContext(patch('common.utils.send_citadel_messages.send_citadel_message'))
        self.email = self.enterContext(patch('common.utils.send_email_notifications.send_email_notifications'))
        self.enterContext(patch('connectors.core.get_slack_config', return_value={'token': 't', 'channel': 'C1'}))
        self.enterContext(patch(
            'connectors.core.get_citadel_config', return_value={'url': 'https://c', 'token': 't', 'room_id': '!room'}))
        self._mock_thehive()
        user = User.objects.create_user('udrp_case', 'udrp-case@test.com', 'pass')
        SiteSubscriber.objects.create(user_rec=user, email=True)
        for channel in ('slack', 'citadel', 'email'):
            save_setting('udrp_decision', channel, enabled=True)

    def _notify(self):
        from site_monitoring.udrp import notify_udrp_decision
        notify_udrp_decision(self.site, 'won')

    def test_unticked_with_a_case_only_the_room_is_skipped(self):
        save_setting('udrp_decision', 'slack', notify_if_ticket=False)
        save_setting('udrp_decision', 'citadel', notify_if_ticket=False)
        self._notify()
        self.slack.assert_not_called()
        self.citadel.assert_not_called()
        self.email.assert_called_once()
        self.thehive.assert_called_once()
        self.search.assert_called_once()

    def test_unticked_without_a_case_the_room_gets_it(self):
        save_setting('udrp_decision', 'slack', notify_if_ticket=False)
        self.search.side_effect = _case_search(case=False)
        self._notify()
        self.slack.assert_called_once()

    def test_a_failing_thehive_sends_to_the_room(self):
        save_setting('udrp_decision', 'slack', notify_if_ticket=False)
        self.search.side_effect = RuntimeError('TheHive is down')
        self._notify()
        self.slack.assert_called_once()

    def test_ticked_the_room_gets_it(self):
        self._notify()
        self.slack.assert_called_once()
        self.citadel.assert_called_once()
        self.search.assert_not_called()


class HasTheHiveCaseTest(TestCase):
    def test_false_without_ticket_configuration_or_answer(self):
        from common.utils.update_thehive import has_thehive_case
        with patch('common.utils.update_thehive.search_thehive_for_ticket_id', side_effect=_case_search()) as search:
            self.assertFalse(has_thehive_case(None))
            self.assertFalse(has_thehive_case(''))
            with patch('common.utils.update_thehive.get_thehive_config', return_value={**THEHIVE_CFG, 'key': ''}):
                self.assertFalse(has_thehive_case('T-1'))
            search.assert_not_called()
            with patch('common.utils.update_thehive.get_thehive_config', return_value=THEHIVE_CFG):
                self.assertTrue(has_thehive_case('T-1'))
                search.side_effect = RuntimeError('boom')
                self.assertFalse(has_thehive_case('T-1'))
                search.side_effect = _case_search(case=False, alert=True)
                self.assertFalse(has_thehive_case('T-1'))

    def test_false_while_thehive_is_paused(self):
        from common.utils.update_thehive import has_thehive_case
        ConnectorOverride.objects.update_or_create(connector_id='thehive', defaults={'paused': True})
        with patch('common.utils.update_thehive.get_thehive_config', return_value=THEHIVE_CFG), \
                patch('common.utils.update_thehive.search_thehive_for_ticket_id', side_effect=_case_search()) as search:
            self.assertFalse(has_thehive_case('T-1'))
        search.assert_not_called()

    def test_add_comment_to_item_tells_whether_it_worked(self):
        import requests
        from common.utils.update_thehive import add_comment_to_item
        with patch('common.utils.update_thehive.get_thehive_config', return_value=THEHIVE_CFG), \
                patch('common.utils.update_thehive.requests.post') as post:
            post.return_value.raise_for_status.return_value = None
            self.assertTrue(add_comment_to_item('case', 'c1', 'hello', 'https://thehive.example', 'k'))
            post.return_value.raise_for_status.side_effect = requests.exceptions.HTTPError('500')
            self.assertFalse(add_comment_to_item('case', 'c1', 'hello', 'https://thehive.example', 'k'))


migration = importlib.import_module('connectors.migrations.0007_notification_settings_and_events')

# The last 3.8.0 migration of each app (before it dropped the subscribers' chat boxes) and the 4.0.0 Connectors seed that reads them:
# tested on the schema it was written for, not on the current models.
BEFORE_THE_DROP = [
    ('threats_watcher', '0022_watcherconfiguration'),
    ('cyber_watch', '0001_initial'),
    ('data_leak', '0013_alter_keyword_options'),
    ('dns_finder', '0015_remove_dnstwisted_detection_status_alert_comments_and_more'),
    ('site_monitoring', '0035_site_network_history'),
    ('connectors', '0007_notification_settings_and_events'),
]


def _enabled(type_id, channel):
    # Only the column the seed writes: the schema is the one of 0007, without the columns added since.
    return NotificationSetting.objects.values_list('enabled', flat=True).get(notification_type=type_id, channel=channel)


class SeedTest(TransactionTestCase):
    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(BEFORE_THE_DROP)
        self.apps = MigrationExecutor(connection).loader.project_state(BEFORE_THE_DROP).apps
        NotificationSetting.objects.all().delete()
        self.user = self.apps.get_model('auth', 'User').objects.create(username='seed_user', email='seed@test.com')

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def subscriber(self, app_label, **flags):
        return self.apps.get_model(app_label, 'Subscriber').objects.create(user_rec=self.user, **flags)

    def seed(self):
        migration.seed(self.apps, None)

    def test_one_row_per_supported_pair_all_off_without_subscribers(self):
        self.seed()
        self.assertEqual(NotificationSetting.objects.count(), 52)
        self.assertFalse(NotificationSetting.objects.filter(enabled=True).exists())
        self.assertFalse(NotificationSetting.objects.exclude(selected_fields=None).exists())

    def test_a_channel_is_on_when_a_subscriber_of_the_module_ticked_it(self):
        self.subscriber('data_leak', slack=True, email=True)
        self.seed()
        self.assertTrue(_enabled('data_leak', 'slack'))
        self.assertTrue(_enabled('data_leak_group', 'slack'))
        self.assertTrue(_enabled('data_leak', 'email'))
        self.assertFalse(_enabled('data_leak', 'citadel'))
        self.assertFalse(_enabled('data_leak', 'thehive'))
        self.assertFalse(_enabled('dns_finder', 'slack'))

    def test_threats_watcher_opt_in_flags_are_respected(self):
        self.subscriber(
            'threats_watcher', slack=True, notify_weekly_summary=False, notify_breaking_news=True,
            notify_trendy_words=False, notify_monitored_keywords=True)
        self.seed()
        self.assertFalse(_enabled('threats_watcher_weeklysummary', 'slack'))
        self.assertTrue(_enabled('threats_watcher_breakingnews', 'slack'))
        self.assertTrue(_enabled('threats_watcher', 'slack'))

    def test_cyber_watch_opt_in_flags_are_respected(self):
        self.subscriber('cyber_watch', thehive=True, notify_cve_hits=False)
        self.seed()
        self.assertFalse(_enabled('cyber_watch_cve_hit', 'thehive'))
        self.assertTrue(_enabled('cyber_watch_new_cve', 'thehive'))
        self.assertFalse(_enabled('cyber_watch_new_cve', 'slack'))

    def test_site_monitoring_subscribers_also_seed_udrp(self):
        self.subscriber('site_monitoring', citadel=True)
        self.seed()
        self.assertTrue(_enabled('website_monitoring', 'citadel'))
        self.assertTrue(_enabled('udrp_decision', 'citadel'))

    def test_running_it_twice_changes_nothing(self):
        self.subscriber('data_leak', slack=True)
        self.seed()
        self.seed()
        self.assertEqual(NotificationSetting.objects.count(), 52)

    def test_the_frozen_channel_map_matches_the_catalogue(self):
        frozen = {type_id: set(channels) for type_id, (_, _, channels) in migration.SEEDS.items()}
        # Types added after the seed have no row: they are off until a superuser switches them on
        added_since_seed = {'cyber_watch_cve_exploited', 'page_change', 'article_rule_hit', 'legitimate_domain_expiring', 'legitimate_domain_expiring_group', 'legitimate_domain_expiry_regression', 'legitimate_domain_expired', 'site_domain_expiring', 'site_domain_available', 'watcher_health'}
        live = {t.id: set(t.channels) for t in all_types() if t.id not in added_since_seed}
        self.assertEqual(frozen, live)

class TemplateEngineTest(SimpleTestCase):
    def test_variables_and_dotted_names(self):
        ctx = {'a': 'x', 'obj': type('O', (), {'pk': 7})()}
        self.assertEqual(template.render('{a}-{obj.pk}-{missing}', ctx), 'x-7-')

    def test_block_shows_only_when_the_variable_has_a_value(self):
        text = 'A{{#if mx}} MX: {mx}{{/if}}.'
        self.assertEqual(template.render(text, {'mx': 'mx1'}), 'A MX: mx1.')
        for empty in (None, '', '  ', []):
            self.assertEqual(template.render(text, {'mx': empty}), 'A.')
        self.assertEqual(template.render(text, {'mx': 0}), 'A MX: 0.')

    def test_else_and_nesting(self):
        text = '{{#if a}}{{#if b}}ab{{else}}a{{/if}}{{else}}none{{/if}}'
        self.assertEqual(template.render(text, {'a': 1, 'b': 1}), 'ab')
        self.assertEqual(template.render(text, {'a': 1}), 'a')
        self.assertEqual(template.render(text, {}), 'none')

    def test_braces_inside_a_value_are_not_read_again(self):
        self.assertEqual(template.render('{a}', {'a': '{b} {{#if c}}'}), '{b} {{#if c}}')

    def test_validation(self):
        template.validate('{a} {{#if b}}x{{/if}}', {'a', 'b'})
        for bad in ('', '   ', '{{#if a}}', '{{/if}}', '{{else}}', '{nope}', '{{#if nope}}x{{/if}}'):
            with self.assertRaises(ValueError, msg=bad):
                template.validate(bad, {'a', 'b'})
        with self.assertRaises(ValueError):
            template.validate('x' * (template.MAX_LENGTH + 1), set())


class CustomMessageAPITest(APITestCase):
    def setUp(self):
        NotificationSetting.objects.all().delete()
        admin = User.objects.create_superuser('tpl_admin', 'a@test.com', 'password')
        _, token = AuthToken.objects.create(admin)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def _patch(self, type_id, channel, body):
        return self.client.patch(f'{BASE}{type_id}/{channel}/', body, format='json')

    def test_describe_offers_the_default_message_and_the_variables(self):
        channel = self.client.get(BASE).data[0]['channels']['slack']
        self.assertIsNone(channel['template'])
        self.assertTrue(channel['default_template'].startswith('*'))
        self.assertIn('details_url', [v['name'] for v in channel['variables']])

    def test_saving_and_resetting_a_message(self):
        resp = self._patch('cyber_watch_cve_hit', 'slack', {'template': 'Hit {cve_id}{{#if keyword}} on {keyword}{{/if}}'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['channels']['slack']['template'], 'Hit {cve_id}{{#if keyword}} on {keyword}{{/if}}')
        ctx = {'cve_id': 'CVE-1', 'keyword': ''}
        self.assertEqual(render_message('cyber_watch_cve_hit', 'slack', ctx), 'Hit CVE-1')
        self.assertEqual(self._patch('cyber_watch_cve_hit', 'slack', {'template': None}).status_code, 200)
        self.assertIsNone(NotificationSetting.objects.get(notification_type='cyber_watch_cve_hit', channel='slack').custom_template)

    def test_website_monitoring_shows_the_mx_line_only_when_it_changed(self):
        text = 'Site {domain_name_sanitized}{{#if new_mx_records}}\nMX: {old_mx_records} -> {new_mx_records}{{/if}}'
        self.assertEqual(self._patch('website_monitoring', 'slack', {'template': text}).status_code, 200)
        base = {'domain_name_sanitized': 'example[.]com', 'old_mx_records': 'a', 'new_mx_records': None}
        self.assertEqual(render_message('website_monitoring', 'slack', base), 'Site example[.]com')
        base['new_mx_records'] = 'b'
        self.assertEqual(render_message('website_monitoring', 'slack', base), 'Site example[.]com\nMX: a -> b')

    def test_title_and_subject(self):
        self.assertEqual(self._patch('data_leak', 'thehive', {'title': 'Leak {keyword_name}'}).status_code, 200)
        self.assertEqual(render_thehive_title('data_leak', {'keyword_name': 'k', 'alert_pk': 1}), 'Leak k')
        self.assertEqual(self._patch('data_leak', 'email', {'title': 'Subject {alert_pk}'}).status_code, 200)
        self.assertEqual(email_subject('data_leak', {'alert_pk': 9}), 'Subject 9')

    def test_what_cannot_be_saved(self):
        for type_id, channel, body in (
            ('data_leak', 'slack', {'template': '{nope}'}),
            ('data_leak', 'slack', {'template': '{{#if url}}'}),
            ('data_leak', 'slack', {'template': ''}),
            ('data_leak', 'email', {'template': 'body'}),
            ('data_leak', 'slack', {'title': 'x'}),
            ('data_leak', 'thehive', {'title': 'two\nlines'}),
        ):
            resp = self._patch(type_id, channel, body)
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, msg=str(body))
        self.assertFalse(NotificationSetting.objects.exclude(selected_fields=None).exists())
        self.assertFalse(NotificationSetting.objects.filter(custom_template__isnull=False).exists())

    def test_preview_of_an_unsaved_message(self):
        url = f'{BASE}data_leak/thehive/preview/'
        resp = self.client.post(url, {'template': '# {keyword_name}', 'title': 'T {alert_pk}'}, format='json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['format'], 'markdown')
        self.assertTrue(resp.data['content'].startswith('# '))
        self.assertTrue(resp.data['title'].startswith('T '))
        self.assertEqual(self.client.post(url, {'template': '{nope}'}, format='json').status_code, 400)
        self.assertFalse(NotificationSetting.objects.filter(custom_template__isnull=False).exists())


# TheHive tags
class TagSettingsTest(TestCase):
    """Tags are typed as `a,b,c` but were also saved as the text of a Python list."""

    def _thehive_tags(self, value):
        ConnectorOverride.objects.update_or_create(connector_id='thehive', defaults={'overrides': {'THE_HIVE_TAGS': value}})
        return get_thehive_config()['tags']

    def _misp_tags(self, value):
        ConnectorOverride.objects.update_or_create(connector_id='misp', defaults={'overrides': {'MISP_TAGS': value}})
        return get_misp_config()['tags']

    def test_comma_separated_tags(self):
        self.assertEqual(self._thehive_tags('Watcher,Impersonation,Malicious Domain'),
                         ['Watcher', 'Impersonation', 'Malicious Domain'])

    def test_tags_saved_as_the_text_of_a_list_lose_their_brackets_and_quotes(self):
        self.assertEqual(self._thehive_tags("['Watcher', 'Impersonation', 'Typosquatting']"),
                         ['Watcher', 'Impersonation', 'Typosquatting'])

    def test_no_tags(self):
        self.assertEqual(self._thehive_tags(''), [])
        self.assertEqual(self._thehive_tags('[]'), [])

    def test_misp_reads_tags_the_same_way(self):
        self.assertEqual(self._misp_tags("['Watcher', 'tlp:amber']"), ['Watcher', 'tlp:amber'])


class EnvironmentIgnoredWarningTest(TestCase):
    """The environment seeds a connector once, then the value saved in Connectors wins: when they differ, say it once."""

    FIELD = 'DATA_LEAK_SEARX_URL'

    def setUp(self):
        from connectors import core as connectors_core
        self.core = connectors_core
        self.core._environment_warned.clear()
        self.addCleanup(self.core._environment_warned.clear)

    def _saved(self, value):
        ConnectorOverride.objects.update_or_create(connector_id='searxng', defaults={'overrides': {self.FIELD: value}})

    def _read(self):
        return self.core.get_config_value('searxng', self.FIELD)

    def test_a_different_environment_value_is_reported_once_without_the_values(self):
        self._saved('http://saved.example/')
        with patch.dict('os.environ', {self.FIELD: 'http://secret-user:secret-pw@env.example/'}):
            with self.assertLogs('watcher.connectors', level='WARNING') as logs:
                self.assertEqual(self._read(), 'http://saved.example/')  # the saved value is the one used
                self._read()
                self._read()
        self.assertEqual(len(logs.output), 1, logs.output)
        self.assertIn(self.FIELD, logs.output[0])
        self.assertIn('Connectors > searxng', logs.output[0])
        self.assertNotIn('secret-pw', logs.output[0])
        self.assertNotIn('env.example', logs.output[0])
        self.assertNotIn('saved.example', logs.output[0])

    def test_nothing_is_said_when_both_agree(self):
        self._saved('http://same.example/')
        with patch.dict('os.environ', {self.FIELD: 'http://same.example/'}):
            with self.assertNoLogs('watcher.connectors', level='WARNING'):
                self._read()

    def test_nothing_is_said_when_the_environment_does_not_set_it(self):
        self._saved('http://saved.example/')
        with patch.dict('os.environ', {}, clear=False) as env:
            env.pop(self.FIELD, None)
            with self.assertNoLogs('watcher.connectors', level='WARNING'):
                self._read()

    def test_the_fields_that_hold_a_secret_are_not_compared(self):
        field = {'name': 'SOME_API_KEY', 'settings_key': 'SOME_API_KEY'}
        with patch.dict('os.environ', {'SOME_API_KEY': 'from-env'}):
            with self.assertNoLogs('watcher.connectors', level='WARNING'):
                self.core._warn_if_environment_ignored('x', field, 'something-else')


class ConnectorLogoTest(TestCase):
    """Every connector has its brand image, in the size of the others (the page falls back on an emoji without one)."""

    def folder(self):
        from pathlib import Path
        from django.conf import settings
        return Path(settings.BASE_DIR) / 'frontend' / 'static' / 'frontend' / 'images' / 'connectors'

    def test_every_connector_has_a_png_logo(self):
        from connectors.core import get_all_connectors
        missing = [c['id'] for c in get_all_connectors() if not (self.folder() / f"{c['id']}.png").is_file()]
        self.assertEqual(missing, [], 'drop <id>.png in frontend/static/frontend/images/connectors/')

    def test_the_logos_are_real_pngs_no_bigger_than_the_others(self):
        import struct
        for path in sorted(self.folder().glob('*.png')):
            with self.subTest(logo=path.name):
                data = path.read_bytes()
                self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
                width, height = struct.unpack('>II', data[16:24])
                # 420 pixels at most, 150 kB at most: the page shows them at 72 pixels
                self.assertLessEqual(max(width, height), 420)
                self.assertLessEqual(len(data), 150_000)

    def test_no_logo_is_left_behind_for_a_connector_that_no_longer_exists(self):
        from connectors.core import get_all_connectors
        ids = {c['id'] for c in get_all_connectors()}
        self.assertEqual(sorted(p.stem for p in self.folder().glob('*.png') if p.stem not in ids), [])


class DefaultLLMConfigurationTest(TestCase):
    """Tests for default AI selection exclusivity and API endpoint."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_default_llm_exclusivity(self):
        """Setting a connector as default AI must automatically unset others."""
        c1 = ConnectorOverride.objects.create(connector_id='openai', is_default_llm=True)
        c2 = ConnectorOverride.objects.create(connector_id='anthropic', is_default_llm=False)
        
        c2.is_default_llm = True
        c2.save()
        
        c1.refresh_from_db()
        self.assertFalse(c1.is_default_llm)
        self.assertTrue(c2.is_default_llm)


class DefaultLLMAPITest(APITestCase):
    """Tests for the set-default-llm REST API endpoint."""

    def setUp(self):
        import connectors.core as core_mod
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

        self.superuser = User.objects.create_superuser('admin_llm', 'admin_llm@test.com', 'password')
        self.regular_user = User.objects.create_user('user_llm', 'user_llm@test.com', 'password')
        _, self.super_token = AuthToken.objects.create(self.superuser)
        _, self.user_token = AuthToken.objects.create(self.regular_user)

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_set_default_llm_requires_superuser(self):
        """Regular users cannot change the default AI."""
        self._auth(self.user_token)
        resp = self.client.post('/api/connectors/openai/set-default-llm/', {'is_default_llm': True}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_set_default_llm_works_for_superuser(self):
        """Superusers can set a connector as the default AI successfully."""
        self._auth(self.super_token)
        resp = self.client.post('/api/connectors/openai/set-default-llm/', {'is_default_llm': True}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        
        obj = ConnectorOverride.objects.get(connector_id='openai')
        self.assertTrue(obj.is_default_llm)


class LLMFallbackOrderTest(TestCase):
    """set_llm_fallback_order rewrites the whole chain; is_connector_configured decides who can take part."""

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def _ranks(self):
        return dict(ConnectorOverride.objects.filter(llm_fallback_order__isnull=False)
                    .values_list('connector_id', 'llm_fallback_order'))

    def test_order_is_saved_as_ranks_starting_at_one(self):
        from connectors.core import set_llm_fallback_order, get_llm_fallback_order
        set_llm_fallback_order(['anthropic', 'gemini'])
        self.assertEqual(self._ranks(), {'anthropic': 1, 'gemini': 2})
        self.assertEqual(get_llm_fallback_order(), ['anthropic', 'gemini'])

    def test_connectors_left_out_lose_their_rank(self):
        from connectors.core import set_llm_fallback_order
        set_llm_fallback_order(['anthropic', 'gemini', 'ollama'])
        set_llm_fallback_order(['ollama'])
        self.assertEqual(self._ranks(), {'ollama': 1})

    def test_empty_list_clears_the_chain(self):
        from connectors.core import set_llm_fallback_order
        set_llm_fallback_order(['anthropic'])
        set_llm_fallback_order([])
        self.assertEqual(self._ranks(), {})

    def test_keeps_the_default_ai_and_the_pause(self):
        from connectors.core import set_llm_fallback_order
        ConnectorOverride.objects.create(connector_id='openai', is_default_llm=True)
        ConnectorOverride.objects.create(connector_id='anthropic', paused=True)
        set_llm_fallback_order(['anthropic'])
        self.assertTrue(ConnectorOverride.objects.get(connector_id='openai').is_default_llm)
        self.assertTrue(ConnectorOverride.objects.get(connector_id='anthropic').paused)

    def test_rejects_bad_lists(self):
        from connectors.core import set_llm_fallback_order
        for bad in ('anthropic', None, ['anthropic', 'anthropic'], [1]):
            with self.assertRaises(ValueError, msg=bad):
                set_llm_fallback_order(bad)

    def test_rejects_the_local_ai_and_non_ai_connectors(self):
        from connectors.core import set_llm_fallback_order
        for bad in (['local_llm'], ['anthropic', 'slack']):
            with self.assertRaises(KeyError, msg=bad):
                set_llm_fallback_order(bad)
        self.assertEqual(self._ranks(), {})

    def test_rank_is_in_the_connector_dict(self):
        from connectors.core import set_llm_fallback_order
        set_llm_fallback_order(['gemini'])
        self.assertEqual(get_connector_by_id('gemini')['llm_fallback_order'], 1)
        self.assertIsNone(get_connector_by_id('anthropic')['llm_fallback_order'])

    @override_settings(OPENAI_API_KEY='', OPENAI_MODEL='')
    def test_is_connector_configured(self):
        from connectors.core import is_connector_configured
        self.assertFalse(is_connector_configured('openai'))
        save_connector_overrides('openai', {'OPENAI_API_KEY': 'sk-test', 'OPENAI_MODEL': 'openai/gpt-4o-mini'})
        self.assertTrue(is_connector_configured('openai'))
        self.assertFalse(is_connector_configured('does_not_exist'))


class LLMFallbackOrderAPITest(APITestCase):
    """POST /api/connectors/llm-fallback-order/"""

    URL = '/api/connectors/llm-fallback-order/'

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_only_an_administrator_sets_it(self):
        self.client.force_authenticate(User.objects.create_user('fb_user', 'u@test.com', 'pass'))
        self.assertEqual(self.client.post(self.URL, {'order': ['anthropic']}, format='json').status_code, 403)

    def test_reorders_the_ranked_ais_and_returns_every_connector(self):
        from connectors.core import set_llm_fallback_order
        set_llm_fallback_order(['openai', 'anthropic'])
        self.client.force_authenticate(User.objects.create_superuser('fb_admin', 'a@test.com', 'pass'))
        resp = self.client.post(self.URL, {'order': ['anthropic', 'openai']}, format='json')
        self.assertEqual(resp.status_code, 200)
        ranks = {c['id']: c['llm_fallback_order'] for c in resp.json()}
        self.assertEqual((ranks['anthropic'], ranks['openai'], ranks['gemini']), (1, 2, None))

    def test_an_ai_is_neither_added_nor_removed_by_hand(self):
        from connectors.core import get_llm_fallback_order, set_llm_fallback_order
        set_llm_fallback_order(['openai', 'anthropic'])
        self.client.force_authenticate(User.objects.create_superuser('fb_admin3', 'c@test.com', 'pass'))
        for order in (['openai'], ['openai', 'anthropic', 'gemini'], ['openai', 'gemini']):
            self.assertEqual(self.client.post(self.URL, {'order': order}, format='json').status_code, 400, order)
        self.assertEqual(get_llm_fallback_order(), ['openai', 'anthropic'])

    def test_bad_payload_returns_400(self):
        self.client.force_authenticate(User.objects.create_superuser('fb_admin2', 'b@test.com', 'pass'))
        for payload in ({}, {'order': 'anthropic'}, {'order': ['slack']}, {'order': ['local_llm']}, {'order': ['openai', 'openai']}):
            self.assertEqual(self.client.post(self.URL, payload, format='json').status_code, 400, payload)



class AutomaticFallbackOrderTest(TestCase):
    """An AI joins the fallback order once its test succeeds, and leaves it when it is paused, changed or fails."""

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    @staticmethod
    def _configure(connector_id, model=None):
        from connectors.contrib.common_llm import LLM_FIELDS
        fields = LLM_FIELDS[connector_id]
        save_connector_overrides(connector_id, {fields['api_key']: 'key', fields['model']: model or f'{connector_id}/model',
                                                fields['base_url']: f'http://{connector_id}.test'})

    @staticmethod
    def _test(connector_id, works=True, kind='test'):
        mock = {'return_value': MagicMock()} if works else {'side_effect': Exception('unreachable')}
        with patch('connectors.contrib.common_llm.litellm.completion', **mock):
            return test_connector(connector_id, kind=kind)

    def _works(self, *connector_ids):
        for connector_id in connector_ids:
            self._configure(connector_id)
            self.assertTrue(self._test(connector_id)['success'], connector_id)

    @staticmethod
    def _order():
        from connectors.core import get_llm_fallback_order
        return get_llm_fallback_order()

    @staticmethod
    def _default():
        return ConnectorOverride.objects.filter(is_default_llm=True).values_list('connector_id', flat=True).first()

    def test_a_working_ai_joins_at_the_end(self):
        self._works('anthropic', 'gemini')
        self.assertEqual(self._order(), ['anthropic', 'gemini'])

    def test_a_configured_ai_never_tested_stays_out(self):
        self._configure('anthropic')
        self.assertEqual(self._order(), [])

    def test_a_failed_test_takes_it_out_and_the_next_ones_move_up(self):
        self._works('anthropic', 'gemini', 'ollama')
        self._test('anthropic', works=False)
        self.assertEqual(self._order(), ['gemini', 'ollama'])
        self.assertEqual(ConnectorOverride.objects.get(connector_id='gemini').llm_fallback_order, 1)

    def test_a_change_takes_it_out_until_a_new_test_succeeds(self):
        self._works('anthropic', 'gemini')
        self._configure('anthropic', model='anthropic/other-model')
        self.assertEqual(self._order(), ['gemini'])
        self.assertTrue(self._test('anthropic')['success'])
        self.assertEqual(self._order(), ['gemini', 'anthropic'])

    def test_saving_the_same_values_changes_nothing(self):
        self._works('anthropic')
        self._configure('anthropic')
        self.assertEqual(self._order(), ['anthropic'])

    def test_a_reset_field_takes_it_out(self):
        self._works('anthropic')
        reset_connector_field('anthropic', 'ANTHROPIC_MODEL')
        self.assertEqual(self._order(), [])

    def test_paused_it_leaves_resumed_it_comes_back_last(self):
        from connectors.core import set_paused
        self._works('anthropic', 'gemini')
        set_paused('anthropic', True)
        self.assertEqual(self._order(), ['gemini'])
        set_paused('anthropic', False)
        self.assertEqual(self._order(), ['gemini', 'anthropic'])

    def test_resumed_after_a_change_it_waits_for_a_test(self):
        from connectors.core import set_paused
        self._works('anthropic')
        set_paused('anthropic', True)
        self._configure('anthropic', model='anthropic/other-model')
        set_paused('anthropic', False)
        self.assertEqual(self._order(), [])

    def test_the_weekly_check_changes_nothing(self):
        self._works('anthropic', 'gemini')
        self._test('anthropic', works=False, kind='health')
        self.assertEqual(self._order(), ['anthropic', 'gemini'])

    def test_the_local_ai_is_never_ranked(self):
        self._configure('local_llm')
        with patch('connectors.contrib.local_llm.connector.probe', return_value=(True, 'The local AI is ready.')):
            self.assertTrue(test_connector('local_llm')['success'])
        self.assertEqual(self._order(), [])

    def test_the_default_ai_is_not_ranked_when_tested(self):
        from connectors.core import set_default_llm
        self._configure('openai')
        set_default_llm('openai', True)
        self._test('openai')
        self.assertEqual(self._order(), [])

    def test_a_new_default_ai_swaps_with_the_former_one(self):
        from connectors.core import set_default_llm
        self._works('openai', 'anthropic', 'gemini', 'ollama')
        set_default_llm('openai', True)
        self.assertEqual((self._default(), self._order()), ('openai', ['anthropic', 'gemini', 'ollama']))
        set_default_llm('anthropic', True)  # rank 1 moved up: the former default AI takes its place
        self.assertEqual((self._default(), self._order()), ('anthropic', ['openai', 'gemini', 'ollama']))
        set_default_llm('ollama', True)  # from rank 3: the former default AI takes rank 1, the others move down
        self.assertEqual((self._default(), self._order()), ('ollama', ['anthropic', 'openai', 'gemini']))

    def test_a_former_default_ai_that_does_not_work_leaves_the_order(self):
        from connectors.core import set_default_llm
        self._works('openai', 'anthropic')
        set_default_llm('openai', True)
        self._configure('openai', model='openai/other-model')
        set_default_llm('anthropic', True)
        self.assertEqual((self._default(), self._order()), ('anthropic', []))

    def test_no_default_ai_any_more_takes_rank_one(self):
        from connectors.core import set_default_llm
        self._works('openai', 'anthropic')
        set_default_llm('openai', True)
        set_default_llm('openai', False)
        self.assertEqual((self._default(), self._order()), (None, ['openai', 'anthropic']))

    def test_the_default_ai_is_an_ai_connector(self):
        from connectors.core import set_default_llm
        with self.assertRaises(KeyError):
            set_default_llm('slack', True)

class CommonLLMHealthCheckTest(TestCase):
    """common_health_check is shared by every LiteLLM connector (openai, anthropic, gemini, ollama, generic)."""

    DEFINITION = {
        'id': 'openai',
        'name': 'Test Provider',
        'fields': [
            {'name': 'OPENAI_API_KEY', 'label': 'API Key', 'required': True},
            {'name': 'OPENAI_MODEL', 'label': 'Model Name', 'required': True},
            {'name': 'OPENAI_BASE_URL', 'label': 'Base URL', 'required': False},
        ],
    }

    @staticmethod
    def _plain(values):
        return lambda name: values.get(name, '')

    def _run(self, values, **completion_kwargs):
        from connectors.contrib.common_llm import common_health_check
        with patch('connectors.contrib.common_llm.litellm.completion', **completion_kwargs) as mock_completion:
            return common_health_check(self._plain(values), self.DEFINITION), mock_completion

    def test_missing_required_field_does_not_call_the_api(self):
        result, mock_completion = self._run({'OPENAI_API_KEY': 'key'})
        self.assertFalse(result['success'])
        self.assertIn('Model Name', result['message'])
        mock_completion.assert_not_called()

    def test_success_with_valid_response(self):
        result, _ = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'gpt-test'}, return_value=MagicMock())
        self.assertTrue(result['success'])
        self.assertIn('Test Provider', result['message'])
        self.assertIn('gpt-test', result['message'])

    def test_base_url_is_passed_only_when_set(self):
        _, mock_completion = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm'}, return_value=MagicMock())
        self.assertNotIn('api_base', mock_completion.call_args.kwargs)
        _, mock_completion = self._run(
            {'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm', 'OPENAI_BASE_URL': 'http://llm.local'}, return_value=MagicMock()
        )
        self.assertEqual(mock_completion.call_args.kwargs['api_base'], 'http://llm.local')

    def test_empty_response_is_a_failure(self):
        result, _ = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm'}, return_value=None)
        self.assertFalse(result['success'])
        self.assertIn('Empty response', result['message'])

    def test_authentication_error_message(self):
        import litellm
        error = litellm.AuthenticationError(message="bad key", llm_provider="openai", model="m")
        result, _ = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm'}, side_effect=error)
        self.assertFalse(result['success'])
        self.assertIn('Invalid API Key', result['message'])

    def test_connection_error_message(self):
        import litellm
        error = litellm.APIConnectionError(message="unreachable", llm_provider="openai", model="m")
        result, _ = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm'}, side_effect=error)
        self.assertFalse(result['success'])
        self.assertIn('Connection error', result['message'])

    def test_unexpected_error_is_reported(self):
        result, _ = self._run({'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm'}, side_effect=Exception("boom"))
        self.assertFalse(result['success'])
        self.assertIn('boom', result['message'])

    def test_every_llm_connector_delegates_to_common_health_check(self):
        import importlib
        for connector in ('openai', 'anthropic', 'gemini', 'ollama', 'generic_llm_provider'):
            module = importlib.import_module(f'connectors.contrib.{connector}.connector')
            with patch(f'connectors.contrib.{connector}.connector.common_health_check',
                       return_value={'success': True, 'message': 'ok'}) as mock_common:
                result = module.health_check(self._plain({}))
            self.assertTrue(result['success'], connector)
            mock_common.assert_called_once()

    def test_litellm_default_url_is_not_sent(self):
        with patch('connectors.contrib.common_llm.litellm_default_api_base', return_value='https://api.openai.com/v1'):
            _, mock_completion = self._run(
                {'OPENAI_API_KEY': 'key', 'OPENAI_MODEL': 'm', 'OPENAI_BASE_URL': 'https://api.openai.com/v1'},
                return_value=MagicMock(),
            )
        self.assertNotIn('api_base', mock_completion.call_args.kwargs)


class CitadelHealthCheckTest(TestCase):
    """The Citadel health check validates the token with the Matrix whoami endpoint."""

    VALUES = {'CITADEL_URL': 'https://citadel.example/', 'CITADEL_API_TOKEN': 'tok'}

    @staticmethod
    def _plain(values):
        return lambda name: values.get(name, '')

    def _run(self, **get_kwargs):
        from connectors.contrib.citadel.connector import health_check
        with patch('connectors.contrib.citadel.connector.requests.get', **get_kwargs) as mock_get:
            return health_check(self._plain(self.VALUES)), mock_get

    def test_calls_matrix_whoami_with_bearer_token(self):
        _, mock_get = self._run(return_value=MagicMock(status_code=200))
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], 'https://citadel.example/_matrix/client/r0/account/whoami')
        self.assertEqual(kwargs['headers']['Authorization'], 'Bearer tok')

    def test_success_on_200(self):
        result, _ = self._run(return_value=MagicMock(status_code=200))
        self.assertTrue(result['success'])
        self.assertIn('https://citadel.example', result['message'])

    def test_invalid_token_gives_explicit_message(self):
        result, _ = self._run(return_value=MagicMock(status_code=401))
        self.assertFalse(result['success'])
        self.assertIn('token', result['message'].lower())

    def test_other_http_status_is_reported(self):
        result, _ = self._run(return_value=MagicMock(status_code=404))
        self.assertEqual(result, {'success': False, 'message': 'HTTP 404'})

    def test_network_error_is_reported(self):
        result, _ = self._run(side_effect=Exception('Read timed out'))
        self.assertFalse(result['success'])
        self.assertIn('timed out', result['message'])

    def test_missing_configuration_does_not_call_the_network(self):
        from connectors.contrib.citadel.connector import health_check
        with patch('connectors.contrib.citadel.connector.requests.get') as mock_get:
            result = health_check(self._plain({}))
        self.assertFalse(result['success'])
        mock_get.assert_not_called()


LITELLM_OPENAI_URL = 'https://api.openai.com/v1'


class LiteLLMDefaultBaseUrlTest(TestCase):
    """BASE_URL of an LLM connector falls back to the official API URL known by LiteLLM."""

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False
        ConnectorOverride.objects.filter(connector_id='openai').delete()
        patcher = patch.object(core_mod, 'litellm_default_api_base', return_value=LITELLM_OPENAI_URL)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _base_url(self):
        connector = core_mod.get_connector_by_id('openai')
        return next(f for f in connector['fields'] if f['name'] == 'OPENAI_BASE_URL')

    @override_settings(OPENAI_BASE_URL='')
    def test_shows_litellm_default_when_nothing_is_configured(self):
        field = self._base_url()
        self.assertEqual(field['value'], LITELLM_OPENAI_URL)
        self.assertTrue(field['from_default'])

    @override_settings(OPENAI_BASE_URL='https://env.example.com/v1')
    def test_env_value_takes_precedence(self):
        field = self._base_url()
        self.assertEqual(field['value'], 'https://env.example.com/v1')
        self.assertFalse(field['from_default'])

    @override_settings(OPENAI_BASE_URL='')
    def test_manual_value_takes_precedence(self):
        core_mod.save_connector_overrides('openai', {'OPENAI_BASE_URL': 'https://custom.example.com/v1'})
        field = self._base_url()
        self.assertEqual(field['value'], 'https://custom.example.com/v1')
        self.assertFalse(field['from_default'])

    @override_settings(OPENAI_BASE_URL='')
    def test_cleared_value_stays_empty(self):
        core_mod.save_connector_overrides('openai', {'OPENAI_BASE_URL': ''})
        field = self._base_url()
        self.assertEqual(field['value'], '')
        self.assertFalse(field['from_default'])

    @override_settings(OPENAI_BASE_URL='')
    def test_unchanged_default_is_not_stored(self):
        core_mod.save_connector_overrides('openai', {'OPENAI_BASE_URL': LITELLM_OPENAI_URL})
        overrides = ConnectorOverride.objects.get(connector_id='openai').overrides
        self.assertNotIn('OPENAI_BASE_URL', overrides)

    @override_settings(OPENAI_BASE_URL='')
    def test_reset_restores_litellm_default(self):
        core_mod.save_connector_overrides('openai', {'OPENAI_BASE_URL': 'https://custom.example.com/v1'})
        core_mod.reset_connector_field('openai', 'OPENAI_BASE_URL')
        field = self._base_url()
        self.assertEqual(field['value'], LITELLM_OPENAI_URL)
        self.assertTrue(field['from_default'])


class LiteLLMDefaultApiBaseFunctionTest(TestCase):
    """litellm_default_api_base itself, against the installed LiteLLM version."""

    def setUp(self):
        core_mod.litellm_default_api_base.cache_clear()
        self.addCleanup(core_mod.litellm_default_api_base.cache_clear)

    def test_returns_empty_string_when_litellm_lookup_fails(self):
        with patch('litellm.utils.ProviderConfigManager.get_provider_model_info', side_effect=RuntimeError):
            self.assertEqual(core_mod.litellm_default_api_base('openai'), '')


class LLMFieldsTableTest(TestCase):
    """LLM_FIELDS must match the field names declared by each LLM connector."""

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False

    def test_llm_fields_match_connector_definitions(self):
        from connectors.contrib.common_llm import LLM_FIELDS
        for connector_id, fields in LLM_FIELDS.items():
            names = {f['name'] for f in get_connector_by_id(connector_id)['fields']}
            for name in fields.values():
                self.assertIn(name, names, f"{connector_id}: field {name} not found")


class RenameLLMFieldsMigrationTest(TestCase):
    """Migration 0006 renames the LLM connector fields stored before 3.8.0."""

    def setUp(self):
        import importlib
        self.migration = importlib.import_module('connectors.migrations.0006_rename_llm_connector_fields')

        class _FakeApps:
            @staticmethod
            def get_model(app_label, model_name):
                return ConnectorOverride

        self.apps = _FakeApps()

    def test_old_names_are_renamed_and_values_kept(self):
        secret = connector_encrypt('sk-old')
        ConnectorOverride.objects.create(
            connector_id='openai',
            overrides={'API_KEY': secret, 'MODEL_NAME': 'openai/gpt-4o-mini', 'BASE_URL': 'https://custom.example.com/v1'},
            auto_seeded_fields=['MODEL_NAME'],
        )
        self.migration.rename_llm_fields(self.apps, None)

        obj = ConnectorOverride.objects.get(connector_id='openai')
        self.assertEqual(obj.overrides, {
            'OPENAI_API_KEY': secret,
            'OPENAI_MODEL': 'openai/gpt-4o-mini',
            'OPENAI_BASE_URL': 'https://custom.example.com/v1',
        })
        self.assertEqual(obj.auto_seeded_fields, ['OPENAI_MODEL'])

    def test_value_already_saved_under_new_name_is_kept(self):
        ConnectorOverride.objects.create(
            connector_id='ollama',
            overrides={'BASE_URL': 'http://old:11434', 'OLLAMA_API_URL': 'http://new:11434'},
        )
        self.migration.rename_llm_fields(self.apps, None)

        obj = ConnectorOverride.objects.get(connector_id='ollama')
        self.assertEqual(obj.overrides, {'OLLAMA_API_URL': 'http://new:11434'})

    def test_reverse_restores_old_names(self):
        ConnectorOverride.objects.create(connector_id='gemini', overrides={'GEMINI_MODEL': 'gemini/gemini-2.5-flash'})
        self.migration.restore_llm_fields(self.apps, None)

        obj = ConnectorOverride.objects.get(connector_id='gemini')
        self.assertEqual(obj.overrides, {'MODEL_NAME': 'gemini/gemini-2.5-flash'})


class ConnectorEventTest(APITestCase):
    """The Deliveries tab: what a connector did, kept by connector, readable by a superuser only."""

    def setUp(self):
        core_mod._REGISTRY = {}
        core_mod._connectors_seeded = False
        self.superuser = User.objects.create_superuser('admin_events', 'admin_events@test.com', 'password')
        self.regular_user = User.objects.create_user('user_events', 'user_events@test.com', 'password')
        _, self.super_token = AuthToken.objects.create(self.superuser)
        _, self.user_token = AuthToken.objects.create(self.regular_user)

    def _auth(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_an_event_is_kept_with_what_it_was_about(self):
        record_event('slack', 'notification', True, '', subject='data_leak', duration=0.4)
        event = ConnectorEvent.objects.get()
        self.assertEqual((event.connector_id, event.kind, event.ok, event.subject), ('slack', 'notification', True, 'data_leak'))

    def test_only_the_last_events_of_a_connector_are_kept_and_the_others_are_left_alone(self):
        record_event('citadel', 'test', True)
        with patch.object(ConnectorEvent, 'KEEP', 3):
            for i in range(5):
                record_event('slack', 'test', True, f'pass {i}')
        self.assertEqual(ConnectorEvent.objects.filter(connector_id='slack').count(), 3)
        self.assertEqual(list(ConnectorEvent.objects.filter(connector_id='slack').values_list('message', flat=True)), ['pass 4', 'pass 3', 'pass 2'])
        self.assertEqual(ConnectorEvent.objects.filter(connector_id='citadel').count(), 1)

    def test_a_journal_that_cannot_be_written_never_stops_what_it_is_a_journal_of(self):
        with patch.object(ConnectorEvent.objects, 'create', side_effect=RuntimeError('database is gone')):
            record_event('slack', 'test', True)  # does not raise

    def test_the_test_button_and_the_weekly_check_are_told_apart(self):
        entry = core_mod._get_registry()['slack']
        with patch.dict(entry, {'health_check': lambda plain: {'success': False, 'message': 'no token'}}):
            test_connector('slack')
            test_connector('slack', kind='health')
        kinds = list(ConnectorEvent.objects.filter(connector_id='slack').order_by('id').values_list('kind', 'ok', 'message'))
        self.assertEqual(kinds, [('test', False, 'no token'), ('health', False, 'no token')])

    def test_the_api_lists_newest_first_and_can_keep_one_kind(self):
        record_event('slack', 'test', True, 'first')
        record_event('slack', 'notification', False, 'failed (timeout)', subject='cyber_watch_new_cve')
        record_event('citadel', 'test', True, 'other connector')
        self._auth(self.super_token)
        events = self.client.get('/api/connectors/slack/deliveries/').json()
        self.assertEqual([e['message'] for e in events], ['failed (timeout)', 'first'])
        self.assertEqual(events[0]['subject'], 'cyber_watch_new_cve')
        only = self.client.get('/api/connectors/slack/deliveries/?kind=test').json()
        self.assertEqual([e['message'] for e in only], ['first'])

    def test_the_api_is_for_a_superuser_and_knows_its_connectors(self):
        self._auth(self.user_token)
        self.assertEqual(self.client.get('/api/connectors/slack/deliveries/').status_code, status.HTTP_403_FORBIDDEN)
        self.client.credentials()
        self.assertIn(self.client.get('/api/connectors/slack/deliveries/').status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
        self._auth(self.super_token)
        self.assertEqual(self.client.get('/api/connectors/nope/deliveries/').status_code, status.HTTP_404_NOT_FOUND)

    def test_a_notification_is_kept_on_the_connector_its_channel_goes_through(self):
        from common.core import _keep_delivery
        _keep_delivery('data_leak', 'email', 'ok', 0.2)
        _keep_delivery('data_leak', 'slack', 'failed (HTTP 500)', None)
        _keep_delivery('data_leak', 'citadel', 'no recipients', None)
        by = {e.connector_id: e for e in ConnectorEvent.objects.all()}
        self.assertTrue(by['smtp'].ok and by['smtp'].message == '' and by['smtp'].subject == 'data_leak')
        self.assertFalse(by['slack'].ok)
        self.assertEqual(by['slack'].message, 'failed (HTTP 500)')
        self.assertTrue(by['citadel'].ok)  # nobody to send to is not a failure of the connector

    def test_the_fields_say_the_setting_they_come_from(self):
        fields = {f['name']: f for f in get_connector_by_id('anthropic')['fields']}
        self.assertEqual(fields['ANTHROPIC_API_KEY']['settings_key'], 'ANTHROPIC_API_KEY')
        self.assertEqual(fields['ANTHROPIC_BASE_URL']['litellm_provider'], 'anthropic')

    def test_an_ai_call_is_kept_with_its_model_whether_it_worked_or_not(self):
        import litellm
        from llm_gateway.router import LLMAuthenticationError
        from llm_gateway.router import LLMRouter
        config = {'api_key': 'k', 'model': 'anthropic/claude-test', 'base_url': ''}
        answer = MagicMock()
        answer.choices = [MagicMock(message=MagicMock(content='a summary'))]
        with patch.object(LLMRouter, '_get_llm_config', return_value=config), \
             patch('connectors.core.is_connector_configured', return_value=True):
            with patch('litellm.completion', return_value=answer):
                self.assertEqual(LLMRouter()._call_litellm('write', 'anthropic'), 'a summary')
            with patch('litellm.completion', side_effect=litellm.AuthenticationError('bad key', 'anthropic', 'claude')):
                with self.assertRaises(LLMAuthenticationError):
                    LLMRouter()._call_litellm('write', 'anthropic')
        worked, failed = ConnectorEvent.objects.filter(connector_id='anthropic').order_by('id')
        self.assertEqual((worked.kind, worked.ok, worked.subject), ('ai', True, 'anthropic/claude-test'))
        self.assertEqual((failed.kind, failed.ok), ('ai', False))
        self.assertIn('AuthenticationError', failed.message)



class PauseAndModuleSwitchTest(APITestCase):
    def setUp(self):
        NotificationSetting.objects.all().delete()
        self.superuser = User.objects.create_superuser('pause_admin', 'admin@test.com', 'password')
        _, token = AuthToken.objects.create(self.superuser)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_a_connector_is_paused_and_resumed_without_losing_its_settings(self):
        save_connector_overrides('slack', {'SLACK_CHANNEL': 'C123'})
        resp = self.client.post('/api/connectors/slack/pause/', {'paused': True}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data['paused'])
        self.assertEqual(core_mod.get_config_value('slack', 'SLACK_CHANNEL'), 'C123')
        self.assertFalse(self.client.post('/api/connectors/slack/pause/', {'paused': False}, format='json').data['paused'])

    def test_a_paused_connector_sends_no_notification(self):
        NotificationSetting.objects.create(notification_type='data_leak', channel='slack', enabled=True)
        self.assertTrue(is_enabled('data_leak', 'slack'))
        core_mod.set_paused('slack', True)
        self.assertFalse(is_enabled('data_leak', 'slack'))

    def test_a_paused_connector_is_not_tested(self):
        core_mod.set_paused('slack', True)
        result = core_mod.test_connector('slack')
        self.assertFalse(result['success'])
        self.assertIn('paused', result['message'])

    def test_a_paused_connector_stops_its_scheduled_fetch(self):
        from cyber_watch.core import fetch_kev
        core_mod.set_paused('cisa_kev', True)
        with patch('cyber_watch.core.requests.get') as get:
            fetch_kev()
        get.assert_not_called()

    def test_a_paused_certstream_skips_every_message(self):
        import dns_finder.core as dns_core
        core_mod.set_paused('certstream', True)
        dns_core._paused_check.update(at=0.0, value=False)
        try:
            with patch('dns_finder.core.certificate_domains') as domains:
                dns_core.print_callback({}, None)
            domains.assert_not_called()
        finally:
            dns_core._paused_check.update(at=0.0, value=False)

    def test_the_pause_needs_a_boolean_and_a_connector_that_can_be_paused(self):
        self.assertEqual(self.client.post('/api/connectors/slack/pause/', {'paused': 'yes'}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/connectors/nope/pause/', {'paused': True}, format='json').status_code, 404)
        self.assertEqual(self.client.post('/api/connectors/ldap/pause/', {'paused': True}, format='json').status_code, 403)

    def test_a_whole_module_is_switched_on_then_off(self):
        resp = self.client.post(BASE + 'module/data_leak/', {'enabled': True}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data)
        for t in resp.data:
            self.assertTrue(all(c['enabled'] for c in t['channels'].values()))
        self.assertFalse(NotificationSetting.objects.filter(notification_type='threats_watcher').exists())
        resp = self.client.post(BASE + 'module/data_leak/', {'enabled': False}, format='json')
        for t in resp.data:
            self.assertFalse(any(c['enabled'] for c in t['channels'].values()))

    def test_the_module_switch_refuses_a_bad_request(self):
        self.assertEqual(self.client.post(BASE + 'module/nope/', {'enabled': True}, format='json').status_code, 404)
        self.assertEqual(self.client.post(BASE + 'module/data_leak/', {'enabled': 'on'}, format='json').status_code, 400)
        self.client.credentials()
        self.assertEqual(self.client.post(BASE + 'module/data_leak/', {'enabled': True}, format='json').status_code, 401)


class AIUsageTest(APITestCase):
    URL = '/api/connectors/openai/usage/'

    def setUp(self):
        self.client.force_authenticate(User.objects.create_superuser('usage_admin', 'u@test.com', 'pass'))

    def test_every_call_adds_to_the_figures_of_its_day(self):
        from connectors.core import record_ai_usage
        record_ai_usage('openai', True, 100, 20, 0.002)
        record_ai_usage('openai', False)
        data = self.client.get(self.URL).json()
        self.assertEqual((data['calls'], data['failed'], data['promptTokens'], data['completionTokens']), (2, 1, 100, 20))
        self.assertEqual(data['cost'], 0.002)
        self.assertEqual(data['perDay'][-1], {'date': data['perDay'][-1]['date'], 'calls': 2, 'tokens': 120, 'cost': 0.002})

    def test_the_figures_follow_the_window_and_the_connector(self):
        from connectors.core import record_ai_usage
        record_ai_usage('anthropic', True, 5, 5)
        for days in (7, 30, 90):
            data = self.client.get(f'{self.URL}?days={days}').json()
            self.assertEqual((data['windowDays'], len(data['perDay']), data['calls']), (days, days, 0))
        self.assertEqual(len(self.client.get(f'{self.URL}?days=15').json()['perDay']), 30)

    def test_an_unknown_connector_is_a_404(self):
        self.assertEqual(self.client.get('/api/connectors/nope/usage/').status_code, 404)

    def test_only_an_administrator_reads_it(self):
        self.client.force_authenticate(User.objects.create_user('usage_reader', 'r@test.com', 'pass'))
        self.assertEqual(self.client.get(self.URL).status_code, 403)

    def test_a_call_through_the_router_is_counted_with_its_tokens(self):
        from llm_gateway.router import LLMRouter
        from connectors.models import AIUsage
        response = MagicMock()
        response.choices[0].message.content = 'text'
        response.usage.prompt_tokens, response.usage.completion_tokens = 12, 3
        with patch('litellm.completion', return_value=response), patch('litellm.completion_cost', return_value=0.0005), \
             patch('connectors.core.get_config_value', return_value='x'), patch('connectors.core.litellm_default_api_base', return_value=None), \
             patch('connectors.core.is_connector_configured', return_value=True):
            LLMRouter().generate_text('hi', provider_name='openai')
        row = AIUsage.objects.get(connector_id='openai')
        self.assertEqual((row.calls, row.failed, row.prompt_tokens, row.completion_tokens, row.cost), (1, 0, 12, 3, 0.0005))


class NotificationColumnsTest(APITestCase):
    def setUp(self):
        NotificationSetting.objects.all().delete()
        self.client.force_authenticate(User.objects.create_superuser('columns_admin', 'c@test.com', 'pass'))

    def _on(self, channel):
        return {t['id'] for t in self.client.get('/api/connectors/notifications/').json() if t['channels'].get(channel, {}).get('enabled')}

    def test_a_module_can_be_switched_on_one_channel_only(self):
        response = self.client.post('/api/connectors/notifications/module/data_leak/', {'enabled': True, 'channel': 'slack'}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._on('slack'), {'data_leak', 'data_leak_group'})
        self.assertEqual(self._on('email'), set())

    def test_a_channel_can_be_switched_for_every_notification(self):
        self.assertEqual(self.client.post('/api/connectors/notifications/channel/email/', {'enabled': True}, format='json').status_code, 200)
        every = {t['id'] for t in self.client.get('/api/connectors/notifications/').json() if 'email' in t['channels']}
        self.assertEqual(self._on('email'), every)
        self.client.post('/api/connectors/notifications/channel/email/', {'enabled': False}, format='json')
        self.assertEqual(self._on('email'), set())

    def test_a_bad_request_is_refused(self):
        self.assertEqual(self.client.post('/api/connectors/notifications/channel/email/', {'enabled': 'yes'}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/connectors/notifications/channel/fax/', {'enabled': True}, format='json').status_code, 404)


class MyNotificationsTest(APITestCase):
    URL = '/api/connectors/notifications/mine/'

    def setUp(self):
        NotificationSetting.objects.all().delete()
        self.user = User.objects.create_user('subscriber_me', 'me@test.com', 'pass')
        self.client.force_authenticate(self.user)

    def _item(self, module):
        return next(m for m in self.client.get(self.URL).json() if m['module'] == module)

    def test_a_user_sees_every_module_and_what_they_get(self):
        modules = [m['module'] for m in self.client.get(self.URL).json()]
        self.assertEqual(modules, ['threats_watcher', 'cyber_watch', 'data_leak', 'dns_finder', 'website_monitoring'])
        item = self._item('threats_watcher')
        self.assertFalse(item['email'])
        self.assertFalse(item['available'])
        self.assertEqual([f['name'] for f in item['flags']], ['notify_trendy_words', 'notify_monitored_keywords', 'notify_weekly_summary', 'notify_breaking_news'])

    def test_a_module_is_available_when_its_email_is_switched_on(self):
        save_setting('data_leak', 'email', enabled=True)
        self.assertTrue(self._item('data_leak')['available'])
        self.assertFalse(self._item('dns_finder')['available'])

    def test_a_user_subscribes_and_unsubscribes_themselves(self):
        response = self.client.patch(self.URL, {'module': 'data_leak', 'email': True}, format='json')
        self.assertTrue(response.json()['email'])
        self.assertTrue(Subscriber.objects.get(user_rec=self.user).email)
        self.assertFalse(self.client.patch(self.URL, {'module': 'data_leak', 'email': False}, format='json').json()['email'])

    def test_a_user_chooses_the_kinds_of_a_module(self):
        self.client.patch(self.URL, {'module': 'threats_watcher', 'email': True, 'flags': {'notify_weekly_summary': False}}, format='json')
        flags = {f['name']: f['value'] for f in self._item('threats_watcher')['flags']}
        self.assertFalse(flags['notify_weekly_summary'])
        self.assertTrue(flags['notify_breaking_news'])

    def test_what_is_not_theirs_to_set_is_refused(self):
        for body in ({'module': 'nope'}, {'module': 'data_leak', 'email': 'yes'}, {'module': 'data_leak', 'flags': {'is_admin': True}},
                     {'module': 'threats_watcher', 'flags': {'notify_weekly_summary': 'no'}}):
            self.assertIn(self.client.patch(self.URL, body, format='json').status_code, (400, 404), body)

    def test_each_user_has_their_own_subscription(self):
        self.client.patch(self.URL, {'module': 'data_leak', 'email': True}, format='json')
        self.client.force_authenticate(User.objects.create_user('someone_else', 'e@test.com', 'pass'))
        self.assertFalse(self._item('data_leak')['email'])

    def test_a_visitor_has_nothing_to_read(self):
        from rest_framework.test import APIClient
        self.assertEqual(APIClient().get(self.URL).status_code, 401)
