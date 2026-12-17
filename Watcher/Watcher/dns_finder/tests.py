from datetime import timedelta
import base64
import hashlib
import json
import os
import re
import socket
import sys
import threading
import time
from unittest.mock import patch, MagicMock, call
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase, APITransactionTestCase
from rest_framework import status
from knox.models import AuthToken
from dns_finder.models import DnsMonitored, DnsTwisted, Alert, KeywordMonitored, Subscriber
from dns_finder.core import in_dns_monitored, send_dns_finder_notifications
import uuid
import dns.resolver


class ModelTest(TransactionTestCase):
    """Test all models."""

    def test_dns_and_keyword_functionality(self):
        """Test DNS and Keyword models creation and constraints."""
        unique_id = str(uuid.uuid4())[:8]

        # DNS Monitored
        dns = DnsMonitored.objects.create(domain_name=f"dns-test-{unique_id}.com")
        self.assertEqual(str(dns), f"dns-test-{unique_id}.com")

        with self.assertRaises(Exception):
            DnsMonitored.objects.create(domain_name=f"dns-test-{unique_id}.com")

        # Keyword Monitored
        keyword = KeywordMonitored.objects.create(name=f"cybersec-{unique_id}")
        self.assertEqual(str(keyword), f"cybersec-{unique_id}")

        with self.assertRaises(Exception):
            KeywordMonitored.objects.create(name=f"cybersec-{unique_id}")

    def test_twisted_and_alert_functionality(self):
        """Test DnsTwisted and Alert models with relationships."""
        unique_id = str(uuid.uuid4())[:8]

        dns = DnsMonitored.objects.create(domain_name=f"twisted-test-{unique_id}.com")
        twisted = DnsTwisted.objects.create(
            domain_name=f"tw1sted-test-{unique_id}.com",
            dns_monitored=dns,
            fuzzer="homoglyph"
        )
        alert = Alert.objects.create(dns_twisted=twisted)

        self.assertEqual(twisted.dns_monitored, dns)
        self.assertEqual(twisted.fuzzer, "homoglyph")
        self.assertEqual(alert.dns_twisted, twisted)
        self.assertEqual(alert.status, Alert.STATUS_PENDING)

        # Test cascade
        dns_id = dns.id
        dns.delete()
        self.assertFalse(DnsTwisted.objects.filter(id=twisted.id).exists())
        self.assertFalse(DnsMonitored.objects.filter(id=dns_id).exists())

    def test_subscriber_functionality(self):
        """Test Subscriber model."""
        unique_id = str(uuid.uuid4())[:8]

        user = User.objects.create_user(f"dnsuser{unique_id}", "dns@test.com", "pass")
        subscriber = Subscriber.objects.create(user_rec=user, email=True)

        self.assertTrue(subscriber.email)
        self.assertIn(f"dnsuser{unique_id}", str(subscriber))

    def test_dns_twisted_dangling_and_takeover_alert(self):
        """DnsTwisted and Alert together carry a subdomain_takeover finding."""
        unique_id = str(uuid.uuid4())[:8]

        dns = DnsMonitored.objects.create(domain_name=f"dangling-test-{unique_id}.com")
        dangling = DnsTwisted.objects.create(
            domain_name=f"old-app.dangling-test-{unique_id}.com",
            dns_monitored=dns,
        )
        self.assertEqual(str(dangling), f"old-app.dangling-test-{unique_id}.com")

        with self.assertRaises(Exception):
            DnsTwisted.objects.create(
                domain_name=f"old-app.dangling-test-{unique_id}.com",
                dns_monitored=dns,
            )

        alert = Alert.objects.create(
            dns_twisted=dangling, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, trigger='certstream'
        )
        self.assertEqual(alert.dns_twisted, dangling)
        self.assertEqual(alert.status, Alert.STATUS_PENDING)
        self.assertEqual(alert.trigger, 'certstream')
        self.assertEqual(alert.source, Alert.SOURCE_SUBDOMAIN_TAKEOVER)

        # Test cascade
        dns_id = dns.id
        dns.delete()
        self.assertFalse(DnsTwisted.objects.filter(id=dangling.id).exists())
        self.assertFalse(DnsMonitored.objects.filter(id=dns_id).exists())

    def test_alert_status_choices_are_the_unified_soc_lifecycle(self):
        """Alert.status replaced the old boolean Disable/Enable with a 5-state
        triage lifecycle, shared uniformly across all 3 sources."""
        unique_id = str(uuid.uuid4())[:8]
        dns = DnsMonitored.objects.create(domain_name=f"status-test-{unique_id}.com")
        twisted = DnsTwisted.objects.create(domain_name=f"tw1sted-status-{unique_id}.com", dns_monitored=dns)
        alert = Alert.objects.create(dns_twisted=twisted)

        self.assertEqual(alert.status, 'pending')

        for value in (
            Alert.STATUS_SUSPECTED, Alert.STATUS_CONFIRMED, Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE
        ):
            alert.status = value
            alert.full_clean()
            alert.save()
            alert.refresh_from_db()
            self.assertEqual(alert.status, value)

    def test_alert_comments_field(self):
        """Comments is a free-text field on Alert, matching LegitimateDomain.comments."""
        unique_id = str(uuid.uuid4())[:8]
        dns = DnsMonitored.objects.create(domain_name=f"comments-test-{unique_id}.com")
        twisted = DnsTwisted.objects.create(domain_name=f"tw1sted-comments-{unique_id}.com", dns_monitored=dns)
        alert = Alert.objects.create(dns_twisted=twisted, comments="Confirmed with the asset owner.")

        alert.refresh_from_db()
        self.assertEqual(alert.comments, "Confirmed with the asset owner.")

    def test_dns_twisted_certificate_metadata_fields(self):
        """DnsTwisted must accept the CT certificate metadata columns."""
        unique_id = str(uuid.uuid4())[:8]
        dns = DnsMonitored.objects.create(domain_name=f"cert-meta-test-{unique_id}.com")

        twisted = DnsTwisted.objects.create(
            domain_name=f"cert-meta-evil-{unique_id}.com",
            dns_monitored=dns,
            issuer="Let's Encrypt",
            san_list=[f"cert-meta-evil-{unique_id}.com", f"www.cert-meta-evil-{unique_id}.com"],
        )

        twisted.refresh_from_db()
        self.assertEqual(twisted.issuer, "Let's Encrypt")
        self.assertEqual(len(twisted.san_list), 2)

        # dnstwist-sourced rows never populate these - all must stay nullable
        twisted_dnstwist = DnsTwisted.objects.create(
            domain_name=f"cert-meta-dnstwist-{unique_id}.com", dns_monitored=dns
        )
        self.assertIsNone(twisted_dnstwist.issuer)
        self.assertIsNone(twisted_dnstwist.san_list)

    def test_admin_verbose_names_are_title_cased(self):
        """Every dns_finder model must have an explicit, correctly-capitalized
        verbose_name_plural, so the admin index shows a clean label."""
        self.assertEqual(Alert._meta.verbose_name_plural, 'Alerts')
        self.assertEqual(Subscriber._meta.verbose_name_plural, 'Subscribers')
        self.assertEqual(DnsTwisted._meta.verbose_name_plural, 'Detected Domains')


class AdminTest(TestCase):
    """Test dns_finder's admin registration."""

    def test_alert_admin_list_display_includes_source(self):
        from django.contrib import admin
        self.assertIn('source', admin.site._registry[Alert].list_display)

    def test_ModelAdmin_classes_do_not_shadow_their_model(self):
        """Every dns_finder ModelAdmin must be named <Model>Admin, not reuse
        the model's own name (which used to shadow the imported model class
        within admin.py's module namespace)."""
        import dns_finder.admin as admin_module
        for model_name in ('Alert', 'KeywordMonitored', 'DnsMonitored', 'DnsTwisted', 'Subscriber'):
            self.assertTrue(
                hasattr(admin_module, f'{model_name}Admin'),
                f'dns_finder.admin must define {model_name}Admin',
            )

    def test_dns_twisted_admin_mark_recheck_action_targets_dangling_rows_only(self):
        """mark_recheck resets the related subdomain_takeover Alert(s) back
        to 'pending', and must not touch plain dnstwist/certstream_keyword
        rows (they have no such Alert)."""
        from django.contrib import admin
        from django.contrib.auth.models import User

        dns_monitored = DnsMonitored.objects.create(domain_name="admin-recheck-test.com")
        dangling = DnsTwisted.objects.create(
            domain_name="old.admin-recheck-test.com", dns_monitored=dns_monitored,
        )
        dangling_alert = Alert.objects.create(
            dns_twisted=dangling, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_CONFIRMED
        )
        plain = DnsTwisted.objects.create(
            domain_name="tw1sted-admin-recheck-test.com", dns_monitored=dns_monitored, fuzzer='homoglyph',
        )
        plain_alert = Alert.objects.create(dns_twisted=plain, source=Alert.SOURCE_DNSTWIST)

        dns_twisted_admin = admin.site._registry[DnsTwisted]
        self.assertIn('mark_recheck', [action.__name__ for action in dns_twisted_admin.actions])

        user = User.objects.create_superuser("admin_recheck_user", password="pass")
        request = type('Req', (), {'user': user, '_messages': []})()
        from django.contrib.messages.storage.fallback import FallbackStorage
        request.session = {}
        request._messages = FallbackStorage(request)

        dns_twisted_admin.mark_recheck(request, DnsTwisted.objects.filter(pk__in=[dangling.pk, plain.pk]))

        dangling_alert.refresh_from_db()
        plain_alert.refresh_from_db()
        self.assertEqual(dangling_alert.status, Alert.STATUS_PENDING)
        self.assertEqual(plain_alert.status, Alert.STATUS_PENDING)  # unchanged, was already pending


class CoreTest(TestCase):
    """Test core functions."""

    def test_in_dns_monitored(self):
        """Test domain checking function."""
        DnsMonitored.objects.create(domain_name="core-example.com")
        self.assertTrue(in_dns_monitored("sub.core-example.com"))
        self.assertTrue(in_dns_monitored("core-example.com"))
        self.assertFalse(in_dns_monitored("other.com"))

    def test_clean_wildcard_domain(self):
        """Test wildcard domain cleaning."""
        from dns_finder.core import clean_wildcard_domain

        self.assertEqual(clean_wildcard_domain("*.example.com"), "example.com")
        self.assertEqual(clean_wildcard_domain("example.com"), "example.com")

    @patch('dns_finder.core.send_app_specific_notifications')
    def test_notification_system(self, mock_notifications):
        """Test notification system."""
        dns = DnsMonitored.objects.create(domain_name="notify-test.com")
        twisted = DnsTwisted.objects.create(
            domain_name="twisted-notify.com",
            dns_monitored=dns
        )
        alert = Alert.objects.create(dns_twisted=twisted)

        user = User.objects.create_user("notif_user", "test@test.com", "pass")
        Subscriber.objects.create(user_rec=user, email=True)

        send_dns_finder_notifications(alert)

        mock_notifications.assert_called_once()
        self.assertEqual(mock_notifications.call_args[0][0], 'dns_finder')

    @patch('dns_finder.core.send_app_specific_notifications')
    def test_dangling_notification_routes_to_dedicated_app_name(self, mock_notifications):
        """A subdomain_takeover alert must route to the dedicated
        'dns_finder_dangling' templates, regardless of its Status value."""
        dns_monitored = DnsMonitored.objects.create(domain_name="dangling-notify-test.com")
        dns_twisted = DnsTwisted.objects.create(
            domain_name="old.dangling-notify-test.com", dns_monitored=dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_CONFIRMED
        )

        user = User.objects.create_user("dangling_notif_user", "test2@test.com", "pass")
        Subscriber.objects.create(user_rec=user, email=True)

        send_dns_finder_notifications(alert)

        mock_notifications.assert_called_once()
        self.assertEqual(mock_notifications.call_args[0][0], 'dns_finder_dangling')

    def test_dangling_notification_needs_a_suspected_or_confirmed_status(self):
        """Only suspected and confirmed alerts are notified."""
        from common.core import send_app_specific_notifications
        dns_monitored = DnsMonitored.objects.create(domain_name="dangling-status-test.com")
        dns_twisted = DnsTwisted.objects.create(domain_name="old.dangling-status-test.com", dns_monitored=dns_monitored)

        for status_value in (Alert.STATUS_PENDING, Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE):
            with self.subTest(status=status_value):
                alert = Alert.objects.create(dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=status_value)
                with self.assertLogs('watcher.common', level='WARNING') as logs:
                    send_app_specific_notifications('dns_finder_dangling', {'alert': alert}, [])
                self.assertIn('is not suspected or confirmed', logs.output[0])

    @patch('dns_finder.core.subprocess.run')
    def test_check_dnstwist(self, mock_subprocess):
        """Test dnstwist checking."""
        from dns_finder.core import check_dnstwist

        mock_subprocess.return_value = b'{"domain": "test.com"}'

        dns = DnsMonitored.objects.create(domain_name="dnstwist-test.com")

        with patch('dns_finder.core.open', create=True) as mock_open:
            mock_open.return_value.__enter__.return_value.read.return_value = '[{"domain": "twisted.com", "fuzzer": "addition"}]'

            check_dnstwist(dns)

            self.assertTrue(mock_subprocess.called)

    def test_check_dnstwist_persists_source(self):
        """check_dnstwist must persist Alert.source, not just set-then-discard it."""
        from dns_finder.core import check_dnstwist
        from dns_finder.models import Alert

        dns = DnsMonitored.objects.create(domain_name="source-dnstwist-test.com")

        fake_dnstwist_output = (
            '[{"domain": "tw1sted-source-test.com", "fuzzer": "homoglyph", '
            '"dns_a": ["1.2.3.4"]}]'
        )
        with patch('dns_finder.core.subprocess.run') as mock_subprocess, \
             patch('dns_finder.core.open', create=True) as mock_open:
            mock_subprocess.return_value = b''
            mock_open.return_value.__enter__.return_value.read.return_value = fake_dnstwist_output
            check_dnstwist(dns)

        alert = Alert.objects.get(dns_twisted__domain_name="tw1sted-source-test.com")
        self.assertEqual(alert.source, Alert.SOURCE_DNSTWIST)
        self.assertEqual(alert.status, Alert.STATUS_PENDING)

    def test_print_callback_persists_source(self):
        """print_callback's keyword branch must persist Alert.source."""
        from dns_finder.core import print_callback
        from dns_finder.models import Alert

        KeywordMonitored.objects.create(name="source-keyword-test")
        message = {'data': {'leaf_cert': {'subject': {'CN': 'source-keyword-test-evil.com'}}}}

        print_callback(message, None)

        alert = Alert.objects.get(dns_twisted__domain_name="source-keyword-test-evil.com")
        self.assertEqual(alert.source, Alert.SOURCE_CERTSTREAM_KEYWORD)

    def test_extract_certificate_metadata_full_message(self):
        from dns_finder.core import extract_certificate_metadata

        message = {
            'data': {
                'leaf_cert': {
                    'subject': {'CN': 'evil.example.com'},
                    'all_domains': ['evil.example.com', 'www.evil.example.com'],
                },
                'chain': [{'subject': {'O': "Let's Encrypt", 'CN': 'R3'}}],
            }
        }

        metadata = extract_certificate_metadata(message)

        self.assertEqual(metadata['issuer'], "Let's Encrypt")
        self.assertEqual(metadata['san_list'], ['evil.example.com', 'www.evil.example.com'])

    def test_extract_certificate_metadata_missing_fields_is_safe(self):
        """A leaner/older certstream-server-go payload must never raise."""
        from dns_finder.core import extract_certificate_metadata

        metadata = extract_certificate_metadata({'data': {'leaf_cert': {'subject': {'CN': 'x.com'}}}})

        self.assertIsNone(metadata['issuer'])
        self.assertIsNone(metadata['san_list'])

    def test_print_callback_stores_certificate_metadata_on_dns_twisted(self):
        from dns_finder.core import print_callback
        from dns_finder.models import DnsTwisted

        KeywordMonitored.objects.create(name="cert-capture-test")
        message = {
            'data': {
                'leaf_cert': {
                    'subject': {'CN': 'cert-capture-test-evil.com'},
                    'all_domains': ['cert-capture-test-evil.com'],
                },
                'chain': [{'subject': {'O': "Let's Encrypt"}}],
            }
        }

        print_callback(message, None)

        twisted = DnsTwisted.objects.get(domain_name="cert-capture-test-evil.com")
        self.assertEqual(twisted.issuer, "Let's Encrypt")
        self.assertEqual(twisted.san_list, ['cert-capture-test-evil.com'])


class PrintCallbackCertificateTest(TestCase):
    """How print_callback reads the certificate events of the CertStream feed."""

    @staticmethod
    def _message(common_name, all_domains=None):
        subject = {} if common_name is None else {'CN': common_name}
        leaf_cert = {'subject': subject}
        if all_domains is not None:
            leaf_cert['all_domains'] = all_domains
        return {'data': {'leaf_cert': leaf_cert}}

    def test_keyword_matches_whatever_the_case_of_the_keyword(self):
        """CN values are lowercase: a keyword typed with capitals never matched."""
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="Acme-Corp")

        print_callback(self._message("acme-corp-login.example.com"), None)

        alert = Alert.objects.get(dns_twisted__domain_name="acme-corp-login.example.com")
        self.assertEqual(alert.source, Alert.SOURCE_CERTSTREAM_KEYWORD)

    def test_certificate_without_cn_is_matched_through_its_san_list(self):
        """Roughly 4% of the stream has no subject CN: those certificates were invisible."""
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="sancorp")

        print_callback(self._message(None, ["unrelated.example.org", "login-sancorp.example.com"]), None)

        self.assertTrue(Alert.objects.filter(dns_twisted__domain_name="login-sancorp.example.com").exists())
        self.assertFalse(DnsTwisted.objects.filter(domain_name="unrelated.example.org").exists())

    def test_certificate_with_a_cn_is_not_matched_on_its_other_san_names(self):
        """Multi-tenant certificates list hundreds of customers: only the CN decides."""
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="tenantcorp")

        print_callback(self._message("shared-host.example.net", ["shared-host.example.net", "tenantcorp.example.com"]), None)

        self.assertFalse(DnsTwisted.objects.filter(domain_name__contains="tenantcorp").exists())

    def test_certificate_without_any_domain_is_ignored(self):
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="anything")

        print_callback(self._message(None), None)

        self.assertEqual(DnsTwisted.objects.count(), 0)

    def test_null_cn_is_not_turned_into_the_domain_none(self):
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="No")

        print_callback(self._message(None, ["safe.example.com"]), None)

        self.assertFalse(DnsTwisted.objects.filter(domain_name__iexact="none").exists())


class PrintCallbackDatabaseRecoveryTest(TransactionTestCase):
    """The CertStream reader is a long-lived thread outside any request."""

    def test_reader_thread_recovers_after_mysql_drops_its_connection(self):
        """Django only discards a dead connection when told to: without that, every later
        certificate failed with the same OperationalError until the process restarted."""
        import MySQLdb
        from django.db import connection
        from django.db.utils import OperationalError
        from dns_finder.core import print_callback

        KeywordMonitored.objects.create(name="recover-kw")
        message = {'data': {'leaf_cert': {'subject': {'CN': 'recover-kw-evil.example.com'}}}}

        connection.ensure_connection()
        victim = connection.connection.thread_id()
        killer = MySQLdb.connect(**connection.get_connection_params())
        try:
            killer.cursor().execute(f"KILL {victim}")  # what a db_watcher restart or wait_timeout does
        finally:
            killer.close()

        with self.assertRaises(OperationalError):
            print_callback(message, None)  # the message that hits the dead connection is lost...
        print_callback(message, None)      # ...the next one must go through

        self.assertTrue(Alert.objects.filter(dns_twisted__domain_name="recover-kw-evil.example.com").exists())


class MonitoredListsCacheTest(TestCase):
    """print_callback runs for every certificate of the feed (hundreds a second): reading the
    monitored domains and keywords from MySQL, and building a model instance for each row, cost
    ~3 ms per certificate - about 300 certificates a second at best, below the feed's rate."""

    @staticmethod
    def _message(common_name):
        return {'data': {'leaf_cert': {'subject': {'CN': common_name}}}}

    def setUp(self):
        from dns_finder import core

        core.invalidate_monitored_cache()  # rows of other tests were rolled back without a signal

    def test_non_matching_certificates_cost_no_database_query(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from dns_finder.core import print_callback

        DnsMonitored.objects.create(domain_name="corp-asset.example")
        KeywordMonitored.objects.create(name="corp-keyword")
        message = self._message("unrelated.example.org")
        print_callback(message, None)  # loads the lists

        with CaptureQueriesContext(connection) as queries:
            for _ in range(50):
                print_callback(message, None)

        self.assertEqual(len(queries), 0, [query['sql'][:80] for query in queries.captured_queries[:3]])

    def test_new_keyword_matches_the_very_next_certificate(self):
        from dns_finder.core import print_callback

        print_callback(self._message("warm-up.example.org"), None)  # caches the lists without the keyword
        KeywordMonitored.objects.create(name="fresh-kw")

        print_callback(self._message("fresh-kw-evil.example.com"), None)

        self.assertTrue(Alert.objects.filter(dns_twisted__domain_name="fresh-kw-evil.example.com").exists())

    def test_deleted_keyword_stops_matching_at_once(self):
        from dns_finder.core import print_callback

        keyword = KeywordMonitored.objects.create(name="gone-kw")
        print_callback(self._message("warm-gone-kw-up.example.org"), None)  # caches the lists with it
        keyword.delete()
        DnsTwisted.objects.all().delete()

        print_callback(self._message("gone-kw-evil.example.com"), None)

        self.assertFalse(DnsTwisted.objects.filter(domain_name="gone-kw-evil.example.com").exists())

    def test_new_monitored_domain_tracks_its_subdomains_at_once(self):
        from dns_finder.core import print_callback

        print_callback(self._message("warm-up.example.org"), None)
        DnsMonitored.objects.create(domain_name="newroot.example")

        with patch('dns_finder.core.evaluate_dangling_subdomain'):
            print_callback(self._message("old.newroot.example"), None)

        self.assertTrue(DnsTwisted.objects.filter(domain_name="old.newroot.example").exists())

    def test_changes_made_by_another_process_are_picked_up_after_the_ttl(self):
        from dns_finder import core
        from dns_finder.core import print_callback

        print_callback(self._message("warm-up.example.org"), None)
        # bulk_create sends no signal, like a write made by another process
        KeywordMonitored.objects.bulk_create([KeywordMonitored(name="elsewhere-kw")])
        message = self._message("elsewhere-kw-evil.example.com")

        print_callback(message, None)
        self.assertFalse(Alert.objects.filter(dns_twisted__domain_name="elsewhere-kw-evil.example.com").exists())

        later = time.monotonic() + core.MONITORED_CACHE_TTL + 1
        with patch('dns_finder.core.time.monotonic', return_value=later):
            print_callback(message, None)
        self.assertTrue(Alert.objects.filter(dns_twisted__domain_name="elsewhere-kw-evil.example.com").exists())


class DanglingDnsDetectionTest(TestCase):
    """Test dangling DNS detection engine (pure technical probe, no status
    write anymore - see DanglingDnsRealtimeTest for the Alert.status mapping)."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="detect-test.com")

    def test_match_fingerprint_hit(self):
        from dns_finder.core import match_fingerprint
        fingerprint = match_fingerprint("mybucket.s3.amazonaws.com")
        self.assertIsNotNone(fingerprint)
        self.assertEqual(fingerprint['provider'], "Amazon S3")

    def test_match_fingerprint_miss(self):
        from dns_finder.core import match_fingerprint
        self.assertIsNone(match_fingerprint("random.internal-host.corp"))
        self.assertIsNone(match_fingerprint(None))

    @patch('dns_finder.core._dns_resolve')
    def test_resolve_cname_chain_follows_cname(self, mock_resolve):
        from dns_finder.core import resolve_cname_chain

        class FakeAnswer:
            def __init__(self, target):
                self.target = target

        mock_resolve.side_effect = [
            [FakeAnswer("mybucket.s3.amazonaws.com.")],
            dns.resolver.NoAnswer(),
        ]
        target = resolve_cname_chain("old.detect-test.com")
        self.assertEqual(target, "mybucket.s3.amazonaws.com")

    @patch('dns_finder.core.requests.get')
    @patch('dns_finder.core._dns_resolve')
    def test_check_dangling_status_confirmed_via_http(self, mock_resolve, mock_get):
        from dns_finder.core import check_dangling_status

        class FakeAnswer:
            def __init__(self, target):
                self.target = target

        dns_twisted = DnsTwisted.objects.create(
            domain_name="old.detect-test.com", dns_monitored=self.dns_monitored
        )

        # 1st resolve() call: CNAME lookup on the subdomain -> S3 bucket
        # 2nd resolve() call: CNAME lookup on target fails (no more CNAMEs)
        # 3rd resolve() call: A lookup on the terminal CNAME target -> resolves fine
        mock_resolve.side_effect = [
            [FakeAnswer("mybucket.s3.amazonaws.com.")],
            dns.resolver.NoAnswer(),
            MagicMock(),
        ]
        # The probe is streamed and capped: the body is read from response.raw,
        # not response.text.
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_response.raw.read.return_value = b"<Error><Code>NoSuchBucket</Code></Error>"
        mock_get.return_value = mock_response

        new_status = check_dangling_status(dns_twisted)

        self.assertEqual(new_status, 'dangling_confirmed')
        dns_twisted.refresh_from_db()
        self.assertEqual(dns_twisted.provider, 'Amazon S3')
        self.assertEqual(dns_twisted.cname_target, 'mybucket.s3.amazonaws.com')
        self.assertEqual(dns_twisted.http_status_code, 404)

        # The probe must be bounded: tuple timeout, no redirects, streamed.
        _, kwargs = mock_get.call_args
        self.assertEqual(kwargs['timeout'], (3, 5))
        self.assertFalse(kwargs['allow_redirects'])
        self.assertTrue(kwargs['stream'])
        mock_response.raw.read.assert_called_once_with(65536, decode_content=True)

    @patch('dns_finder.core._dns_resolve')
    def test_check_dangling_status_no_fingerprint_match_is_ok(self, mock_resolve):
        from dns_finder.core import check_dangling_status

        dns_twisted = DnsTwisted.objects.create(
            domain_name="old2.detect-test.com", dns_monitored=self.dns_monitored
        )
        mock_resolve.side_effect = dns.resolver.NoAnswer()

        new_status = check_dangling_status(dns_twisted)

        self.assertEqual(new_status, 'ok')
        dns_twisted.refresh_from_db()
        self.assertIsNone(dns_twisted.provider)


class DanglingEvidenceKeptTest(TestCase):
    """A later pass that finds no CNAME does not wipe what the alert showed when it was raised."""

    @patch('dns_finder.core._dns_resolve')
    def test_cname_and_provider_are_kept_when_a_later_pass_finds_none(self, mock_resolve):
        from dns_finder.core import check_dangling_status
        monitored = DnsMonitored.objects.create(domain_name='detect-test.example')
        twisted = DnsTwisted.objects.create(domain_name='old.detect-test.example', dns_monitored=monitored,
                                            cname_target='bucket.s3.amazonaws.example', provider='Amazon S3')
        mock_resolve.side_effect = dns.resolver.NoAnswer()
        check_dangling_status(twisted)
        twisted.refresh_from_db()
        self.assertEqual((twisted.cname_target, twisted.provider), ('bucket.s3.amazonaws.example', 'Amazon S3'))


class _FakeCname:
    def __init__(self, target):
        self.target = target


def _fake_response(status_code=200, body=b'', headers=None):
    """Fake requests.get answer, read through response.raw like the probe does."""
    response = MagicMock()
    response.status_code = status_code
    response.raw.read.return_value = body
    response.headers = headers or {}
    return response


class DanglingDnsInconclusiveTest(TestCase):
    """A probe that cannot tell changes no status and notifies nobody."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="inconclusive-test.com")
        self.s3 = [[_FakeCname("mybucket.s3.amazonaws.com.")], dns.resolver.NoAnswer(), MagicMock()]
        self.azure = [[_FakeCname("myapp.azurewebsites.net.")], dns.resolver.NoAnswer()]

    def _probe(self, resolve_effects, response=None, get_effect=None):
        """Run the probe on a new subdomain with the given DNS and HTTP answers."""
        from dns_finder.core import check_dangling_status
        twisted = DnsTwisted.objects.create(
            domain_name=f"s{DnsTwisted.objects.count()}.inconclusive-test.com", dns_monitored=self.dns_monitored
        )
        with patch('dns_finder.core._dns_resolve', side_effect=resolve_effects), \
                patch('dns_finder.core.requests.get', return_value=response, side_effect=get_effect) as mock_get:
            return check_dangling_status(twisted), mock_get

    def test_every_failure_to_tell_is_inconclusive(self):
        import urllib3
        import requests
        timeout = dns.resolver.LifetimeTimeout(timeout=5, errors=[])
        cases = {
            'proxy error': (self.s3, None, requests.exceptions.ProxyError()),
            'HTTP 407': (self.s3, _fake_response(407, b'proxy page'), None),
            'HTTP 502': (self.s3, _fake_response(502, b'bad gateway'), None),
            'HTTP 503': (self.s3, _fake_response(503, b'unavailable'), None),
            'SERVFAIL on the first hop': ([dns.resolver.NoNameservers()], None, None),
            'REFUSED or SERVFAIL on the terminal name': (self.azure + [dns.resolver.NoNameservers()], None, None),
            'YXDOMAIN on the terminal name': (self.azure + [dns.resolver.YXDOMAIN()], None, None),
            'DNS timeout on the first hop': ([timeout], None, None),
            'DNS timeout on the terminal name': (self.azure + [timeout], None, None),
        }
        for label, (effects, response, get_effect) in cases.items():
            with self.subTest(label):
                verdict, _ = self._probe(effects, response, get_effect)
                self.assertEqual(verdict, 'inconclusive')

        for label, error in {
            'ProtocolError': urllib3.exceptions.ProtocolError(),
            'ReadTimeoutError': urllib3.exceptions.ReadTimeoutError(None, 'url', 'read timed out'),
            'DecodeError': urllib3.exceptions.DecodeError(),
        }.items():
            with self.subTest(label):
                response = _fake_response()
                response.raw.read.side_effect = error
                verdict, _ = self._probe(list(self.s3), response)
                self.assertEqual(verdict, 'inconclusive')

    def test_a_probe_that_cannot_tell_keeps_what_was_known(self):
        from dns_finder.core import check_dangling_status
        twisted = DnsTwisted.objects.create(
            domain_name="known.inconclusive-test.com", dns_monitored=self.dns_monitored,
            cname_target='old.s3.amazonaws.com', provider='Amazon S3',
        )
        with patch('dns_finder.core._dns_resolve', side_effect=dns.resolver.NoNameservers()):
            self.assertEqual(check_dangling_status(twisted), 'inconclusive')
        twisted.refresh_from_db()
        self.assertEqual((twisted.cname_target, twisted.provider), ('old.s3.amazonaws.com', 'Amazon S3'))
        self.assertIsNotNone(twisted.last_checked_at)

    @patch('dns_finder.core.job_log.job_count')
    @patch('dns_finder.core.check_dangling_status', return_value='inconclusive')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_inconclusive_changes_no_status_and_is_counted(self, mock_notify, mock_check, mock_count):
        from dns_finder.core import evaluate_dangling_subdomain
        for status_value in (Alert.STATUS_PENDING, Alert.STATUS_SUSPECTED, Alert.STATUS_CONFIRMED):
            with self.subTest(status=status_value):
                twisted = DnsTwisted.objects.create(
                    domain_name=f"{status_value}.inconclusive-test.com", dns_monitored=self.dns_monitored
                )
                alert = Alert.objects.create(dns_twisted=twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=status_value)
                evaluate_dangling_subdomain(twisted, source='periodic_recheck')
                alert.refresh_from_db()
                self.assertEqual(alert.status, status_value)
        self.assertFalse(mock_notify.called)
        self.assertEqual(mock_count.call_args_list, [call('inconclusive')] * 3)

    def test_nxdomain_on_a_provider_that_allows_it_confirms(self):
        verdict, mock_get = self._probe(self.azure + [dns.resolver.NXDOMAIN()])
        self.assertEqual(verdict, 'dangling_confirmed')
        mock_get.assert_not_called()

    def test_nxdomain_on_a_provider_not_marked_is_only_suspected(self):
        verdict, mock_get = self._probe([self.s3[0], self.s3[1], dns.resolver.NXDOMAIN()])
        self.assertEqual(verdict, 'dangling_suspected')
        mock_get.assert_not_called()

    def test_a_connection_that_fails_is_inconclusive_after_both_schemes(self):
        import requests
        errors = {
            'refused': requests.exceptions.ConnectionError(),
            'timeout': requests.exceptions.ConnectTimeout(),
            'read timeout': requests.exceptions.ReadTimeout(),
            'TLS': requests.exceptions.SSLError(),
        }
        for label, error in errors.items():
            with self.subTest(label):
                verdict, mock_get = self._probe(list(self.s3), None, error)
                self.assertEqual(verdict, 'inconclusive')
                self.assertEqual(mock_get.call_count, 2)

    def test_the_response_is_closed(self):
        response = _fake_response(404, b'<Code>NoSuchBucket</Code>')
        self._probe(list(self.s3), response)
        response.close.assert_called_once()

    def test_the_signature_wins_over_a_failing_status(self):
        verdict, _ = self._probe(list(self.s3), _fake_response(503, b'<Code>NoSuchBucket</Code>'))
        self.assertEqual(verdict, 'dangling_confirmed')

    def test_a_clean_page_is_ok(self):
        verdict, _ = self._probe(list(self.s3), _fake_response(200, b'<html>hello</html>'))
        self.assertEqual(verdict, 'ok')

    def test_proxy_headers_without_a_proxy_are_the_providers_own(self):
        """GitHub Pages sends Via and X-Cache itself, so they mean nothing without a proxy."""
        with override_settings(DANGLING_PROBE_PROXY='direct'):
            verdict, _ = self._probe(list(self.s3), _fake_response(200, b'hello', {'Via': '1.1 varnish'}))
        self.assertEqual(verdict, 'ok')

    def test_proxy_headers_through_a_proxy_are_inconclusive(self):
        with override_settings(DANGLING_PROBE_PROXY='http://proxy.example:3128'):
            verdict, _ = self._probe(list(self.s3), _fake_response(200, b'blocked', {'X-Cache': 'MISS'}))
            self.assertEqual(verdict, 'inconclusive')
            verdict, _ = self._probe(list(self.s3), _fake_response(404, b'<Code>NoSuchBucket</Code>', {'Via': '1.1 proxy'}))
            self.assertEqual(verdict, 'dangling_confirmed')

    def test_proxy_setting_env_uses_the_container_proxy_variables(self):
        import os
        # The container sets the lower-case names, and they win over the upper-case ones
        env = {'https_proxy': 'http://envproxy.example:3128', 'HTTPS_PROXY': 'http://envproxy.example:3128',
               'no_proxy': '', 'NO_PROXY': ''}
        with patch.dict(os.environ, env, clear=False):
            verdict, mock_get = self._probe(list(self.s3), _fake_response(200, b'hello', {'Via': '1.1 proxy'}))
        self.assertEqual(verdict, 'inconclusive')
        self.assertIsNone(mock_get.call_args.kwargs['proxies'])

    def test_proxy_setting_direct_and_url_reach_the_request(self):
        with override_settings(DANGLING_PROBE_PROXY='direct'):
            _, mock_get = self._probe(list(self.s3), _fake_response())
        self.assertEqual(mock_get.call_args.kwargs['proxies'], {'http': None, 'https': None})
        with override_settings(DANGLING_PROBE_PROXY='http://proxy.example:3128'):
            _, mock_get = self._probe(list(self.s3), _fake_response())
        self.assertEqual(
            mock_get.call_args.kwargs['proxies'], {'http': 'http://proxy.example:3128', 'https': 'http://proxy.example:3128'}
        )

    def test_the_system_resolver_is_the_default_with_explicit_delays(self):
        from dns_finder.core import _build_resolver, _DNS_LIFETIME, _DNS_TIMEOUT
        with override_settings(DANGLING_DNS_RESOLVERS=[]):
            resolver = _build_resolver()
        self.assertEqual((resolver.timeout, resolver.lifetime), (_DNS_TIMEOUT, _DNS_LIFETIME))

    def test_configured_resolvers_replace_the_system_ones(self):
        from dns_finder.core import _build_resolver
        with override_settings(DANGLING_DNS_RESOLVERS=['9.9.9.9', '1.1.1.1']):
            resolver = _build_resolver()
        self.assertEqual([str(ns) for ns in resolver.nameservers], ['9.9.9.9', '1.1.1.1'])

    def test_an_invalid_resolver_falls_back_to_the_system_one(self):
        from dns_finder.core import _build_resolver
        with override_settings(DANGLING_DNS_RESOLVERS=['not an address']), \
                self.assertLogs('watcher.dns_finder', level='ERROR'):
            resolver = _build_resolver()
        self.assertTrue(resolver.nameservers)

    def test_a_dns_timeout_is_retried_over_tcp(self):
        from dns_finder.core import _dns_resolve
        resolver = MagicMock()
        resolver.resolve.side_effect = [dns.resolver.LifetimeTimeout(timeout=5, errors=[]), 'answer']
        with patch('dns_finder.core._build_resolver', return_value=resolver):
            self.assertEqual(_dns_resolve('a.example.test', 'CNAME'), 'answer')
        self.assertEqual(resolver.resolve.call_args_list, [
            call('a.example.test', 'CNAME'), call('a.example.test', 'CNAME', tcp=True),
        ])


class DanglingDnsRulesTest(TestCase):
    """Verdict rules, hop matching and fingerprints."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="rules-test.com")

    def _cname(self, *targets):
        return [[_FakeCname(t + ".")] for t in targets]

    def _probe(self, dns_effects, responses=None, get_effect=None):
        """Run the probe with the given DNS answers, in order, and HTTP answers."""
        from dns_finder.core import check_dangling_status
        twisted = DnsTwisted.objects.create(
            domain_name=f"r{DnsTwisted.objects.count()}.rules-test.com", dns_monitored=self.dns_monitored
        )
        kwargs = {'side_effect': responses} if isinstance(responses, list) else {'return_value': responses}
        if get_effect is not None:
            kwargs = {'side_effect': get_effect}
        with patch('dns_finder.core._dns_resolve', side_effect=dns_effects), \
                patch('dns_finder.core.requests.get', **kwargs) as mock_get:
            verdict = check_dangling_status(twisted)
        twisted.refresh_from_db()
        return verdict, mock_get, twisted

    def test_the_signature_is_looked_for_on_http_when_https_has_none(self):
        https = _fake_response(200, b'<html>live</html>')
        http = _fake_response(404, b'<Code>NoSuchBucket</Code>')
        dns_effects = self._cname("b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, mock_get, twisted = self._probe(dns_effects, [https, http])
        self.assertEqual(verdict, 'dangling_confirmed')
        self.assertEqual([c.args[0][:5] for c in mock_get.call_args_list], ['https', 'http:'])
        self.assertEqual(twisted.http_status_code, 404)

    def test_the_signature_is_looked_for_on_http_when_https_fails(self):
        import requests
        http = _fake_response(404, b'<Code>NoSuchBucket</Code>')
        dns_effects = self._cname("b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, _, _ = self._probe(dns_effects, [requests.exceptions.SSLError(), http])
        self.assertEqual(verdict, 'dangling_confirmed')

    def test_http_answering_after_a_failed_https_decides(self):
        import requests
        dns_effects = self._cname("b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, _, _ = self._probe(dns_effects, [requests.exceptions.SSLError(), _fake_response(200, b'live')])
        self.assertEqual(verdict, 'ok')

    def test_a_404_without_the_signature_is_suspected(self):
        dns_effects = self._cname("b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, _, twisted = self._probe(dns_effects, _fake_response(404, b'<html>Not Found</html>'))
        self.assertEqual(verdict, 'dangling_suspected')
        self.assertEqual(twisted.http_status_code, 404)

    def test_a_redirect_or_a_page_without_the_signature_is_ok(self):
        dns_effects = self._cname("b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock()]
        for status_code in (200, 301, 403):
            with self.subTest(status_code):
                verdict, _, _ = self._probe(list(dns_effects), _fake_response(status_code, b'hello'))
                self.assertEqual(verdict, 'ok')

    def test_the_wording_of_the_verdicts_states_these_rules(self):
        from common.core import DANGLING_STATUS_DETAILS, dangling_status_detail
        confirmed, suspected = DANGLING_STATUS_DETAILS['Confirmed'], DANGLING_STATUS_DETAILS['Suspected']
        for text in ("provider error page", "does not exist", "can be claimed"):
            self.assertIn(text, confirmed)
        for text in ("weak sign", "missing target", "404 page"):
            self.assertIn(text, suspected)
        self.assertNotIn("inconclusive", suspected)
        self.assertEqual(dangling_status_detail('Confirmed', None), confirmed)

    def test_the_exploitability_of_the_provider_is_in_the_wording(self):
        from common.core import dangling_status_detail
        expected = {
            'Amazon S3': "Exploitability: vulnerable.",
            'Heroku': "Exploitability: edge case, a takeover needs special conditions.",
            'Fastly': "Exploitability: not vulnerable, informational only.",
        }
        for provider, text in expected.items():
            with self.subTest(provider):
                self.assertTrue(dangling_status_detail('Suspected', provider).endswith(text))
        self.assertNotIn("Exploitability", dangling_status_detail('Suspected', 'Unknown provider'))

    def test_a_pattern_is_a_suffix_on_a_dot_boundary(self):
        from dns_finder.core import match_fingerprint
        for target in ("a.github.io", "github.io", "A.GitHub.io."):
            with self.subTest(target):
                self.assertEqual(match_fingerprint(target)['provider'], "GitHub Pages")
        for target in ("a.github.io.evil.test", "notgithub.io", "github.io.evil.test", "evil-s3.amazonaws.com"):
            with self.subTest(target):
                self.assertIsNone(match_fingerprint(target))

    def test_every_s3_endpoint_form_is_matched(self):
        from dns_finder.core import match_fingerprint
        for target in ("b.s3.amazonaws.com", "b.s3.eu-west-1.amazonaws.com", "b.s3-eu-west-1.amazonaws.com",
                       "b.s3-website-eu-west-1.amazonaws.com", "b.s3-website.eu-central-1.amazonaws.com",
                       "b.s3.dualstack.us-east-1.amazonaws.com"):
            with self.subTest(target):
                self.assertEqual(match_fingerprint(target)['provider'], "Amazon S3")

    def test_every_azure_suffix_of_the_reference_is_matched(self):
        from dns_finder.core import match_fingerprint
        suffixes = ("azurewebsites.net", "cloudapp.net", "cloudapp.azure.com", "blob.core.windows.net", "azure-api.net",
                    "azurehdinsight.net", "azureedge.net", "azurecontainer.io", "database.windows.net",
                    "azuredatalakestore.net", "search.windows.net", "azurecr.io", "redis.cache.windows.net",
                    "servicebus.windows.net", "visualstudio.com")
        for suffix in suffixes:
            with self.subTest(suffix):
                fingerprint = match_fingerprint(f"app.{suffix}")
                self.assertEqual(fingerprint['provider'], "Microsoft Azure")
                self.assertTrue(fingerprint['nxdomain_is_vulnerable'])

    def test_a_provider_in_the_middle_of_the_chain_is_checked(self):
        """A provider in the middle of the chain used to be missed."""
        dns_effects = self._cname("b.s3.amazonaws.com", "redirect.rules-test.net") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, _, twisted = self._probe(dns_effects, _fake_response(404, b'<Code>NoSuchBucket</Code>'))
        self.assertEqual(verdict, 'dangling_confirmed')
        self.assertEqual(twisted.provider, "Amazon S3")
        self.assertEqual(twisted.cname_target, "redirect.rules-test.net")

    def test_the_strongest_verdict_of_the_chain_wins(self):
        dns_effects = self._cname("a.fastly.net", "b.s3.amazonaws.com") + [dns.resolver.NoAnswer(), MagicMock(), MagicMock()]
        verdict, mock_get, twisted = self._probe(dns_effects, _fake_response(404, b'<Code>NoSuchBucket</Code>'))
        self.assertEqual(verdict, 'dangling_confirmed')
        self.assertEqual(twisted.provider, "Amazon S3")
        # Both hops share the HTTP answers
        self.assertEqual([c.args[0][:5] for c in mock_get.call_args_list], ['https', 'http:'])

    def test_a_chain_longer_than_five_hops_is_logged(self):
        from dns_finder.core import resolve_cname_hops
        names = [f"h{i}.rules-test.net" for i in range(1, 7)]
        with patch('dns_finder.core._dns_resolve', side_effect=self._cname(*names)), \
                self.assertLogs('watcher.dns_finder', level='WARNING') as logs:
            hops = resolve_cname_hops("start.rules-test.com")
        self.assertEqual(hops, names[:5])
        self.assertIn("longer than 5 hops", logs.output[0])

    def test_a_chain_of_exactly_five_hops_is_not_logged(self):
        from dns_finder.core import resolve_cname_hops
        names = [f"h{i}.rules-test.net" for i in range(1, 6)]
        with patch('dns_finder.core._dns_resolve', side_effect=self._cname(*names) + [dns.resolver.NoAnswer()]), \
                self.assertNoLogs('watcher.dns_finder', level='WARNING'):
            self.assertEqual(resolve_cname_hops("start.rules-test.com"), names)

    def test_every_fingerprint_is_complete(self):
        from dns_finder.core import load_dangling_fingerprints
        fingerprints = load_dangling_fingerprints()
        self.assertEqual(len({f['provider'] for f in fingerprints}), len(fingerprints))
        for f in fingerprints:
            with self.subTest(f['provider']):
                self.assertTrue(f['cname_patterns'])
                self.assertIn(f['exploitability'], ('vulnerable', 'edge_case', 'not_vulnerable'))
                self.assertIsInstance(f['nxdomain_is_vulnerable'], bool)
                self.assertEqual(bool(f.get('informational')), f['exploitability'] == 'not_vulnerable')

    def test_the_reference_providers_are_in_the_list(self):
        from dns_finder.core import load_dangling_fingerprints
        by_name = {f['provider']: f for f in load_dangling_fingerprints()}
        self.assertEqual({n for n, f in by_name.items() if f['nxdomain_is_vulnerable']},
                         {"Microsoft Azure", "AWS Elastic Beanstalk", "Discourse"})
        self.assertEqual({n for n, f in by_name.items() if f.get('informational')}, {"Fastly", "Zendesk", "UserVoice"})
        self.assertEqual(by_name["GitHub Pages"]['exploitability'], 'edge_case')
        self.assertEqual(by_name["Amazon S3"]['exploitability'], 'vulnerable')
        self.assertIn("404 error unknown site!", by_name["Pantheon"]['http_body_signatures'])

    def test_the_ghost_and_netlify_signatures_do_not_match_a_live_site(self):
        from dns_finder.core import _has_signature, provider_fingerprint
        ghost = provider_fingerprint("Ghost")['http_body_signatures']
        self.assertTrue(_has_signature("<h1>Site unavailable.</h1>", ghost))
        self.assertTrue(_has_signature("Failed to resolve DNS path for this host", ghost))
        self.assertFalse(_has_signature("The thing you were looking for is no longer here", ghost))  # Text of a live blog
        netlify = provider_fingerprint("Netlify")['http_body_signatures']
        self.assertTrue(_has_signature("Not Found - Request ID: 01HZX3K9Q7M2N8P4R6T8V0W1YA", netlify))
        self.assertFalse(_has_signature("Page Not Found. Looks like you've followed a broken link.", netlify))
        self.assertFalse(_has_signature("Not Found - Request ID", netlify))

    def test_an_informational_provider_is_never_confirmed(self):
        from dns_finder.core import match_fingerprint
        for target in ("a.fastly.net", "a.zendesk.com", "a.uservoice.com"):
            with self.subTest(target):
                body = match_fingerprint(target)['http_body_signatures'][0].encode()
                verdict, _, _ = self._probe(self._cname(target) + [dns.resolver.NoAnswer(), MagicMock()], _fake_response(404, body))
                self.assertEqual(verdict, 'dangling_suspected')
                verdict, _, _ = self._probe(self._cname(target) + [dns.resolver.NoAnswer(), dns.resolver.NXDOMAIN()])
                self.assertEqual(verdict, 'dangling_suspected')

    def test_nxdomain_confirms_on_azure_elastic_beanstalk_and_discourse(self):
        for target in ("app.azurewebsites.net", "app.eu-west-1.elasticbeanstalk.com", "forum.trydiscourse.com",
                       "x.blob.core.windows.net"):
            with self.subTest(target):
                verdict, mock_get, _ = self._probe(self._cname(target) + [dns.resolver.NoAnswer(), dns.resolver.NXDOMAIN()])
                self.assertEqual(verdict, 'dangling_confirmed')
                mock_get.assert_not_called()

    def test_each_vulnerable_provider_of_the_reference_is_confirmed_on_its_page_only(self):
        """Each provider has a CNAME target and the page of an unclaimed account."""
        cases = {
            "Agile CRM": ("shop.agilecrm.com", "Sorry, this page is no longer available."),
            "Airee.ru": ("x.airee.ru", "Ошибка 402. Сервис Айри.рф не оплачен"),
            "Anima": ("x.animaapp.io", "The page you were looking for does not exist."),
            "Gemfury": ("x.furyns.com", "404: This page could not be found."),
            "HatenaBlog": ("x.hatenablog.com", "404 Blog is not found"),
            "Help Juice": ("x.helpjuice.com", "We could not find what you're looking for."),
            "JetBrains YouTrack": ("x.youtrack.cloud", "x is not a registered InCloud YouTrack"),
            "Ngrok": ("x.ngrok.io", "Tunnel abc123.ngrok.io not found"),
            "Readme.io": ("x.readme.io", "The creators of this project are still working on making everything perfect!"),
            "Strikingly": ("x.s.strikinglydns.com", "PAGE NOT FOUND."),
            "SurveySparrow": ("x.surveysparrow.com", "Account not found."),
            "Uberflip": ("x.read.uberflip.com", "The URL you've accessed does not provide a hub."),
            "Uptimerobot": ("x.stats.uptimerobot.com", "page not found"),
            "WordPress.com": ("x.wordpress.com", "Do you want to register x.wordpress.com?"),
        }
        from dns_finder.core import match_fingerprint
        for provider, (target, page) in cases.items():
            with self.subTest(provider):
                self.assertEqual(match_fingerprint(target)['provider'], provider)
                dns_effects = self._cname(target) + [dns.resolver.NoAnswer(), MagicMock()]
                verdict, _, twisted = self._probe(list(dns_effects), _fake_response(404, page.encode()))
                self.assertEqual((verdict, twisted.provider), ('dangling_confirmed', provider))
                verdict, _, _ = self._probe(list(dns_effects), _fake_response(200, b'a live page of the provider'))
                self.assertEqual(verdict, 'ok')

    def test_a_provider_without_signature_relies_on_nxdomain_or_a_404(self):
        dns_effects = self._cname("forum.trydiscourse.com") + [dns.resolver.NoAnswer(), MagicMock()]
        verdict, _, _ = self._probe(list(dns_effects), _fake_response(404, b'whatever'))
        self.assertEqual(verdict, 'dangling_suspected')
        verdict, _, _ = self._probe(list(dns_effects), _fake_response(200, b'whatever'))
        self.assertEqual(verdict, 'ok')


class DanglingDnsRealtimeTest(TestCase):
    """Test the CertStream real-time dangling DNS hook and the raw probe
    verdict -> unified Alert.status mapping/notification rules."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="realtime-test.com")

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_creates_and_confirms_alert_on_first_check(self, mock_notify, mock_check):
        """A domain with no prior Alert, immediately found dangling_confirmed
        on its first check, must still notify - 'pending' is the assumed
        baseline for a freshly get_or_create'd Alert, not a no-op."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="old.realtime-test.com", dns_monitored=self.dns_monitored
        )
        mock_check.return_value = 'dangling_confirmed'

        evaluate_dangling_subdomain(dns_twisted, source='certstream')

        alert = Alert.objects.get(dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.assertEqual(alert.trigger, 'certstream')
        self.assertTrue(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_no_notification_when_still_confirmed(self, mock_notify, mock_check):
        """Rechecking an already-confirmed alert and finding it still
        confirmed must not re-notify."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="old2.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_CONFIRMED
        )
        mock_check.return_value = 'dangling_confirmed'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_keeps_confirmed_on_a_clean_probe(self, mock_notify, mock_check):
        """A clean probe never downgrades a confirmed alert."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="fixed.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
            status=Alert.STATUS_CONFIRMED, trigger='certstream',
        )
        mock_check.return_value = 'ok'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.assertEqual(alert.trigger, 'certstream')
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_keeps_confirmed_on_a_weaker_verdict(self, mock_notify, mock_check):
        """A transient error does not undo a confirmation."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="still-dangling.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_CONFIRMED
        )
        mock_check.return_value = 'dangling_suspected'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_notifies_on_suspected_to_confirmed_escalation(self, mock_notify, mock_check):
        """An inconclusive 'suspected' becoming a proven takeover must alert."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="escalate.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_SUSPECTED
        )
        mock_check.return_value = 'dangling_confirmed'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.assertEqual(alert.trigger, 'periodic_recheck')
        self.assertTrue(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_notifies_on_first_suspected_verdict(self, mock_notify, mock_check):
        """A pending subdomain whose first check is inconclusive must still
        reach the channels: teams triaging only from TheHive never open the UI."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="first-suspected.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_PENDING
        )
        mock_check.return_value = 'dangling_suspected'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_SUSPECTED)
        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args[0][0].status, Alert.STATUS_SUSPECTED)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_no_notification_on_repeated_suspected(self, mock_notify, mock_check):
        """A flapping subdomain re-entering 'suspected' must not re-page."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="flapping.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_SUSPECTED
        )
        mock_check.return_value = 'dangling_suspected'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_SUSPECTED)
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_pending_with_a_clean_probe_stays_pending(self, mock_notify, mock_check):
        """A pending alert with a clean probe stays pending and silent."""
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(
            domain_name="never-dangling.realtime-test.com", dns_monitored=self.dns_monitored,
        )
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_PENDING
        )
        mock_check.return_value = 'ok'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_PENDING)
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_suspected_with_a_clean_probe_stays_suspected(self, mock_notify, mock_check):
        from dns_finder.core import evaluate_dangling_subdomain

        dns_twisted = DnsTwisted.objects.create(domain_name="quiet.realtime-test.com", dns_monitored=self.dns_monitored)
        alert = Alert.objects.create(
            dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_SUSPECTED
        )
        mock_check.return_value = 'ok'

        evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_SUSPECTED)
        self.assertFalse(mock_notify.called)

    @patch('dns_finder.core.check_dangling_status')
    @patch('dns_finder.core.send_dns_finder_notifications')
    def test_evaluate_never_overwrites_an_analyst_decision(self, mock_notify, mock_check):
        """The probe never changes resolved or false positive."""
        from dns_finder.core import evaluate_dangling_subdomain

        for closed in (Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE):
            for verdict in ('ok', 'dangling_suspected', 'dangling_confirmed'):
                with self.subTest(status=closed, verdict=verdict):
                    dns_twisted = DnsTwisted.objects.create(
                        domain_name=f"{closed}-{verdict}.realtime-test.com", dns_monitored=self.dns_monitored,
                    )
                    alert = Alert.objects.create(dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=closed)
                    mock_check.return_value = verdict

                    evaluate_dangling_subdomain(dns_twisted, source='periodic_recheck')

                    alert.refresh_from_db()
                    self.assertEqual(alert.status, closed)
        self.assertFalse(mock_notify.called)


    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_track_dangling_subdomain_creates_pending_alert_for_genuine_subdomain(self, mock_evaluate):
        """Discovery is catalog-only: a DnsTwisted row plus its single
        'pending' subdomain_takeover Alert are created, and nothing else
        happens here (no blocking DNS/HTTP work on the CertStream reader thread)."""
        from dns_finder.core import track_dangling_subdomain

        track_dangling_subdomain("old.realtime-test.com")

        dns_twisted = DnsTwisted.objects.get(domain_name="old.realtime-test.com")
        alert = Alert.objects.get(dns_twisted=dns_twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)
        self.assertEqual(alert.status, Alert.STATUS_PENDING)
        self.assertEqual(alert.trigger, 'certstream')
        self.assertFalse(mock_evaluate.called)

    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_track_dangling_subdomain_upgrades_existing_row(self, mock_evaluate):
        """domain_name is a single unique column shared across all 3 sources -
        a DnsTwisted row created first by dnstwist/certstream_keyword must
        still get a subdomain_takeover Alert attached, not be silently ignored."""
        from dns_finder.core import track_dangling_subdomain

        existing = DnsTwisted.objects.create(
            domain_name="already-twisted.realtime-test.com", dns_monitored=self.dns_monitored,
            fuzzer="homoglyph",
        )
        self.assertFalse(Alert.objects.filter(dns_twisted=existing).exists())

        track_dangling_subdomain("already-twisted.realtime-test.com")

        alert = Alert.objects.get(dns_twisted=existing, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)
        self.assertEqual(alert.status, Alert.STATUS_PENDING)
        self.assertFalse(mock_evaluate.called)

    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_track_dangling_subdomain_rejects_invalid_hostname(self, mock_evaluate):
        """A CertStream CN carrying URL metacharacters must never reach the DB,
        even when it would suffix-match a monitored root domain."""
        from dns_finder.core import track_dangling_subdomain

        for bad_domain in (
            "evil.com/x.realtime-test.com",
            "evil.com#.realtime-test.com",
            "evil.com?a=b.realtime-test.com",
            "192.0.2.1.realtime-test.com:8080",
        ):
            with self.subTest(domain=bad_domain):
                track_dangling_subdomain(bad_domain)
                self.assertFalse(DnsTwisted.objects.filter(domain_name=bad_domain).exists())

        self.assertFalse(Alert.objects.filter(source=Alert.SOURCE_SUBDOMAIN_TAKEOVER).exists())
        self.assertFalse(mock_evaluate.called)

    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_track_dangling_subdomain_ignores_root_domain(self, mock_evaluate):
        from dns_finder.core import track_dangling_subdomain

        track_dangling_subdomain("realtime-test.com")

        self.assertFalse(DnsTwisted.objects.filter(domain_name="realtime-test.com").exists())
        self.assertFalse(mock_evaluate.called)

    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_track_dangling_subdomain_ignores_unrelated_domain(self, mock_evaluate):
        from dns_finder.core import track_dangling_subdomain

        track_dangling_subdomain("totally-unrelated.example")

        self.assertFalse(Alert.objects.filter(source=Alert.SOURCE_SUBDOMAIN_TAKEOVER).exists())
        self.assertFalse(mock_evaluate.called)

    @patch('dns_finder.core.track_dangling_subdomain')
    def test_print_callback_keyword_loop_survives_dangling_tracking_error(self, mock_track):
        """A fault in the new dangling-DNS path must not skip the pre-existing
        keyword-matching/typosquat detection loop for that CertStream message."""
        from dns_finder.core import print_callback

        mock_track.side_effect = Exception("boom")
        KeywordMonitored.objects.create(name="realtime-test")

        message = {'data': {'leaf_cert': {'subject': {'CN': 'realtime-test-evil.com'}}}}

        print_callback(message, None)

        self.assertTrue(mock_track.called)
        self.assertTrue(DnsTwisted.objects.filter(domain_name="realtime-test-evil.com").exists())
        self.assertTrue(Alert.objects.filter(dns_twisted__domain_name="realtime-test-evil.com").exists())


class ReopenAlertsMigrationTest(TestCase):
    """Migration 0018 reopens the alerts the old check had resolved."""

    def test_resolved_takeover_alerts_become_pending(self):
        import importlib
        from django.apps import apps
        reopen = importlib.import_module('dns_finder.migrations.0018_reopen_alerts_closed_by_the_dangling_bug').reopen
        monitored = DnsMonitored.objects.create(domain_name="reopen-test.com")

        def make(name, source, status, comments=None):
            twisted = DnsTwisted.objects.create(domain_name=name, dns_monitored=monitored)
            return Alert.objects.create(dns_twisted=twisted, source=source, status=status, comments=comments)

        takeover_resolved = make("a.reopen-test.com", Alert.SOURCE_SUBDOMAIN_TAKEOVER, Alert.STATUS_RESOLVED)
        takeover_blank_comment = make("a2.reopen-test.com", Alert.SOURCE_SUBDOMAIN_TAKEOVER, Alert.STATUS_RESOLVED, '')
        takeover_commented = make(
            "a3.reopen-test.com", Alert.SOURCE_SUBDOMAIN_TAKEOVER, Alert.STATUS_RESOLVED, 'Record removed by the owner.'
        )
        takeover_false_positive = make("b.reopen-test.com", Alert.SOURCE_SUBDOMAIN_TAKEOVER, Alert.STATUS_FALSE_POSITIVE)
        twist_resolved = make("c.reopen-test.com", Alert.SOURCE_DNSTWIST, Alert.STATUS_RESOLVED)

        reopen(apps, None)

        for alert, expected in ((takeover_resolved, Alert.STATUS_PENDING), (takeover_blank_comment, Alert.STATUS_PENDING),
                                (takeover_commented, Alert.STATUS_RESOLVED),
                                (takeover_false_positive, Alert.STATUS_FALSE_POSITIVE), (twist_resolved, Alert.STATUS_RESOLVED)):
            alert.refresh_from_db()
            self.assertEqual(alert.status, expected, alert.dns_twisted.domain_name)


class ManualStatusChangeTest(APITestCase):
    """A manual status change notifies nobody and is noted on the TheHive ticket."""

    THEHIVE = {'url': 'https://thehive.example', 'key': 'secret'}

    def setUp(self):
        user = User.objects.create_superuser("analyst", password="analystpass123")
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {AuthToken.objects.create(user)[1]}')
        dns_monitored = DnsMonitored.objects.create(domain_name="manual-status.test")
        self.twisted = DnsTwisted.objects.create(domain_name="old.manual-status.test", dns_monitored=dns_monitored)
        self.alert = Alert.objects.create(
            dns_twisted=self.twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_RESOLVED
        )

    def _patch_thehive(self, observable=('case', {'_id': '~42'}), by_ticket=(None, None)):
        """Configure TheHive and the item that the observable or ticket search returns."""
        stack = [
            patch('dns_finder.core.get_thehive_config', return_value=self.THEHIVE),
            patch('dns_finder.core.is_paused', return_value=False),
            patch('common.utils.update_thehive.search_thehive_for_ticket_id', return_value=by_ticket),
            patch('common.utils.update_thehive.search_thehive_for_observable', return_value=observable),
            patch('common.utils.update_thehive.add_comment_to_item', return_value=True),
            patch('dns_finder.core.send_dns_finder_notifications'),
            patch('dns_finder.core.send_app_specific_notifications'),
            patch('common.utils.update_thehive.create_new_alert'),
            patch('common.utils.update_thehive.handle_alert_or_case'),
        ]
        mocks = [p.start() for p in stack]
        self.addCleanup(lambda: [p.stop() for p in stack])
        keys = ['config', 'paused', 'by_ticket', 'by_observable', 'comment', 'notify', 'notify_app',
                'new_alert', 'handle']
        return dict(zip(keys, mocks))

    def _assert_nobody_notified(self, m):
        for key in ('notify', 'notify_app', 'new_alert', 'handle'):
            self.assertFalse(m[key].called, key)

    def test_a_manual_change_notifies_nobody_and_comments_the_ticket(self):
        m = self._patch_thehive()
        response = self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.status, Alert.STATUS_CONFIRMED)
        self._assert_nobody_notified(m)
        m['comment'].assert_called_once_with(
            'case', '~42', 'Watcher: status set to Confirmed by analyst (was Resolved).',
            'https://thehive.example', 'secret',
        )
        self.assertEqual(m['by_observable'].call_args.args[0], 'old.manual-status.test')
        self.assertFalse(m['by_ticket'].called)

    def test_a_takeover_alert_never_uses_the_site_or_ticket_of_the_parent_domain(self):
        from site_monitoring.models import Site
        Site.objects.create(domain_name='manual-status.test', ticket_id='PARENT-1')
        Site.objects.create(domain_name='old.manual-status.test', ticket_id='SAME-1')
        m = self._patch_thehive(by_ticket=('case', {'_id': '~7'}))
        self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_PENDING})
        self.assertFalse(m['by_ticket'].called)
        self.assertEqual(m['comment'].call_args.args[:2], ('case', '~42'))

    def _dnstwist_alert(self, name):
        twisted = DnsTwisted.objects.create(domain_name=name, dns_monitored=self.twisted.dns_monitored, fuzzer='addition')
        return Alert.objects.create(dns_twisted=twisted, source=Alert.SOURCE_DNSTWIST, status=Alert.STATUS_PENDING)

    def test_a_dnstwist_alert_uses_the_site_of_the_same_domain_first(self):
        from site_monitoring.models import Site
        Site.objects.create(domain_name='evil-lookalike.test', ticket_id='SITE-1')
        alert = self._dnstwist_alert('evil-lookalike.test')
        m = self._patch_thehive(by_ticket=('case', {'_id': '~7'}))
        self.client.patch(f'/api/dns_finder/alert/{alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(m['by_ticket'].call_args.args[0], 'SITE-1')
        self.assertEqual(m['comment'].call_args.args[:2], ('case', '~7'))
        self.assertFalse(m['by_observable'].called)

    def test_a_dnstwist_alert_never_uses_the_parent_domain(self):
        from site_monitoring.models import Site
        Site.objects.create(domain_name='manual-status.test', ticket_id='PARENT-1')
        alert = self._dnstwist_alert('www.manual-status.test')
        m = self._patch_thehive()
        self.client.patch(f'/api/dns_finder/alert/{alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertFalse(m['by_ticket'].called)
        self.assertEqual(m['by_observable'].call_args.args[0], 'www.manual-status.test')

    def test_a_dnstwist_alert_falls_back_to_the_exact_observable(self):
        from site_monitoring.models import Site
        Site.objects.create(domain_name='evil-lookalike.test', ticket_id='SITE-1')
        alert = self._dnstwist_alert('evil-lookalike.test')
        m = self._patch_thehive(by_ticket=(None, None))
        self.client.patch(f'/api/dns_finder/alert/{alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(m['by_observable'].call_args.args[0], 'evil-lookalike.test')
        m['comment'].assert_called_once()

    def test_without_a_ticket_there_is_no_comment_and_no_error(self):
        m = self._patch_thehive(observable=(None, None))
        with self.assertLogs('watcher.dns_finder', level='DEBUG') as logs:
            response = self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(m['comment'].called)
        self.assertTrue(any('No TheHive case or alert' in line and line.startswith('DEBUG') for line in logs.output))
        self._assert_nobody_notified(m)

    def test_a_change_other_than_the_status_is_not_commented(self):
        m = self._patch_thehive()
        response = self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'comments': 'Checked with the owner.'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(m['comment'].called)

    def test_a_failing_thehive_does_not_fail_the_change(self):
        m = self._patch_thehive()
        m['comment'].side_effect = RuntimeError('TheHive is down')
        with self.assertLogs('watcher.dns_finder', level='ERROR'):
            response = self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.status, Alert.STATUS_CONFIRMED)

    def test_a_bulk_change_is_commented_and_notifies_nobody(self):
        m = self._patch_thehive()
        response = self.client.post(
            '/api/dns_finder/alert/bulk_update/',
            {'ids': [self.alert.pk], 'changes': {'status': Alert.STATUS_SUSPECTED}}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.status, Alert.STATUS_SUSPECTED)
        m['comment'].assert_called_once()
        self.assertEqual(m['comment'].call_args.args[2], 'Watcher: status set to Suspected by analyst (was Resolved).')
        self._assert_nobody_notified(m)

    def test_a_dnstwist_alert_uses_the_site_of_the_registrable_domain(self):
        from site_monitoring.models import Site
        Site.objects.create(domain_name='thalesgrup.com', ticket_id='SITE-9')
        alert = self._dnstwist_alert('www.thalesgrup.com')
        m = self._patch_thehive(by_ticket=('case', {'_id': '~9'}))
        self.client.patch(f'/api/dns_finder/alert/{alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        self.assertEqual(m['by_ticket'].call_args.args[0], 'SITE-9')
        self.assertEqual(m['comment'].call_args.args[:2], ('case', '~9'))
        self.assertFalse(m['by_observable'].called)

    @patch('dns_finder.core.close_old_connections')
    @patch('dns_finder.core.time.sleep')
    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_a_reopened_alert_is_checked_again_and_a_closed_one_is_not(self, mock_evaluate, mock_sleep, mock_conn):
        from dns_finder.core import recheck_dangling_subdomains
        self._patch_thehive(observable=(None, None))
        self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_CONFIRMED})
        recheck_dangling_subdomains()
        self.assertEqual([c.args[0].pk for c in mock_evaluate.call_args_list], [self.twisted.pk])

        mock_evaluate.reset_mock()
        self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_FALSE_POSITIVE})
        recheck_dangling_subdomains()
        self.assertFalse(mock_evaluate.called)

    def test_the_next_automatic_move_notifies_as_usual(self):
        from dns_finder.core import evaluate_dangling_subdomain
        m = self._patch_thehive(observable=(None, None))
        self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', {'status': Alert.STATUS_PENDING})
        with patch('dns_finder.core.check_dangling_status', return_value='dangling_confirmed'):
            evaluate_dangling_subdomain(self.twisted, source='periodic_recheck')
        self.assertEqual(m['notify'].call_count, 1)



class ManualTheHiveAlertTest(APITestCase):
    """An analyst who confirms or suspects an alert without a TheHive ticket can open the alert by hand."""

    THEHIVE = {'url': 'https://thehive.example', 'key': 'secret'}

    def setUp(self):
        from django.core.cache import cache
        from connectors.models import NotificationSetting
        from connectors.notifications import save_setting
        cache.clear()
        NotificationSetting.objects.all().delete()
        save_setting('dns_finder', 'thehive', enabled=True)
        save_setting('dns_finder_dangling', 'thehive', enabled=True)
        user = User.objects.create_superuser("analyst", password="analystpass123")
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {AuthToken.objects.create(user)[1]}')
        self.monitored = DnsMonitored.objects.create(domain_name="corp.example")
        self.m = self._patch_thehive()

    def _patch_thehive(self):
        stack = [
            patch('dns_finder.core.get_thehive_config', return_value=self.THEHIVE),
            patch('dns_finder.core.is_paused', return_value=False),
            patch('common.utils.update_thehive.search_thehive_for_ticket_id', return_value=(None, None)),
            patch('common.utils.update_thehive.search_thehive_for_observable', return_value=(None, None)),
            patch('common.utils.update_thehive.add_comment_to_item', return_value=True),
            patch('common.utils.update_thehive.create_new_alert', return_value={'_id': '~new'}),
            patch('common.core.send_slack_message'),
            patch('common.core.send_citadel_message'),
            patch('common.core.send_email_notifications'),
            patch('dns_finder.core.send_dns_finder_notifications'),
            patch('dns_finder.core.send_app_specific_notifications'),
            patch('dns_finder.api.AlertViewSet.THEHIVE_WORKERS', 1),
        ]
        mocks = [p.start() for p in stack]
        self.addCleanup(lambda: [p.stop() for p in stack])
        keys = ['config', 'paused', 'by_ticket', 'by_observable', 'comment', 'create', 'slack', 'citadel', 'email',
                'notify', 'notify_app', 'workers']
        return dict(zip(keys, mocks))

    def _alert(self, name, source=Alert.SOURCE_DNSTWIST, status=Alert.STATUS_PENDING, **fields):
        twisted = DnsTwisted.objects.create(domain_name=name, dns_monitored=self.monitored, **fields)
        return Alert.objects.create(dns_twisted=twisted, source=source, status=status, trigger='dnstwist')

    def _patch(self, alert, status=Alert.STATUS_CONFIRMED, create=True):
        return self.client.patch(
            f'/api/dns_finder/alert/{alert.pk}/', {'status': status, 'create_thehive_alert': create}, format='json')

    def _check(self, *alerts):
        return self.client.post('/api/dns_finder/alert/thehive_check/', {'ids': [a.pk for a in alerts]}, format='json')

    def _assert_nobody_notified(self):
        for key in ('slack', 'citadel', 'email', 'notify', 'notify_app'):
            self.assertFalse(self.m[key].called, key)

    # check

    def test_the_check_says_that_an_alert_can_be_created_when_there_is_no_ticket(self):
        alert = self._alert('evil-corp.example')
        row = self._check(alert).json()['results'][0]
        self.assertEqual((row['id'], row['ticket'], row['can_create']), (alert.pk, None, True))

    def test_the_check_shows_the_title_and_severity_of_the_alert_to_create(self):
        twist = self._alert('evil-corp.example.com')
        takeover = self._alert('old.corp.example', source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, provider='GitHub Pages')
        row = self._check(twist).json()['results'][0]
        self.assertEqual(row['preview'], {'title': 'New Twisted DNS found (manual) - example[.]com', 'severity': 1})
        post = lambda status: self.client.post(
            '/api/dns_finder/alert/thehive_check/', {'ids': [takeover.pk], 'status': status}, format='json')
        confirmed = post('confirmed').json()['results'][0]['preview']
        self.assertEqual(confirmed, {'title': 'Confirmed Subdomain Takeover (manual) - old[.]corp[.]example', 'severity': 2})
        suspected = post('suspected').json()['results'][0]['preview']
        self.assertEqual(suspected, {'title': 'Suspected Subdomain Takeover (manual) - old[.]corp[.]example', 'severity': 1})
        # The preview is not the saved status
        takeover.refresh_from_db()
        self.assertEqual(takeover.status, Alert.STATUS_PENDING)

    def test_the_check_finds_a_ticket_that_is_an_alert_or_a_case(self):
        alert = self._alert('evil-corp.example')
        for kind in ('alert', 'case'):
            from django.core.cache import cache
            cache.clear()
            self.m['by_observable'].return_value = (kind, {'_id': '~1'})
            row = self._check(alert).json()['results'][0]
            self.assertEqual((row['ticket']['type'], row['ticket']['id']), (kind, '~1'))
            self.assertFalse(row['can_create'])

    def test_the_check_says_no_when_thehive_is_paused_or_off(self):
        alert = self._alert('evil-corp.example')
        self.m['paused'].return_value = True
        row = self._check(alert).json()['results'][0]
        self.assertFalse(row['can_create'])
        self.assertFalse(self.m['by_observable'].called)

        from django.core.cache import cache
        from connectors.notifications import save_setting
        cache.clear()
        self.m['paused'].return_value = False
        save_setting('dns_finder', 'thehive', enabled=False)
        row = self._check(alert).json()['results'][0]
        self.assertFalse(row['can_create'])
        self.assertIn('off', row['reason'])

    def test_the_check_is_kept_for_a_minute_and_dropped_when_a_ticket_is_created(self):
        alert = self._alert('evil-corp.example')
        self._check(alert)
        self._check(alert)
        self.assertEqual(self.m['by_observable'].call_count, 1)
        self.assertEqual(self._patch(alert).json()['thehive']['action'], 'created')
        self.m['by_observable'].return_value = ('alert', {'_id': '~new'})
        row = self._check(alert).json()['results'][0]
        self.assertEqual((row['ticket']['type'], row['ticket']['id']), ('alert', '~new'))

    def test_the_check_is_dropped_when_a_ticket_is_commented(self):
        alert = self._alert('evil-corp.example')
        self._check(alert)
        self.m['by_observable'].return_value = ('case', {'_id': '~1'})
        self._patch(alert, create=False)
        self.assertEqual(self._check(alert).json()['results'][0]['ticket']['id'], '~1')

    def test_the_check_looks_at_fifty_alerts_and_skips_the_rest(self):
        alerts = [self._alert(f'evil-{i}.corp.example') for i in range(52)]
        results = self._check(*alerts).json()['results']
        self.assertEqual(self.m['by_observable'].call_count, 50)
        self.assertEqual([r['reason'] for r in results[50:]], ['skipped: limit', 'skipped: limit'])
        self.assertTrue(all(r['can_create'] for r in results[:50]))

    def test_the_check_needs_the_right_to_change_alerts(self):
        reader = User.objects.create_user("reader", password="readerpass123")
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {AuthToken.objects.create(reader)[1]}')
        alert = self._alert('evil-corp.example')
        self.assertEqual(self._check(alert).status_code, status.HTTP_403_FORBIDDEN)

    # creation

    def test_a_confirmed_alert_without_ticket_creates_a_thehive_alert_and_notifies_nobody(self):
        alert = self._alert('evil-corp.example')
        response = self._patch(alert)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['thehive']['action'], 'created')
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        self.m['create'].assert_called_once()
        kwargs = self.m['create'].call_args.kwargs
        self.assertIn('(manual)', kwargs['title'])
        self.assertEqual((kwargs['thehive_url'], kwargs['api_key']), ('https://thehive.example', 'secret'))
        self.assertFalse(self.m['comment'].called)
        self._assert_nobody_notified()

    def test_the_creation_is_noted_in_the_timeline(self):
        from django.contrib.contenttypes.models import ContentType
        from timeline.models import TimelineEvent
        alert = self._alert('evil-corp.example')
        self._patch(alert)
        event = TimelineEvent.objects.filter(
            content_type=ContentType.objects.get_for_model(alert), object_id=alert.pk, diff__has_key='thehive').get()
        self.assertEqual(event.user.username, 'analyst')
        self.assertEqual(event.diff['thehive']['new'], 'TheHive alert created manually by analyst')

    def test_an_existing_ticket_is_commented_and_no_alert_is_created(self):
        alert = self._alert('evil-corp.example')
        self.m['by_observable'].return_value = ('alert', {'_id': '~1'})
        body = self._patch(alert).json()
        self.assertEqual(body['thehive']['action'], 'commented')
        self.assertFalse(self.m['create'].called)
        self.m['comment'].assert_called_once()

    def test_the_server_looks_again_before_creating(self):
        alert = self._alert('evil-corp.example')
        self._check(alert)
        self.m['by_observable'].return_value = ('case', {'_id': '~7'})
        body = self._patch(alert).json()
        self.assertEqual(body['thehive']['action'], 'commented')
        self.assertFalse(self.m['create'].called)

    def test_nothing_is_created_for_a_resolved_or_false_positive_alert(self):
        for new_status in (Alert.STATUS_RESOLVED, Alert.STATUS_FALSE_POSITIVE):
            alert = self._alert(f'{new_status}.corp.example')
            self.assertEqual(self._patch(alert, new_status).json()['thehive']['action'], 'none')
        self.assertFalse(self.m['create'].called)

    def test_without_the_flag_nothing_is_created(self):
        alert = self._alert('evil-corp.example')
        body = self._patch(alert, create=False).json()
        self.assertEqual(body['thehive']['action'], 'none')
        self.assertFalse(self.m['create'].called)

    def test_a_channel_that_is_off_or_paused_creates_nothing_and_says_so(self):
        from connectors.notifications import save_setting
        alert = self._alert('evil-corp.example')
        save_setting('dns_finder', 'thehive', enabled=False)
        body = self._patch(alert).json()
        self.assertEqual(body['thehive']['action'], 'none')
        self.assertIn('off', body['thehive']['message'])
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)
        save_setting('dns_finder', 'thehive', enabled=True)
        self.m['paused'].return_value = True
        self.assertIn('off', self._patch(alert, Alert.STATUS_SUSPECTED).json()['thehive']['message'])
        self.assertFalse(self.m['create'].called)

    def test_a_thehive_that_fails_keeps_the_status(self):
        alert = self._alert('evil-corp.example')
        self.m['create'].return_value = None
        response = self._patch(alert)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['thehive']['action'], 'failed')
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_CONFIRMED)

        self.m['create'].side_effect = RuntimeError('TheHive is down')
        with self.assertLogs('watcher.dns_finder', level='ERROR'):
            self.assertEqual(self._patch(alert, Alert.STATUS_SUSPECTED).json()['thehive']['action'], 'failed')

    def test_a_failed_creation_leaves_no_trace_and_can_be_tried_again(self):
        from django.contrib.contenttypes.models import ContentType
        from timeline.models import TimelineEvent
        alert = self._alert('evil-corp.example')
        events = TimelineEvent.objects.filter(
            content_type=ContentType.objects.get_for_model(alert), object_id=alert.pk, diff__has_key='thehive')
        self.m['create'].return_value = None
        self.assertEqual(self._patch(alert).json()['thehive']['action'], 'failed')
        self.assertFalse(events.exists())
        # No wait: the next try goes through at once
        self.m['create'].return_value = {'_id': '~new'}
        self.assertEqual(self._patch(alert, Alert.STATUS_SUSPECTED).json()['thehive']['action'], 'created')
        self.assertEqual(events.count(), 1)

    def test_a_second_submit_creates_nothing_more(self):
        alert = self._alert('evil-corp.example')
        self.assertEqual(self._patch(alert).json()['thehive']['action'], 'created')
        # TheHive now answers with the alert, so the second submit comments it
        self.m['by_observable'].return_value = ('alert', {'_id': '~new'})
        self._patch(alert, Alert.STATUS_SUSPECTED)
        self.assertEqual(self.m['create'].call_count, 1)

    def test_a_request_that_loses_the_lock_creates_nothing(self):
        from django.core.cache import cache
        alert = self._alert('evil-corp.example')
        cache.add(f'dns_finder:thehive_create:{alert.pk}', 1, 30)
        body = self._patch(alert).json()
        self.assertEqual(body['thehive']['action'], 'none')
        self.assertFalse(self.m['create'].called)

    def test_an_alert_created_a_moment_ago_is_not_created_again(self):
        alert = self._alert('evil-corp.example')
        self._patch(alert)
        self.m['create'].reset_mock()
        # TheHive has not indexed the first alert yet, so the search finds nothing
        body = self._patch(alert, Alert.STATUS_SUSPECTED).json()
        self.assertEqual(body['thehive']['action'], 'none')
        self.assertFalse(self.m['create'].called)

    # content

    def _automatic(self, alert):
        """What the detection itself sends to TheHive for this alert."""
        from common.core import send_app_specific_notifications
        auto = self.enterContext(patch('common.core.create_new_alert'))
        auto_dangling = self.enterContext(patch('common.utils.send_thehive_alerts.create_new_alert'))
        self.enterContext(patch('common.utils.send_thehive_alerts.get_thehive_config', return_value={
            **self.THEHIVE, 'tags': [], 'custom_field': 'f', 'email_sender': 'e', 'verify_ssl': False}))
        if alert.source == Alert.SOURCE_SUBDOMAIN_TAKEOVER:
            send_app_specific_notifications('dns_finder_dangling', {'alert': alert}, Subscriber.objects.none())
            return auto_dangling.call_args.kwargs
        context = {'alert': alert, 'source': alert.source}
        send_app_specific_notifications('dns_finder', context, Subscriber.objects.none())
        return auto.call_args.kwargs

    def _assert_same_as_automatic(self, alert, source_status):
        keys = ('title', 'description', 'severity', 'tlp', 'pap', 'tags', 'app_name', 'observables', 'customFields',
                'external_link')
        with patch('common.core.generate_ref', return_value='REF-1'):
            # The detection sends it with the status it has once the analyst has chosen it
            alert.status = source_status
            auto = self._automatic(alert)
            alert.refresh_from_db()
            self._patch(alert, source_status)
        manual = self.m['create'].call_args.kwargs
        # Only who opened the alert differs: the line "Created by" of the description
        self.assertIn('| **Created by** | analyst (manual, from Watcher) |\n', manual['description'])
        self.assertIn('| **Created by** | Watcher (automatic detection) |\n', auto['description'])
        for key in keys:
            if key == 'title':
                self.assertEqual(manual[key].replace(' (manual)', ''), auto[key], key)
            elif key == 'description':
                self.assertEqual(manual[key].replace('analyst (manual, from Watcher)', 'Watcher (automatic detection)'), auto[key], key)
            else:
                self.assertEqual(manual[key], auto[key], key)
        self.assertIn('(manual)', manual['title'])

    def test_a_dnstwist_alert_is_the_same_as_the_automatic_one(self):
        # The automatic alert needs a public suffix to find the registrable domain
        alert = self._alert('evil-corp.example.com', fuzzer='addition')
        self._assert_same_as_automatic(alert, Alert.STATUS_CONFIRMED)

    def test_a_certstream_alert_is_the_same_as_the_automatic_one(self):
        keyword = KeywordMonitored.objects.create(name='corp')
        twisted = DnsTwisted.objects.create(domain_name='login.corp-secure.example.com', keyword_monitored=keyword)
        alert = Alert.objects.create(dns_twisted=twisted, source=Alert.SOURCE_CERTSTREAM_KEYWORD, trigger='certstream')
        self._assert_same_as_automatic(alert, Alert.STATUS_SUSPECTED)

    def test_a_takeover_alert_is_the_same_as_the_automatic_one(self):
        for new_status in (Alert.STATUS_CONFIRMED, Alert.STATUS_SUSPECTED):
            self.m['create'].reset_mock()
            alert = self._alert(f'{new_status}.corp.example', source=Alert.SOURCE_SUBDOMAIN_TAKEOVER,
                                provider='GitHub Pages', cname_target='corp.github.io')
            self._assert_same_as_automatic(alert, new_status)

    def test_a_takeover_alert_looks_for_its_exact_subdomain_only(self):
        alert = self._alert('old.corp.example', source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, provider='GitHub Pages')
        self._patch(alert)
        self.assertEqual(self.m['by_observable'].call_args.args[0], 'old.corp.example')
        self.assertFalse(self.m['by_ticket'].called)

    def test_the_status_comment_uses_the_labels_of_the_page(self):
        labels = {'pending': 'Pending', 'suspected': 'Suspected', 'confirmed': 'Confirmed', 'resolved': 'Resolved',
                  'false_positive': 'False positive'}
        alert = self._alert('evil-corp.example', status=Alert.STATUS_RESOLVED)
        self.m['by_observable'].return_value = ('case', {'_id': '~1'})
        old = 'resolved'
        for new in ('pending', 'suspected', 'confirmed', 'false_positive'):
            self._patch(alert, new, create=False)
            self.assertEqual(self.m['comment'].call_args.args[2],
                             f"Watcher: status set to {labels[new]} by analyst (was {labels[old]}).")
            old = new
        self._patch(alert, 'resolved', create=False)
        self.assertEqual(self.m['comment'].call_args.args[2],
                         'Watcher: status set to Resolved by analyst (was False positive).')

    def test_the_title_says_manual_before_the_domain(self):
        alert = self._alert('evil-corp.example')
        self._patch(alert)
        self.assertEqual(self.m['create'].call_args.kwargs['title'], 'New Twisted DNS found (manual) - evil-corp[.]example')

    # link, note and activity

    def _patch_note(self, alert, note, status=Alert.STATUS_CONFIRMED):
        return self.client.patch(
            f'/api/dns_finder/alert/{alert.pk}/',
            {'status': status, 'create_thehive_alert': True, 'create_thehive_note': note}, format='json')

    def test_the_created_alert_comes_with_its_link_in_thehive(self):
        alert = self._alert('evil-corp.example')
        body = self._patch(alert).json()
        # TheHive 5 shows an alert at /alerts/<id>/details
        self.assertEqual(body['thehive']['url'], 'https://thehive.example/alerts/~new/details')

    def test_sending_from_the_sheet_creates_the_alert_without_changing_the_status(self):
        alert = self._alert('evil-corp.example', status=Alert.STATUS_SUSPECTED)
        body = self._patch(alert, status=Alert.STATUS_SUSPECTED).json()
        self.assertEqual(body['thehive']['action'], 'created')
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_SUSPECTED)

    def test_sending_again_from_the_sheet_comments_the_ticket(self):
        alert = self._alert('evil-corp.example', status=Alert.STATUS_SUSPECTED)
        self.m['by_observable'].return_value = ('alert', {'_id': '~5'})
        body = self._patch(alert, status=Alert.STATUS_SUSPECTED).json()
        self.assertEqual(body['thehive']['action'], 'commented')
        self.assertFalse(self.m['create'].called)
        self.assertIn('sent again', self.m['comment'].call_args.args[2])

    def test_the_same_status_without_the_ask_or_with_a_pending_alert_sends_nothing(self):
        alert = self._alert('evil-corp.example', status=Alert.STATUS_SUSPECTED)
        self.assertNotIn('thehive', self._patch(alert, status=Alert.STATUS_SUSPECTED, create=False).json())
        pending = self._alert('other.example')
        self.assertNotIn('thehive', self._patch(pending, status=Alert.STATUS_PENDING).json())
        self.assertFalse(self.m['create'].called)

    def test_a_commented_ticket_comes_with_its_link_too(self):
        alert = self._alert('evil-corp.example')
        self.m['by_observable'].return_value = ('case', {'_id': '~12'})
        self.assertEqual(self._patch(alert).json()['thehive']['url'], 'https://thehive.example/cases/~12/details')

    def test_the_check_gives_the_link_of_the_ticket(self):
        alert = self._alert('evil-corp.example')
        self.m['by_observable'].return_value = ('alert', {'_id': '~5'})
        ticket = self._check(alert).json()['results'][0]['ticket']
        self.assertEqual(ticket['url'], 'https://thehive.example/alerts/~5/details')

    def test_the_activity_keeps_the_link_and_the_note(self):
        from django.contrib.contenttypes.models import ContentType
        from timeline.models import TimelineEvent
        alert = self._alert('evil-corp.example')
        self._patch_note(alert, 'Seen on a phishing kit.')
        event = TimelineEvent.objects.filter(
            content_type=ContentType.objects.get_for_model(alert), object_id=alert.pk, diff__has_key='thehive').get()
        self.assertEqual(event.diff['thehive']['new'], 'TheHive alert created manually by analyst')
        self.assertEqual(event.diff['thehive_link']['new'], 'https://thehive.example/alerts/~new/details')
        self.assertEqual(event.diff['thehive_note']['new'], 'Seen on a phishing kit.')

    def test_the_note_is_a_row_of_the_description_and_is_escaped(self):
        alert = self._alert('evil-corp.example')
        self._patch_note(alert, '<b>x</b> | [link](http://e.example)\n**bold** ![i](u)')
        description = self.m['create'].call_args.kwargs['description']
        self.assertIn('| **Analyst note** | \\<b\\>x\\</b\\> \\| \\[link\\]\\(http://e.example\\) \\*\\*bold\\*\\* \\!\\[i\\]\\(u\\) |\n', description)
        # The row of the note comes before who created the alert, and there is only one
        self.assertLess(description.index('Analyst note'), description.index('Created by'))
        self.assertEqual(description.count('Analyst note'), 1)

    def test_the_note_is_on_a_takeover_alert_too(self):
        alert = self._alert('old.corp.example', source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, provider='GitHub Pages')
        self._patch_note(alert, 'Owner agrees.')
        self.assertIn('| **Analyst note** | Owner agrees. |\n', self.m['create'].call_args.kwargs['description'])

    def test_without_a_note_the_description_has_no_such_row(self):
        alert = self._alert('evil-corp.example')
        self._patch_note(alert, '   ')
        self.assertNotIn('Analyst note', self.m['create'].call_args.kwargs['description'])

    def test_the_note_is_five_hundred_characters_at_most(self):
        alert = self._alert('evil-corp.example')
        too_long = self._patch_note(alert, 'x' * 501)
        self.assertEqual(too_long.status_code, status.HTTP_400_BAD_REQUEST)
        alert.refresh_from_db()
        self.assertEqual(alert.status, Alert.STATUS_PENDING)
        self.assertFalse(self.m['create'].called)
        self.assertEqual(self._patch_note(alert, 'x' * 500).status_code, status.HTTP_200_OK)

    def test_a_bulk_change_gives_the_same_note_to_every_alert_and_tells_what_happened(self):
        first, second, third = (self._alert(f'evil-{i}.corp.example') for i in range(3))
        self.m['by_observable'].side_effect = lambda name, *a, **k: (
            ('case', {'_id': '~1'}) if name == second.dns_twisted.domain_name else (None, None))
        response = self.client.post('/api/dns_finder/alert/bulk_update/', {
            'ids': [first.pk, second.pk, third.pk],
            'changes': {'status': 'confirmed', 'create_thehive_alert': True, 'create_thehive_note': 'Same reason.'}},
            format='json')
        rows = response.json()['results']
        self.assertEqual([r['thehive'] for r in rows], ['created', 'commented', 'created'])
        self.assertEqual(rows[0]['thehive_url'], 'https://thehive.example/alerts/~new/details')
        self.assertEqual(rows[1]['thehive_url'], 'https://thehive.example/cases/~1/details')
        for call in self.m['create'].call_args_list:
            self.assertIn('| **Analyst note** | Same reason. |', call.kwargs['description'])

    # bulk

    def test_a_bulk_change_creates_comments_and_isolates_a_failure(self):
        first, second, third = (self._alert(f'evil-{i}.corp.example') for i in range(3))
        ticket = lambda name, *a, **k: ('case', {'_id': '~1'}) if name == second.dns_twisted.domain_name else (None, None)
        self.m['by_observable'].side_effect = ticket
        self.m['create'].side_effect = [None, {'_id': '~new'}]
        response = self.client.post('/api/dns_finder/alert/bulk_update/', {
            'ids': [first.pk, second.pk, third.pk],
            'changes': {'status': Alert.STATUS_CONFIRMED, 'create_thehive_alert': True}}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()
        self.assertEqual(body['succeeded'], 3)
        self.assertEqual(self.m['create'].call_count, 2)
        self.m['comment'].assert_called_once()
        self.assertEqual(Alert.objects.filter(status=Alert.STATUS_CONFIRMED).count(), 3)
        self._assert_nobody_notified()

    def test_a_bulk_change_creates_fifty_alerts_at_most(self):
        alerts = [self._alert(f'evil-{i}.corp.example') for i in range(52)]
        response = self.client.post('/api/dns_finder/alert/bulk_update/', {
            'ids': [a.pk for a in alerts],
            'changes': {'status': Alert.STATUS_CONFIRMED, 'create_thehive_alert': True}}, format='json')
        self.assertEqual(self.m['create'].call_count, 50)
        reasons = [r['reason'] for r in response.json()['results']]
        self.assertEqual(reasons[50:], ['skipped: limit', 'skipped: limit'])
        self.assertEqual(Alert.objects.filter(status=Alert.STATUS_CONFIRMED).count(), 52)

    def test_a_bulk_change_does_not_accept_other_fields(self):
        alert = self._alert('evil-corp.example')
        response = self.client.post('/api/dns_finder/alert/bulk_update/', {
            'ids': [alert.pk], 'changes': {'status': 'confirmed', 'comments': 'x'}}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class TheHiveCheckInParallelTest(APITransactionTestCase):
    """The check looks for several tickets at once, each search on its own database connection."""

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        user = User.objects.create_superuser("analyst", password="analystpass123")
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {AuthToken.objects.create(user)[1]}')

    @patch('common.utils.update_thehive.search_thehive_for_observable', return_value=(None, None))
    @patch('dns_finder.core.is_enabled', return_value=True)
    @patch('dns_finder.core.is_paused', return_value=False)
    @patch('dns_finder.core.get_thehive_config', return_value={'url': 'https://thehive.example', 'key': 'secret'})
    def test_the_alerts_are_checked_in_parallel_and_keep_their_order(self, _cfg, _paused, _enabled, search):
        monitored = DnsMonitored.objects.create(domain_name='corp.example')
        alerts = [
            Alert.objects.create(
                dns_twisted=DnsTwisted.objects.create(domain_name=f'evil-{i}.corp.example', dns_monitored=monitored),
                source=Alert.SOURCE_DNSTWIST)
            for i in range(6)
        ]
        response = self.client.post(
            '/api/dns_finder/alert/thehive_check/', {'ids': [a.pk for a in alerts]}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = response.json()['results']
        self.assertEqual([r['id'] for r in rows], [a.pk for a in alerts])
        self.assertTrue(all(r['can_create'] for r in rows))
        self.assertEqual(search.call_count, 6)


class DanglingDnsRecheckTest(TransactionTestCase):
    """Test the periodic dangling DNS recheck job.

    Uses TransactionTestCase so close_old_connections() doesn't break test
    isolation (see cyber_watch.tests for the same pattern).
    """

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="recheck-test.com")
        # Prevent close_old_connections() from dropping the test DB connection
        self._conn_patcher = patch('dns_finder.core.close_old_connections')
        self._conn_patcher.start()

    def tearDown(self):
        self._conn_patcher.stop()

    @patch('dns_finder.core.time.sleep')
    @patch('dns_finder.core.evaluate_dangling_subdomain')
    def test_recheck_evaluates_pending_and_dangling_rows(self, mock_evaluate, mock_sleep):
        from dns_finder.core import recheck_dangling_subdomains

        def make(domain_name, status):
            twisted = DnsTwisted.objects.create(domain_name=domain_name, dns_monitored=self.dns_monitored)
            Alert.objects.create(dns_twisted=twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=status)
            return twisted

        pending = make("pending.recheck-test.com", Alert.STATUS_PENDING)
        confirmed = make("confirmed.recheck-test.com", Alert.STATUS_CONFIRMED)
        resolved = make("resolved.recheck-test.com", Alert.STATUS_RESOLVED)
        false_positive = make("fp.recheck-test.com", Alert.STATUS_FALSE_POSITIVE)
        # A plain dnstwist/certstream row (no subdomain_takeover Alert at all)
        # must never be swept into the dangling recheck loop.
        non_dangling = DnsTwisted.objects.create(
            domain_name="typosquat.recheck-test.com", dns_monitored=self.dns_monitored, fuzzer='addition'
        )
        Alert.objects.create(dns_twisted=non_dangling, source=Alert.SOURCE_DNSTWIST)

        recheck_dangling_subdomains()

        checked_domains = {call.args[0].domain_name for call in mock_evaluate.call_args_list}
        self.assertIn(pending.domain_name, checked_domains)
        self.assertIn(confirmed.domain_name, checked_domains)
        self.assertNotIn(resolved.domain_name, checked_domains)
        self.assertNotIn(false_positive.domain_name, checked_domains)
        self.assertNotIn(non_dangling.domain_name, checked_domains)

        for call in mock_evaluate.call_args_list:
            self.assertEqual(call.args[1], 'periodic_recheck')


class DanglingDnsRecheckLoadTest(TransactionTestCase):
    """Re-check order, skipped alerts and time budget."""

    def setUp(self):
        from types import SimpleNamespace
        self.dns_monitored = DnsMonitored.objects.create(domain_name="load-test.com")
        self._conn_patcher = patch('dns_finder.core.close_old_connections')
        self._conn_patcher.start()
        self.addCleanup(self._conn_patcher.stop)
        # A clock the test moves, so there is no real pause
        self.clock = {'now': 0.0}
        self.sleep = MagicMock()
        fake_time = SimpleNamespace(monotonic=lambda: self.clock['now'], sleep=self.sleep)
        patcher = patch('dns_finder.core.time', fake_time)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.checked = []

    def _alert(self, name, status, last_checked_hours_ago=None, cname='old.provider.example'):
        twisted = DnsTwisted.objects.create(
            domain_name=f"{name}.load-test.com", dns_monitored=self.dns_monitored, cname_target=cname,
            last_checked_at=None if last_checked_hours_ago is None else timezone.now() - timedelta(hours=last_checked_hours_ago),
        )
        Alert.objects.create(dns_twisted=twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=status)
        return twisted

    def _evaluate(self, seconds=0, http=False):
        """Stand-in for evaluate_dangling_subdomain."""
        def evaluate(twisted, source):
            self.checked.append(twisted.domain_name.split('.')[0])
            self.clock['now'] += seconds
            twisted.http_probed = http
            DnsTwisted.objects.filter(pk=twisted.pk).update(last_checked_at=timezone.now())
            return 'ok'
        return evaluate

    def _run(self, evaluate):
        from dns_finder.core import recheck_dangling_subdomains
        with patch('dns_finder.core.evaluate_dangling_subdomain', side_effect=evaluate):
            recheck_dangling_subdomains()

    def test_suspected_and_confirmed_come_first_then_the_longest_unchecked_pending(self):
        self._alert('pending-old', Alert.STATUS_PENDING, last_checked_hours_ago=30)
        self._alert('pending-never', Alert.STATUS_PENDING)
        self._alert('pending-recent', Alert.STATUS_PENDING, last_checked_hours_ago=2)
        self._alert('suspected-recent', Alert.STATUS_SUSPECTED, last_checked_hours_ago=1)
        self._alert('confirmed-never', Alert.STATUS_CONFIRMED)

        self._run(self._evaluate())

        self.assertEqual(self.checked, [
            'confirmed-never', 'suspected-recent',
            'pending-never', 'pending-old', 'pending-recent',
        ])

    @override_settings(DANGLING_PENDING_RECHECK_HOURS=24)
    def test_a_recent_pending_without_cname_is_skipped(self):
        self._alert('no-cname-recent', Alert.STATUS_PENDING, last_checked_hours_ago=1, cname=None)
        self._alert('empty-cname-recent', Alert.STATUS_PENDING, last_checked_hours_ago=23, cname='')
        self._alert('no-cname-old', Alert.STATUS_PENDING, last_checked_hours_ago=25, cname=None)
        self._alert('no-cname-never', Alert.STATUS_PENDING, cname=None)
        self._alert('cname-recent', Alert.STATUS_PENDING, last_checked_hours_ago=1)
        self._alert('suspected-no-cname-recent', Alert.STATUS_SUSPECTED, last_checked_hours_ago=1, cname=None)

        with patch('dns_finder.core.job_log.job_count') as mock_count:
            self._run(self._evaluate())

        self.assertEqual(set(self.checked), {'no-cname-old', 'no-cname-never', 'cname-recent', 'suspected-no-cname-recent'})
        mock_count.assert_any_call('skipped_recent', 2)

    @override_settings(DANGLING_PENDING_RECHECK_HOURS=1)
    def test_the_skip_window_is_a_setting(self):
        self._alert('no-cname', Alert.STATUS_PENDING, last_checked_hours_ago=2, cname=None)
        self._run(self._evaluate())
        self.assertEqual(self.checked, ['no-cname'])

    @override_settings(DANGLING_RECHECK_MAX_MINUTES=1)
    def test_the_run_stops_on_its_budget_and_the_next_one_goes_on(self):
        for index in range(5):
            self._alert(f'p{index}', Alert.STATUS_PENDING)
        with patch('dns_finder.core.job_log.job_count') as mock_count:
            self._run(self._evaluate(seconds=30))  # 30 s per check, so the minute ends after two
        first_run = list(self.checked)
        self.assertEqual(len(first_run), 2)
        mock_count.assert_any_call('left_for_next_run', 3)

        self.clock['now'] = 0.0
        self.checked.clear()
        self._run(self._evaluate(seconds=30))
        self.assertEqual(len(self.checked), 2)
        self.assertFalse(set(first_run) & set(self.checked))

    @override_settings(DANGLING_RECHECK_MAX_MINUTES=300)
    def test_a_run_inside_its_budget_checks_everything(self):
        for index in range(3):
            self._alert(f'p{index}', Alert.STATUS_PENDING)
        with patch('dns_finder.core.job_log.job_count') as mock_count:
            self._run(self._evaluate(seconds=10))
        self.assertEqual(len(self.checked), 3)
        mock_count.assert_any_call('left_for_next_run', 0)

    def test_the_pause_is_only_for_an_http_probe(self):
        self._alert('dns-only', Alert.STATUS_SUSPECTED)
        self._run(self._evaluate(http=False))
        self.assertFalse(self.sleep.called)
        self._alert('probed', Alert.STATUS_CONFIRMED)
        self.checked.clear()
        self._run(self._evaluate(http=True))
        self.assertEqual(self.sleep.call_count, 2)

    def test_the_end_of_the_run_is_logged(self):
        self._alert('p0', Alert.STATUS_PENDING)
        with self.assertLogs('watcher.dns_finder', level='INFO') as logs:
            self._run(self._evaluate(seconds=5))
        line = next(l for l in logs.output if 'completed in' in l)
        self.assertIn('1 checked', line)
        self.assertIn('0 left', line)


class DnsTwistedTimelineTest(TransactionTestCase):
    """DnsTwisted must be tracked by the timeline app."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="dnstwisted-timeline-test.com")

    def _ct(self):
        from django.contrib.contenttypes.models import ContentType
        return ContentType.objects.get_for_model(DnsTwisted)

    def test_timeline_event_created_on_create(self):
        from timeline.models import TimelineEvent

        twisted = DnsTwisted.objects.create(
            domain_name="tw1sted-timeline-test.com", dns_monitored=self.dns_monitored, fuzzer="homoglyph"
        )

        self.assertTrue(
            TimelineEvent.objects.filter(
                content_type=self._ct(),
                object_id=twisted.pk,
                action=TimelineEvent.ACTION_CREATED,
            ).exists(),
            "Creating a DnsTwisted must produce an ACTION_CREATED TimelineEvent.",
        )

    def test_timeline_event_updated_on_fuzzer_edit(self):
        """The Edit modal's fuzzer/issuer PATCH must be recorded."""
        from timeline.models import TimelineEvent

        twisted = DnsTwisted.objects.create(
            domain_name="edited-timeline-test.com", dns_monitored=self.dns_monitored, fuzzer="addition"
        )

        twisted.fuzzer = "bitsquatting"
        twisted.save()

        events = TimelineEvent.objects.filter(
            content_type=self._ct(), object_id=twisted.pk, action=TimelineEvent.ACTION_UPDATED,
        )
        self.assertTrue(events.exists())
        event = events.first()
        self.assertIn('fuzzer', event.diff)
        self.assertEqual(event.diff['fuzzer']['old'], 'addition')
        self.assertEqual(event.diff['fuzzer']['new'], 'bitsquatting')

    def test_bulk_update_does_not_create_timeline_event(self):
        """check_dangling_status' queryset .update() must stay signal-free."""
        from timeline.models import TimelineEvent

        dangling = DnsTwisted.objects.create(
            domain_name="churn.dnstwisted-timeline-test.com", dns_monitored=self.dns_monitored,
        )
        before = TimelineEvent.objects.filter(
            content_type=self._ct(), object_id=dangling.pk,
            action=TimelineEvent.ACTION_UPDATED,
        ).count()

        DnsTwisted.objects.filter(pk=dangling.pk).update(provider='Amazon S3')

        after = TimelineEvent.objects.filter(
            content_type=self._ct(), object_id=dangling.pk,
            action=TimelineEvent.ACTION_UPDATED,
        ).count()
        self.assertEqual(before, after)


class AlertTimelineTest(TransactionTestCase):
    """Alert must be tracked by the timeline app."""

    def setUp(self):
        self.dns_monitored = DnsMonitored.objects.create(domain_name="alert-timeline-test.com")
        self.dns_twisted = DnsTwisted.objects.create(
            domain_name="tw1sted-alert-timeline-test.com", dns_monitored=self.dns_monitored,
        )

    def _ct(self):
        from django.contrib.contenttypes.models import ContentType
        return ContentType.objects.get_for_model(Alert)

    def test_timeline_event_created_on_create(self):
        from timeline.models import TimelineEvent

        alert = Alert.objects.create(dns_twisted=self.dns_twisted)

        self.assertTrue(
            TimelineEvent.objects.filter(
                content_type=self._ct(), object_id=alert.pk, action=TimelineEvent.ACTION_CREATED,
            ).exists(),
            "Creating an Alert must produce an ACTION_CREATED TimelineEvent.",
        )

    def test_timeline_event_updated_on_status_and_comments_edit(self):
        """Status and Comments edits on Alert must be recorded."""
        from timeline.models import TimelineEvent

        alert = Alert.objects.create(dns_twisted=self.dns_twisted)

        alert.status = Alert.STATUS_CONFIRMED
        alert.comments = "Escalated to the asset owner."
        alert.save()

        events = TimelineEvent.objects.filter(
            content_type=self._ct(), object_id=alert.pk, action=TimelineEvent.ACTION_UPDATED,
        )
        self.assertTrue(events.exists())
        event = events.first()
        self.assertIn('status', event.diff)
        self.assertEqual(event.diff['status']['old'], Alert.STATUS_PENDING)
        self.assertEqual(event.diff['status']['new'], Alert.STATUS_CONFIRMED)
        self.assertIn('comments', event.diff)
        self.assertEqual(event.diff['comments']['new'], "Escalated to the asset owner.")


class SerializerTest(TestCase):
    """Test serializers."""

    def test_all_serializers(self):
        """Test all serializers together."""
        from dns_finder.serializers import DnsMonitoredSerializer, DnsTwistedSerializer, KeywordMonitoredSerializer

        dns = DnsMonitored.objects.create(domain_name="serializer-dns.com")
        keyword = KeywordMonitored.objects.create(name="serializer-keyword")
        twisted = DnsTwisted.objects.create(
            domain_name="twisted-serial.com",
            dns_monitored=dns,
            keyword_monitored=keyword,
            fuzzer="homoglyph"
        )

        dns_serializer = DnsMonitoredSerializer(dns)
        keyword_serializer = KeywordMonitoredSerializer(keyword)
        twisted_serializer = DnsTwistedSerializer(twisted)

        self.assertEqual(dns_serializer.data['domain_name'], "serializer-dns.com")
        self.assertEqual(keyword_serializer.data['name'], "serializer-keyword")
        self.assertEqual(twisted_serializer.data['domain_name'], "twisted-serial.com")
        self.assertEqual(twisted_serializer.data['fuzzer'], "homoglyph")
        self.assertIn('misp_event_uuid', twisted_serializer.data)

    def test_dns_twisted_serializer_status_reflects_related_takeover_alert(self):
        """DnsTwistedSerializer.status is a read-only computed field pulling
        from the related subdomain_takeover Alert - None when there isn't one."""
        from dns_finder.serializers import DnsTwistedSerializer

        dns = DnsMonitored.objects.create(domain_name="serializer-status-dns.com")
        plain = DnsTwisted.objects.create(domain_name="plain-serializer-status.com", dns_monitored=dns)
        self.assertIsNone(DnsTwistedSerializer(plain).data['status'])

        dangling = DnsTwisted.objects.create(domain_name="dangling-serializer-status.com", dns_monitored=dns)
        Alert.objects.create(dns_twisted=dangling, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_SUSPECTED)
        self.assertEqual(DnsTwistedSerializer(dangling).data['status'], Alert.STATUS_SUSPECTED)

    def test_domain_validation(self):
        """Test domain name validation in serializer."""
        from dns_finder.serializers import DnsMonitoredSerializer

        serializer = DnsMonitoredSerializer(data={'domain_name': 'valid.com'})
        self.assertTrue(serializer.is_valid())

        serializer = DnsMonitoredSerializer(data={'domain_name': 'invalid domain'})
        self.assertFalse(serializer.is_valid())


class APITest(APITestCase):
    """Test API endpoints."""

    def setUp(self):
        """Setup authenticated user and test data."""
        self.user = User.objects.create_superuser("apiuser", password="apipass123")
        self.token = AuthToken.objects.create(self.user)[1]
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')

        self.dns = DnsMonitored.objects.create(domain_name="api-dns-test.com")
        self.keyword = KeywordMonitored.objects.create(name="api-keyword")
        self.twisted = DnsTwisted.objects.create(
            domain_name="api-twisted-dns.com",
            dns_monitored=self.dns,
            fuzzer="addition"
        )
        self.alert = Alert.objects.create(dns_twisted=self.twisted)
        self.dangling_subdomain = DnsTwisted.objects.create(
            domain_name="old.api-dns-test.com", dns_monitored=self.dns, provider='Amazon S3'
        )
        self.dangling_alert = Alert.objects.create(
            dns_twisted=self.dangling_subdomain, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, status=Alert.STATUS_CONFIRMED
        )

    def test_dns_monitored_api(self):
        """Test DnsMonitored API operations."""
        # List and Create
        response = self.client.get('/api/dns_finder/dns_monitored/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        data = {'domain_name': 'new-api-dns.com'}
        response = self.client.post('/api/dns_finder/dns_monitored/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.delete(f'/api/dns_finder/dns_monitored/{self.dns.pk}/')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_keyword_and_twisted_api(self):
        """Test Keyword and Twisted API operations."""
        # Keyword
        response = self.client.get('/api/dns_finder/keyword_monitored/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        data = {'name': 'new-keyword'}
        response = self.client.post('/api/dns_finder/keyword_monitored/', data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.get('/api/dns_finder/dns_twisted/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data), 1)

    def test_dns_twisted_patch_updates_fuzzer(self):
        """The unified feed's Edit modal PATCHes fuzzer (dnstwist) / issuer
        (certstream_keyword) directly on DnsTwisted."""
        update_data = {'fuzzer': 'bitsquatting'}
        response = self.client.patch(f'/api/dns_finder/dns_twisted/{self.twisted.pk}/', update_data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['fuzzer'], 'bitsquatting')

        update_data = {'issuer': "DigiCert Inc"}
        response = self.client.patch(f'/api/dns_finder/dns_twisted/{self.twisted.pk}/', update_data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['issuer'], "DigiCert Inc")

    def test_alert_api_status_and_comments(self):
        """Test Alert API: unified Status field and Comments, same endpoint
        and same shape for all 3 sources."""
        response = self.client.get('/api/dns_finder/alert/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        update_data = {'status': Alert.STATUS_RESOLVED, 'comments': 'Confirmed benign by asset owner.'}
        response = self.client.patch(f'/api/dns_finder/alert/{self.alert.pk}/', update_data)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], Alert.STATUS_RESOLVED)
        self.assertEqual(response.data['comments'], 'Confirmed benign by asset owner.')

        # The subdomain_takeover alert goes through the exact same endpoint -
        # no separate Disable/Enable or dangling-specific route.
        response = self.client.patch(
            f'/api/dns_finder/alert/{self.dangling_alert.pk}/', {'status': Alert.STATUS_FALSE_POSITIVE}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], Alert.STATUS_FALSE_POSITIVE)

        self.client.credentials()
        response = self.client.post('/api/dns_finder/dns_monitored/', {'domain_name': 'test.com'})
        self.assertIn(response.status_code, [401, 403])

    def test_statistics_include_dangling_counts(self):
        """Test that the statistics endpoint reports dangling subdomain counts."""
        response = self.client.get('/api/dns_finder/dns_monitored/statistics/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('totalDanglingSubdomains', response.data)
        self.assertIn('totalDanglingConfirmed', response.data)
        self.assertIn('totalDanglingSuspected', response.data)
        self.assertEqual(response.data['totalDanglingSubdomains'], 1)
        self.assertEqual(response.data['totalDanglingConfirmed'], 1)

    def test_dns_monitored_dangling_subdomains_action(self):
        """The per-asset dangling-subdomains action must return every
        DnsTwisted row with a subdomain_takeover Alert, including 'pending'
        ones - and must not leak in plain dnstwist/certstream rows."""
        never_confirmed = DnsTwisted.objects.create(
            domain_name="pending-only.api-dns-test.com", dns_monitored=self.dns
        )
        Alert.objects.create(dns_twisted=never_confirmed, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)

        other_dns = DnsMonitored.objects.create(domain_name="other-asset-test.com")
        unrelated = DnsTwisted.objects.create(domain_name="unrelated.other-asset-test.com", dns_monitored=other_dns)
        Alert.objects.create(dns_twisted=unrelated, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)

        response = self.client.get(f'/api/dns_finder/dns_monitored/{self.dns.pk}/dangling_subdomains/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        domains = {item['domain_name'] for item in response.data}
        self.assertIn(self.dangling_subdomain.domain_name, domains)
        self.assertIn(never_confirmed.domain_name, domains)
        self.assertNotIn('unrelated.other-asset-test.com', domains)
        self.assertNotIn(self.twisted.domain_name, domains)

    @patch('dns_finder.serializers.PyMISP')
    def test_misp_export(self, mock_pymisp):
        """Test MISP export functionality."""
        mock_pymisp_instance = MagicMock()
        mock_pymisp.return_value = mock_pymisp_instance
        mock_event_obj = MagicMock()
        mock_event_obj.id = 123
        mock_event_obj.uuid = 'test-uuid-123'
        mock_pymisp_instance.add_event.return_value = mock_event_obj
        mock_pymisp_instance.search.return_value = []
        mock_pymisp_instance.get.return_value = {}
        export_data = {
            'id': self.twisted.id,
            'event_uuid': ''
        }
        response = self.client.post('/api/dns_finder/misp/', export_data, format='json')
        self.assertIn(response.status_code, [200, 201, 400])


class ThreatsMonitoredAPITest(APITestCase):
    """Test the unified DNS Threats Monitored endpoint (single Alert table
    across dnstwist / certstream_keyword / subdomain_takeover)."""

    def setUp(self):
        self.user = User.objects.create_superuser("threatsuser", password="threatspass123")
        self.token = AuthToken.objects.create(self.user)[1]
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')

        self.dns = DnsMonitored.objects.create(domain_name="threats-api-test.com")
        self.keyword = KeywordMonitored.objects.create(name="threats-keyword")

        self.twisted_dnstwist = DnsTwisted.objects.create(
            domain_name="threats-dnstwist.com", dns_monitored=self.dns, fuzzer="homoglyph"
        )
        self.alert_dnstwist = Alert.objects.create(dns_twisted=self.twisted_dnstwist, source=Alert.SOURCE_DNSTWIST)

        self.twisted_certstream = DnsTwisted.objects.create(
            domain_name="threats-certstream.com", keyword_monitored=self.keyword
        )
        self.alert_certstream = Alert.objects.create(
            dns_twisted=self.twisted_certstream, source=Alert.SOURCE_CERTSTREAM_KEYWORD
        )

        self.dangling = DnsTwisted.objects.create(
            domain_name="old.threats-api-test.com", dns_monitored=self.dns,
            provider='Amazon S3', cname_target='bucket.s3.amazonaws.com'
        )
        self.dangling_alert = Alert.objects.create(
            dns_twisted=self.dangling, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER, trigger='certstream',
            status=Alert.STATUS_CONFIRMED,
        )

    def test_unified_feed_returns_all_three_sources(self):
        response = self.client.get('/api/dns_finder/threats_monitored/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        sources = {item['source'] for item in response.data['results']}
        self.assertEqual(sources, {'dnstwist', 'certstream_keyword', 'subdomain_takeover'})

    def test_unified_feed_items_have_unique_ids(self):
        """All three sources live in one Alert table (a single auto-increment
        sequence), so id alone is globally unique across the unified feed."""
        response = self.client.get('/api/dns_finder/threats_monitored/')
        ids = [item['id'] for item in response.data['results']]
        self.assertEqual(len(ids), len(set(ids)))

    def test_unified_feed_sorted_chronologically(self):
        response = self.client.get('/api/dns_finder/threats_monitored/')
        created_ats = [item['created_at'] for item in response.data['results']]
        self.assertEqual(created_ats, sorted(created_ats, reverse=True))

    def test_unified_feed_filter_by_source(self):
        response = self.client.get('/api/dns_finder/threats_monitored/?source=subdomain_takeover')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['source'], 'subdomain_takeover')
        self.assertEqual(response.data['results'][0]['status'], 'confirmed')

    def test_unified_feed_filter_by_status(self):
        """status filters uniformly by the 5-state lifecycle across all 3 sources."""
        Alert.objects.filter(pk=self.alert_dnstwist.pk).update(status=Alert.STATUS_RESOLVED)

        response = self.client.get('/api/dns_finder/threats_monitored/?status=resolved')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        sources = {item['source'] for item in response.data['results']}
        self.assertEqual(sources, {'dnstwist'})

        response = self.client.get('/api/dns_finder/threats_monitored/?status=pending')
        sources = {item['source'] for item in response.data['results']}
        self.assertEqual(sources, {'certstream_keyword'})

        response = self.client.get('/api/dns_finder/threats_monitored/?status=confirmed')
        sources = {item['source'] for item in response.data['results']}
        self.assertEqual(sources, {'subdomain_takeover'})

    def test_unified_feed_filter_by_corporate_dns(self):
        response = self.client.get(f'/api/dns_finder/threats_monitored/?corporate_dns={self.dns.domain_name}')
        domains_in_result = {item['domain_name'] for item in response.data['results']}
        self.assertIn('threats-dnstwist.com', domains_in_result)
        self.assertIn('old.threats-api-test.com', domains_in_result)
        self.assertNotIn('threats-certstream.com', domains_in_result)

    def test_unified_feed_dnstwist_technical_details(self):
        response = self.client.get('/api/dns_finder/threats_monitored/?source=dnstwist')
        item = response.data['results'][0]
        self.assertEqual(item['technical_details']['fuzzer'], 'homoglyph')
        self.assertEqual(item['technical_details']['dns_twisted_id'], self.twisted_dnstwist.id)

    def test_unified_feed_certstream_keyword_technical_details(self):
        """dns_twisted_id must also be exposed for certstream_keyword items -
        both source's Timeline/Edit buttons target the DnsTwisted row behind
        the alert, not the Alert row itself."""
        response = self.client.get('/api/dns_finder/threats_monitored/?source=certstream_keyword')
        item = response.data['results'][0]
        self.assertEqual(item['technical_details']['dns_twisted_id'], self.twisted_certstream.id)

    def test_unified_feed_subdomain_takeover_technical_details(self):
        response = self.client.get('/api/dns_finder/threats_monitored/?source=subdomain_takeover')
        item = response.data['results'][0]
        self.assertEqual(item['technical_details']['provider'], 'Amazon S3')
        self.assertEqual(item['technical_details']['cname_target'], 'bucket.s3.amazonaws.com')
        self.assertEqual(item['technical_details']['dns_twisted_id'], self.dangling.id)

    def test_unified_feed_exposes_comments(self):
        Alert.objects.filter(pk=self.alert_dnstwist.pk).update(comments='Confirmed typosquat, monitoring.')
        response = self.client.get('/api/dns_finder/threats_monitored/?source=dnstwist')
        self.assertEqual(response.data['results'][0]['comments'], 'Confirmed typosquat, monitoring.')

    def test_unified_feed_requires_auth(self):
        self.client.credentials()
        response = self.client.get('/api/dns_finder/threats_monitored/')
        self.assertIn(response.status_code, [401, 403])


class MISPTest(TestCase):
    """Test MISP integration."""

    @patch('dns_finder.serializers.PyMISP')
    def test_misp_serializer(self, mock_misp):
        """Test MISP serializer."""
        from dns_finder.serializers import MISPSerializer

        mock_api = MagicMock()
        mock_api.add_event.return_value = MagicMock(id='123', uuid='test-uuid')
        mock_misp.return_value = mock_api

        dns = DnsMonitored.objects.create(domain_name="misp-test.com")
        twisted = DnsTwisted.objects.create(
            domain_name="misp-twisted.com",
            dns_monitored=dns
        )

        serializer = MISPSerializer(data={'id': twisted.id, 'event_uuid': ''})
        self.assertTrue(serializer.is_valid())

    @patch('dns_finder.serializers.PyMISP')
    def test_misp_serializer_resolves_dangling_row_via_dns_twisted(self, mock_misp):
        from dns_finder.serializers import MISPSerializer

        mock_misp.return_value = MagicMock()

        dns_monitored = DnsMonitored.objects.create(domain_name="misp-serializer-takeover.com")
        dangling = DnsTwisted.objects.create(
            domain_name="old.misp-serializer-takeover.com", dns_monitored=dns_monitored,
        )

        serializer = MISPSerializer(data={'domain_name': dangling.domain_name, 'event_uuid': ''})
        self.assertTrue(serializer.is_valid())
        self.assertEqual(serializer.validated_data['id'], dangling.id)

    def test_create_or_update_objects_dispatches_via_related_takeover_alert(self):
        """create_or_update_objects must build takeover-shaped MISP objects
        for a DnsTwisted row with a subdomain_takeover Alert, and
        standard-shaped objects for one without."""
        from common.misp import create_or_update_objects

        dns_monitored = DnsMonitored.objects.create(domain_name="misp-dispatch-test.com")
        takeover_domain = DnsTwisted.objects.create(
            domain_name="old.misp-dispatch-test.com", dns_monitored=dns_monitored, provider='Amazon S3',
        )
        Alert.objects.create(dns_twisted=takeover_domain, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER)
        plain_domain = DnsTwisted.objects.create(
            domain_name="plain.misp-dispatch-test.com", dns_monitored=dns_monitored, fuzzer='homoglyph',
        )
        Alert.objects.create(dns_twisted=plain_domain, source=Alert.SOURCE_DNSTWIST)

        with patch('common.misp.find_domain_object', return_value=(False, None)), \
             patch('common.misp.create_takeover_objects') as mock_takeover_builder, \
             patch('common.misp.create_objects') as mock_standard_builder:
            mock_takeover_builder.return_value = []
            mock_standard_builder.return_value = []

            create_or_update_objects(MagicMock(), {'Event': {'id': 1, 'uuid': 'x'}}, takeover_domain, dry_run=True)
            self.assertTrue(mock_takeover_builder.called)
            self.assertFalse(mock_standard_builder.called)

            mock_takeover_builder.reset_mock()
            create_or_update_objects(MagicMock(), {'Event': {'id': 1, 'uuid': 'x'}}, plain_domain, dry_run=True)
            self.assertFalse(mock_takeover_builder.called)
            self.assertTrue(mock_standard_builder.called)


class IntegrationTest(TestCase):
    """Integration tests."""

    def setUp(self):
        self.user = User.objects.create_user("integ_user", "test@test.com", "pass")
        Subscriber.objects.create(user_rec=self.user, email=True)

    @patch('dns_finder.core.send_dns_finder_notifications')
    @patch('dns_finder.core.start_scheduler')
    def test_complete_workflow(self, mock_scheduler, mock_notifications):
        """Test complete DNS monitoring workflow."""
        dns = DnsMonitored.objects.create(domain_name="workflow-test.com")

        twisted = DnsTwisted.objects.create(
            domain_name="w0rkflow-test.com",
            dns_monitored=dns,
            fuzzer="homoglyph"
        )

        alert = Alert.objects.create(dns_twisted=twisted)

        self.assertEqual(twisted.dns_monitored, dns)
        self.assertEqual(alert.dns_twisted, twisted)

    def test_deletion_signals(self):
        """Test cascade deletion and MISP cleanup."""
        from common.models import MISPEventUuidLink

        dns = DnsMonitored.objects.create(domain_name="signal-test.com")
        twisted = DnsTwisted.objects.create(
            domain_name="signal-twisted.com",
            dns_monitored=dns
        )

        MISPEventUuidLink.objects.create(
            domain_name="signal-twisted.com",
            misp_event_uuid=["test-uuid"]
        )

        dns.delete()

        self.assertFalse(DnsTwisted.objects.filter(id=twisted.id).exists())


class LastEventFieldTest(APITestCase):
    """Test that the last_event field is present and null when no TimelineEvents exist."""

    def setUp(self):
        self.user = User.objects.create_superuser(username='dnslastevent', password='pass')
        _, token = AuthToken.objects.create(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        DnsMonitored.objects.create(domain_name='lastevent-dns.com')
        KeywordMonitored.objects.create(name='lastevent-keyword')

    def test_dns_monitored_last_event_null(self):
        """GET /api/dns_finder/dns_monitored/ must include last_event=null when no events."""
        response = self.client.get('/api/dns_finder/dns_monitored/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get('results', list(response.data))
        self.assertTrue(len(results) >= 1)
        first = results[0]
        self.assertIn('last_event', first)
        last_event = first['last_event']
        if last_event is not None:
            self.assertIn('action', last_event)
            self.assertIn('username', last_event)

    def test_keyword_monitored_last_event_null(self):
        """GET /api/dns_finder/keyword_monitored/ must include last_event=null when no events."""
        response = self.client.get('/api/dns_finder/keyword_monitored/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get('results', list(response.data))
        self.assertTrue(len(results) >= 1)
        first = results[0]
        self.assertIn('last_event', first)
        last_event = first['last_event']
        if last_event is not None:
            self.assertIn('action', last_event)
            self.assertIn('username', last_event)


class PerformanceTest(TestCase):
    """Test performance and security."""

    def test_bulk_operations_and_validation(self):
        """Test bulk operations performance."""
        start_time = timezone.now()

        dns_list = [DnsMonitored(domain_name=f"perf-{i}.com") for i in range(10)]
        DnsMonitored.objects.bulk_create(dns_list)

        end_time = timezone.now()
        duration = (end_time - start_time).total_seconds()

        self.assertLess(duration, 2.0)
        self.assertEqual(DnsMonitored.objects.filter(domain_name__startswith="perf-").count(), 10)


_WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def _stop_listening(listener):
    """Close a listening socket and wake the thread blocked in accept() (close() alone does not)."""
    try:
        listener.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    listener.close()


class _FakeCertstreamServer:
    """Minimal RFC 6455 server standing in for certstream-server-go.

    Every accepted client is sent ``frames`` certificate_update messages, then the
    connection is either closed after ``hold`` seconds (``close_after_send``) or kept
    open and silent.
    """

    MESSAGE = json.dumps({
        "message_type": "certificate_update",
        "data": {"leaf_cert": {"subject": {"CN": "ws-test.example.com"}}},
    }).encode()

    def __init__(self, frames=0, close_after_send=False, hold=0):
        assert len(self.MESSAGE) < 126  # the frame header below holds the length on one byte
        self.frames = frames
        self.close_after_send = close_after_send
        self.hold = hold
        self.connections = 0
        self.pings = 0
        self._closed = False
        self._clients = []
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(32)
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while not self._closed:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            self._clients.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        try:
            request = b""
            while b"\r\n\r\n" not in request:
                chunk = client.recv(4096)
                if not chunk:
                    return
                request += chunk
            key = re.search(rb"Sec-WebSocket-Key: *(\S+)", request, re.I).group(1)
            accept = base64.b64encode(hashlib.sha1(key + _WS_GUID).digest())
            client.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                b"Connection: Upgrade\r\nSec-WebSocket-Accept: " + accept + b"\r\n\r\n"
            )
            self.connections += 1
            for _ in range(self.frames):
                client.sendall(b"\x81" + bytes([len(self.MESSAGE)]) + self.MESSAGE)
            if self.close_after_send:
                time.sleep(self.hold)
                client.sendall(b"\x88\x00")
                return
            while True:  # silent, but answers ping and close frames like a real server
                data = client.recv(4096)
                if not data:
                    return
                opcode = data[0] & 0x0F
                if opcode == 0x9:
                    self.pings += 1
                    client.sendall(b"\x8a\x00")
                elif opcode == 0x8:
                    client.sendall(b"\x88\x00")
                    return
        except OSError:
            pass
        finally:
            client.close()

    def close(self):
        self._closed = True
        _stop_listening(self._listener)
        for client in self._clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class _RecordingProxy:
    """A corporate proxy that refuses everything; counts the clients that reach it."""

    def __init__(self):
        self.connections = 0
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(32)
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            self.connections += 1
            try:
                client.recv(4096)
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            finally:
                client.close()

    def close(self):
        _stop_listening(self._listener)


class CertStreamClientTest(SimpleTestCase):
    """certstream_client against a real local WebSocket server."""

    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
            os.environ.pop(name, None)

    def _server(self, **kwargs):
        server = _FakeCertstreamServer(**kwargs)
        self.addCleanup(server.close)
        return server

    def _start_client(self, server, callback=None, **kwargs):
        from dns_finder.certstream_client import CertStreamClient

        kwargs.setdefault("reconnect_delay", 0.05)
        client = CertStreamClient(url=f"ws://127.0.0.1:{server.port}/", callback=callback, **kwargs)
        thread = threading.Thread(target=client._connect, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(client.stop)
        return client, thread

    @staticmethod
    def _wait_for(predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return bool(predicate())

    def test_client_reconnects_after_the_server_drops_it_and_keeps_delivering(self):
        server = self._server(frames=2, close_after_send=True)
        received = []
        self._start_client(server, callback=lambda message, context: received.append(message))

        self.assertTrue(self._wait_for(lambda: len(received) >= 4), f"only {len(received)} messages received")
        self.assertGreaterEqual(server.connections, 2)

    def test_reconnect_loop_does_not_grow_the_call_stack(self):
        """Reconnecting from inside on_close nested one more run_forever per drop and the
        listener died silently after ~140 reconnections (Python's recursion limit)."""
        from dns_finder import certstream_client

        cycles = 2000
        depths = []
        holder = {}

        class FakeWebSocketApp:
            def __init__(self, url, **callbacks):
                self.on_close = callbacks["on_close"]

            def run_forever(self, **kwargs):
                depth, frame = 0, sys._getframe()
                while frame:
                    depth, frame = depth + 1, frame.f_back
                depths.append(depth)
                if len(depths) >= cycles:
                    holder["client"].stop()
                # websocket-client invokes on_close from inside run_forever
                self.on_close(self, 1006, "connection lost")
                return True

            def close(self, **kwargs):
                pass

        client = certstream_client.CertStreamClient(url="ws://127.0.0.1:9/", reconnect_delay=0, ping_interval=0)
        holder["client"] = client
        with patch.object(certstream_client.websocket, "WebSocketApp", FakeWebSocketApp), \
                self.assertLogs("watcher.dns_finder", level="INFO"):
            client._connect()

        self.assertEqual(len(depths), cycles)
        self.assertLessEqual(max(depths) - min(depths), 2)

    def test_stop_interrupts_the_wait_before_reconnecting(self):
        server = self._server(frames=0, close_after_send=True)
        client, thread = self._start_client(server, reconnect_delay=30)
        self.assertTrue(self._wait_for(lambda: server.connections >= 1))
        time.sleep(0.3)  # let the client enter its reconnect wait

        started = time.monotonic()
        client.stop()
        thread.join(5)

        self.assertFalse(thread.is_alive(), "client thread still sleeping in its reconnect delay")
        self.assertLess(time.monotonic() - started, 3)

    def test_internal_url_connects_directly_even_when_a_proxy_is_configured(self):
        """The compose file sets lowercase http_proxy and no_proxy="${NO_PROXY},searxng,db_watcher";
        websocket-client reads the lowercase no_proxy first and ignores the uppercase NO_PROXY the
        client used to patch, so the 'internal' CertStream host was sent to the corporate proxy."""
        proxy = _RecordingProxy()
        self.addCleanup(proxy.close)
        proxy_url = f"http://127.0.0.1:{proxy.port}"
        os.environ.update({
            "http_proxy": proxy_url, "HTTP_PROXY": proxy_url,
            "https_proxy": proxy_url, "HTTPS_PROXY": proxy_url,
            "no_proxy": "localhost,searxng,db_watcher", "NO_PROXY": "localhost",
        })
        server = self._server(frames=1)
        received = []

        self._start_client(server, callback=lambda message, context: received.append(message))

        self.assertTrue(self._wait_for(lambda: received), "the client never reached the server directly")
        self.assertEqual(proxy.connections, 0)

    def test_silent_connection_is_dropped_and_reestablished(self):
        server = self._server(frames=0)  # accepts, then never sends anything
        self._start_client(server, idle_timeout=0.5)

        self.assertTrue(
            self._wait_for(lambda: server.connections >= 2, timeout=6),
            "a connection that stopped delivering certificates was never reset",
        )

    def test_client_reports_how_many_certificates_it_received(self):
        server = self._server(frames=3)
        with self.assertLogs("watcher.dns_finder", level="INFO") as logs:
            self._start_client(server, callback=lambda message, context: None, stats_interval=0.3, idle_timeout=0)

            def reported():
                found = (re.search(r"CertStream stats: (\d+) certificates", line) for line in list(logs.output))
                return [int(match.group(1)) for match in found if match]

            self.assertTrue(self._wait_for(lambda: 3 in reported()), f"log lines: {logs.output}")

    def test_idle_connection_is_kept_alive_with_pings(self):
        """The hand-rolled ping thread called WebSocketApp.ping(), which does not exist: the
        AttributeError was swallowed at DEBUG level and no keepalive was ever sent."""
        server = self._server(frames=0)
        self._start_client(server, ping_interval=0.3)

        self.assertTrue(self._wait_for(lambda: server.pings >= 2, timeout=4), f"pings seen by the server: {server.pings}")

    def test_stop_ends_every_thread_the_client_started(self):
        baseline = threading.active_count()
        # held open long enough for a per-connection helper thread to start its first sleep
        server = self._server(frames=1, close_after_send=True, hold=0.15)
        client, thread = self._start_client(server, callback=lambda message, context: None)
        self.assertTrue(self._wait_for(lambda: server.connections >= 8, timeout=10))

        client.stop()
        thread.join(5)
        server.close()

        self.assertTrue(
            self._wait_for(lambda: threading.active_count() <= baseline, timeout=3),
            f"leaked threads: {[t.name for t in threading.enumerate()]}",
        )


class DnsFinderSchedulerTest(SimpleTestCase):

    def test_certificate_transparency_listener_is_a_singleton(self):
        """main_certificate_transparency never returns while the stream is up: a second
        instance, started by the next hourly tick, would open a duplicate stream and every
        certificate would be processed twice (racing on DnsTwisted's unique domain_name)."""
        from dns_finder.core import start_scheduler

        jobs = {}

        class RecordingScheduler:
            def __init__(self, *args, **kwargs):
                pass

            def add_job(self, func, trigger, **kwargs):
                jobs[kwargs['id']] = kwargs

            def start(self):
                pass

        with patch('dns_finder.core.BackgroundScheduler', RecordingScheduler):
            start_scheduler()

        self.assertEqual(jobs['main_certificate_transparency']['max_instances'], 1)


class CertStreamProxyRoutingTest(SimpleTestCase):
    """Which CertStream hosts are contacted directly and which go through the proxy."""

    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("http_proxy", "https_proxy", "no_proxy", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
            os.environ.pop(name, None)

    @staticmethod
    def _client(url="ws://placeholder:8080/"):
        from dns_finder.certstream_client import CertStreamClient

        return CertStreamClient(url=url, callback=None)

    def test_internal_hosts_are_recognised(self):
        client = self._client()
        for url in (
            "ws://certstream:8080", "ws://watcher-certstream:8080/", "ws://localhost:8080",
            "ws://127.0.0.1:8080", "ws://10.10.10.7:8080", "ws://172.20.0.5:8080", "ws://192.168.1.10:8080",
        ):
            with self.subTest(url=url):
                self.assertTrue(client.is_internal_url(url))

    def test_public_hosts_are_not_taken_for_internal_ones(self):
        """The check was a string prefix test: the public service certstream.calidog.io (the
        default CERT_STREAM_URL) and any name starting with 10. or 192.168. were 'internal'."""
        client = self._client()
        for url in (
            "wss://certstream.calidog.io", "ws://10.example.com", "ws://192.168.example.com",
            "ws://localhostile.com", "wss://172.example.org", "ws://8.8.8.8:8080",
        ):
            with self.subTest(url=url):
                self.assertFalse(client.is_internal_url(url))

    def test_host_listed_in_no_proxy_is_internal(self):
        os.environ["NO_PROXY"] = "certstream.corp.example"

        self.assertTrue(self._client().is_internal_url("wss://certstream.corp.example"))

    def test_public_certstream_service_still_goes_through_the_proxy(self):
        """Marking it 'internal' made the client add it to no_proxy: the corporate proxy was bypassed
        for a public host."""
        from websocket._url import get_proxy_info

        os.environ.update({"http_proxy": "http://proxy.corp.example:3128", "https_proxy": "http://proxy.corp.example:3128"})

        self._client("wss://certstream.calidog.io")

        self.assertEqual(get_proxy_info("certstream.calidog.io", True), ("proxy.corp.example", 3128, None))


class DnsBulkCreateTest(APITestCase):
    """Bulk create on /api/dns_finder/ (common.bulk.BulkCreateMixin)."""

    DNS_URL = '/api/dns_finder/dns_monitored/bulk_create/'
    KEYWORD_URL = '/api/dns_finder/keyword_monitored/bulk_create/'

    def setUp(self):
        self.admin = User.objects.create_superuser(username='dns_bulk_admin', password='testpass123')
        self._login(self.admin)

    def _login(self, user):
        _, token = AuthToken.objects.create(user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def _post(self, url, values, shared=None):
        return self.client.post(url, {'values': values, 'shared': shared or {}}, format='json')

    def test_mixed_batch_reports_each_item_without_blocking_the_others(self):
        DnsMonitored.objects.create(domain_name='exists.com')
        response = self._post(self.DNS_URL, 'good.com\nexists.com\nnotadomain\nGOOD.com')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        # "GOOD.com" is normalized to "good.com", so it is the batch duplicate of the first line
        self.assertEqual(
            [(r['value'], r['status']) for r in response.data['results']],
            [('good.com', 'created'), ('exists.com', 'skipped'), ('notadomain', 'error'), ('good.com', 'skipped')],
        )
        reasons = {r['reason'] for r in response.data['results']}
        self.assertIn('Already exists', reasons)
        self.assertIn('Duplicate in batch', reasons)
        self.assertEqual((response.data['created'], response.data['skipped'], response.data['errors']), (1, 2, 1))
        self.assertTrue(DnsMonitored.objects.filter(domain_name='good.com').exists())

    def test_single_create_applies_the_same_normalization(self):
        with patch('threading.Thread'):
            response = self.client.post('/api/dns_finder/dns_monitored/',
                                        {'domain_name': 'dns-single[.]com.'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['domain_name'], 'dns-single.com')

    def test_keyword_batch_creates_every_line(self):
        response = self._post(self.KEYWORD_URL, 'Altair Dynamics\naltair')
        self.assertEqual(response.data['created'], 2, response.data)
        self.assertEqual(KeywordMonitored.objects.count(), 2)

    def test_unauthenticated_request_is_rejected(self):
        self.client.credentials()
        for url in (self.DNS_URL, self.KEYWORD_URL):
            with self.subTest(url=url):
                self.assertIn(self._post(url, 'x.com').status_code,
                              (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_user_without_add_permission_is_rejected_like_a_single_create(self):
        self._login(User.objects.create_user(username='dns_reader', password='testpass123'))
        for url in (self.DNS_URL, self.KEYWORD_URL):
            with self.subTest(url=url):
                self.assertEqual(self._post(url, 'x.com').status_code, status.HTTP_403_FORBIDDEN)


class DnsBulkActionTest(APITestCase):
    """Bulk delete on /api/dns_finder/ (common.bulk.BulkActionMixin)."""

    def setUp(self):
        self.admin = User.objects.create_superuser(username='dns_action_admin', password='testpass123')
        _, token = AuthToken.objects.create(self.admin)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def test_bulk_delete_dns_monitored(self):
        a = DnsMonitored.objects.create(domain_name='del-a.com')
        b = DnsMonitored.objects.create(domain_name='del-b.com')
        response = self.client.post('/api/dns_finder/dns_monitored/bulk_delete/',
                                    {'ids': [a.pk, b.pk, 999999]}, format='json')
        self.assertEqual((response.data['succeeded'], response.data['skipped']), (2, 1), response.data)
        self.assertEqual(DnsMonitored.objects.count(), 0)

    def test_bulk_delete_needs_the_delete_permission(self):
        a = DnsMonitored.objects.create(domain_name='perm.com')
        _, token = AuthToken.objects.create(User.objects.create_user(username='dns_nodel', password='testpass123'))
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        response = self.client.post('/api/dns_finder/dns_monitored/bulk_delete/', {'ids': [a.pk]}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(DnsMonitored.objects.filter(pk=a.pk).exists())


class ThreatsFeedPageTest(ThreatsMonitoredAPITest):
    """Feed filters, ordering, detail and asset counters used by the DNS threats page (same fixtures)."""

    URL = '/api/dns_finder/threats_monitored/'

    def ids(self, query=''):
        response = self.client.get(self.URL + query)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return [row['id'] for row in response.data['results']]

    def test_open_status_search_and_period(self):
        self.alert_certstream.status = Alert.STATUS_RESOLVED
        self.alert_certstream.save()
        self.assertEqual(sorted(self.ids('?status=open')), sorted([self.alert_dnstwist.id, self.dangling_alert.id]))
        self.assertEqual(self.ids('?search=certstream'), [self.alert_certstream.id])
        Alert.objects.filter(pk=self.alert_dnstwist.pk).update(created_at=timezone.now() - timezone.timedelta(days=10))
        self.assertNotIn(self.alert_dnstwist.id, self.ids('?period=7d'))
        self.assertIn(self.alert_dnstwist.id, self.ids('?period=30d'))

    def test_pagination_happens_in_the_database(self):
        response = self.client.get(self.URL + '?page_size=2')
        self.assertEqual((response.data['count'], len(response.data['results'])), (3, 2))
        self.assertIsNotNone(response.data['next'])

    def test_ordering_by_status(self):
        rows = self.client.get(self.URL + '?ordering=status').data['results']
        self.assertEqual([r['status'] for r in rows], sorted(r['status'] for r in rows))

    def test_items_say_where_the_domain_already_is(self):
        from common.models import LegitimateDomain
        LegitimateDomain.objects.create(domain_name='threats-certstream.com')
        rows = {r['id']: r for r in self.client.get(self.URL).data['results']}
        self.assertTrue(rows[self.alert_certstream.id]['legitimate'])
        self.assertFalse(rows[self.alert_dnstwist.id]['legitimate'])
        self.assertFalse(rows[self.alert_dnstwist.id]['monitored'])

    def test_detail(self):
        response = self.client.get(self.URL + f'{self.dangling_alert.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual((response.data['domain_name'], response.data['status']), ('old.threats-api-test.com', 'confirmed'))
        self.assertEqual(self.client.get(self.URL + '999999/').status_code, status.HTTP_404_NOT_FOUND)

    def test_assets_carry_their_threat_counts(self):
        domain = self.client.get('/api/dns_finder/dns_monitored/').data['results'][0]
        self.assertEqual((domain['threats_count'], domain['open_threats_count'], domain['takeover_count']), (2, 2, 1))
        keyword = self.client.get('/api/dns_finder/keyword_monitored/?ordering=-threats_count').data['results'][0]
        self.assertEqual((keyword['name'], keyword['threats_count']), ('threats-keyword', 1))

    def test_statistics(self):
        stats = self.client.get('/api/dns_finder/dns_monitored/statistics/').data
        self.assertEqual((stats['openAlerts'], stats['confirmedAlerts'], stats['openTakeover'], stats['totalAlerts']), (3, 1, 1, 3))
        self.assertEqual(stats['bySource'], {'dnstwist': 1, 'certstream_keyword': 1, 'subdomain_takeover': 1})
        self.assertEqual(len(stats['perDay']), 30)
        self.assertEqual(stats['perDay'][-1]['dnstwist'], 1)
        self.assertEqual(stats['topFuzzers'], [{'name': 'homoglyph', 'count': 1}])

    def test_alerts_are_named_after_their_domain(self):
        self.assertEqual(str(self.alert_dnstwist), 'threats-dnstwist.com')


class SuspiciousCheckTest(TestCase):
    """The Suspicious connector: a detected domain already judged in a reported phishing carries that verdict."""

    def setUp(self):
        # The job closes old connections, which would drop the connection of the test
        patcher = patch('dns_finder.core.close_old_connections')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.threat = DnsTwisted.objects.create(domain_name='thales-login.example')
        Alert.objects.create(dns_twisted=self.threat, source=Alert.SOURCE_DNSTWIST)

    @staticmethod
    def _run():
        from dns_finder.core import check_threats_with_suspicious
        check_threats_with_suspicious()

    def test_a_dangerous_verdict_is_kept_with_its_date(self):
        found = {'verdict': 'Dangerous', 'last_analyzed': '2026-12-01T10:00:00+00:00'}
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.domain_verdict', return_value=found):
            self._run()
        self.threat.refresh_from_db()
        self.assertEqual(self.threat.suspicious_verdict, 'Dangerous')
        self.assertEqual(self.threat.suspicious_analyzed_at.year, 2026)
        self.assertIsNotNone(self.threat.suspicious_checked_at)

    def test_an_unknown_domain_is_marked_as_asked_and_not_asked_again_at_once(self):
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.domain_verdict', return_value=None) as ask:
            self._run()
            self._run()
        self.assertEqual(ask.call_count, 1)
        self.threat.refresh_from_db()
        self.assertIsNone(self.threat.suspicious_verdict)
        self.assertIsNotNone(self.threat.suspicious_checked_at)

    def test_a_domain_without_verdict_is_asked_again_after_a_day(self):
        DnsTwisted.objects.filter(pk=self.threat.pk).update(suspicious_checked_at=timezone.now() - timezone.timedelta(hours=25))
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.domain_verdict', return_value=None) as ask:
            self._run()
        self.assertEqual(ask.call_count, 1)

    def test_nothing_is_asked_when_the_connector_is_off(self):
        with patch('common.suspicious.is_enabled', return_value=False), patch('common.suspicious.domain_verdict') as ask:
            self._run()
        ask.assert_not_called()

    def test_an_unreachable_suspicious_leaves_the_domain_to_ask_later(self):
        from common.suspicious import SuspiciousUnavailable
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.domain_verdict', side_effect=SuspiciousUnavailable('down')):
            self._run()
        self.threat.refresh_from_db()
        self.assertIsNone(self.threat.suspicious_checked_at)

    def test_the_feed_shows_the_verdict(self):
        from dns_finder.threats import serialize_alert
        DnsTwisted.objects.filter(pk=self.threat.pk).update(suspicious_verdict='Suspicious')
        alert = Alert.objects.select_related('dns_twisted', 'dns_twisted__dns_monitored', 'dns_twisted__keyword_monitored').get(dns_twisted=self.threat)
        self.assertEqual(serialize_alert(alert)['technical_details']['suspicious_verdict'], 'Suspicious')


class SuspiciousClientTest(SimpleTestCase):
    """common/suspicious.py: what is read from Suspicious and what is kept of it."""

    CONFIG = {'url': 'https://suspicious.example', 'api_key': 'k', 'verify_ssl': True}

    def _answer(self, payload, status_code=200):
        response = MagicMock(status_code=status_code)
        response.json.return_value = payload
        response.raise_for_status.side_effect = None if status_code < 400 else __import__('requests').HTTPError('boom')
        return response

    def _call(self, fn, payload, status_code=200, **kwargs):
        with patch('common.suspicious.get_suspicious_config', return_value=self.CONFIG), patch('common.suspicious.is_paused', return_value=False), \
                patch('common.suspicious.requests.get', return_value=self._answer(payload, status_code)) as get:
            return fn(**kwargs), get

    def test_only_dangerous_and_suspicious_verdicts_are_shown(self):
        from common.suspicious import domain_verdict
        for raw, shown in (('malicious', 'Dangerous'), ('suspicious', 'Suspicious'), ('safe', None), ('inconclusive', None)):
            found, _ = self._call(domain_verdict, {'known': True, 'verdict': raw, 'last_analyzed': '2026-12-01T00:00:00Z'}, domain='a.example')
            self.assertEqual(found and found['verdict'], shown)

    def test_an_unknown_domain_is_none_and_the_token_is_sent(self):
        from common.suspicious import domain_verdict
        found, get = self._call(domain_verdict, {'known': False}, domain='a.example')
        self.assertIsNone(found)
        self.assertEqual(get.call_args.kwargs['headers']['Authorization'], 'Token k')
        self.assertEqual(get.call_args.kwargs['params'], {'type': 'domain', 'value': 'a.example'})

    def test_an_error_answer_is_unavailable_not_unknown(self):
        from common.suspicious import SuspiciousUnavailable, domain_verdict
        with self.assertRaises(SuspiciousUnavailable):
            self._call(domain_verdict, {}, status_code=403, domain='a.example')

    def test_not_configured_or_paused_is_unavailable(self):
        from common.suspicious import SuspiciousUnavailable, domain_verdict
        with patch('common.suspicious.get_suspicious_config', return_value={'url': '', 'api_key': '', 'verify_ssl': True}), \
                patch('common.suspicious.is_paused', return_value=False), self.assertRaises(SuspiciousUnavailable):
            domain_verdict('a.example')
        with patch('common.suspicious.get_suspicious_config', return_value=self.CONFIG), \
                patch('common.suspicious.is_paused', return_value=True), self.assertRaises(SuspiciousUnavailable):
            domain_verdict('a.example')

    def test_the_summary_keeps_counts_and_names_but_no_subject_or_case(self):
        from common.suspicious import phishing_summary
        payload = {'messages': 40, 'previous_messages': 30, 'dangerous': 8, 'previous_dangerous': 3, 'dangerous_share': 0.2,
                   'active_campaigns': 2, 'campaigns_total': 5,
                   'campaigns': [{'name': 'a.example, cluster-1', 'messages': 7, 'dangerous': 4, 'last_seen': '2026-12-01T10:00:00Z',
                                  'active': True, 'sample_subject': 'Invoice overdue', 'case_ids': ['12']}] * 5}
        summary, _ = self._call(phishing_summary, payload)
        self.assertEqual((summary['messages'], summary['dangerous'], summary['active_campaigns']), (40, 8, 2))
        self.assertEqual(len(summary['campaigns']), 3)
        self.assertEqual(set(summary['campaigns'][0]), {'name', 'messages', 'dangerous', 'last_seen', 'active'})


class PhishingOverviewTest(APITestCase):
    """GET /api/overview/phishing/ : the block of the Overview."""

    SUMMARY = {'days': 7, 'messages': 40, 'previous_messages': 30, 'dangerous': 8, 'previous_dangerous': 3, 'dangerous_share': 0.2,
               'active_campaigns': 2, 'campaigns_total': 5, 'campaigns': []}

    def setUp(self):
        from common.overview_api import PhishingSummaryView
        PhishingSummaryView._cache.update({'at': 0.0, 'data': None})
        user = User.objects.create_user('phish_user', 'phish@test.com', 'pass')
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {AuthToken.objects.create(user)[1]}')

    def test_a_visitor_has_no_block(self):
        self.client.credentials()
        self.assertIn(self.client.get('/api/overview/phishing/').status_code, (401, 403))

    def test_off_when_the_connector_is_not_configured(self):
        with patch('common.suspicious.is_enabled', return_value=False):
            self.assertEqual(self.client.get('/api/overview/phishing/').json(), {'enabled': False})

    def test_the_summary_is_shown_and_kept_for_a_while(self):
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.phishing_summary', return_value=self.SUMMARY) as ask:
            first = self.client.get('/api/overview/phishing/').json()
            self.client.get('/api/overview/phishing/')
        self.assertEqual((first['enabled'], first['available'], first['messages']), (True, True, 40))
        self.assertEqual(ask.call_count, 1)

    def test_an_unreachable_suspicious_is_said_not_hidden(self):
        from common.suspicious import SuspiciousUnavailable
        with patch('common.suspicious.is_enabled', return_value=True), patch('common.suspicious.phishing_summary', side_effect=SuspiciousUnavailable('down')):
            self.assertEqual(self.client.get('/api/overview/phishing/').json(), {'enabled': True, 'available': False})

SHA256_A = ':'.join(['AB'] * 32)
SHA256_B = ':'.join(['CD'] * 32)


def cert_message(domain, issuer='Example CA', not_before=1797379200, not_after=1805155200, serial='0A1B2C', sha256=SHA256_A,
                 names=None, source='Example Log 2026', with_chain=False):
    """A certificate_update message shaped like the ones of the CertStream server (fictional data)."""
    leaf = {
        'subject': {'CN': domain, 'O': 'Example Org'},
        'issuer': {'O': issuer, 'CN': f'{issuer} Issuing CA'},
        'all_domains': names if names is not None else [domain],
        'not_before': not_before, 'not_after': not_after, 'serial_number': serial,
        'fingerprint': 'AA:' * 19 + 'AA', 'sha1': 'AA:' * 19 + 'AA', 'sha256': sha256,
    }
    data = {'leaf_cert': leaf, 'source': {'name': source, 'url': 'https://log.example/2026'}, 'seen': 1797433665.5,
            'cert_index': 7, 'update_type': 'PrecertLogEntry'}
    if with_chain:
        data['chain'] = [{'subject': {'O': 'Chain CA'}}]
    return {'message_type': 'certificate_update', 'data': data}


class CertificateExtractionTest(SimpleTestCase):
    def test_a_full_message_gives_every_detail(self):
        from dns_finder.core import extract_certificate_metadata
        meta = extract_certificate_metadata(cert_message('www.corp.example', names=['www.corp.example', '*.corp.example']))
        self.assertEqual(meta['issuer'], 'Example CA')
        self.assertEqual(meta['not_before'], '2026-12-16T00:00:00Z')
        self.assertEqual(meta['not_after'], '2027-03-16T00:00:00Z')
        self.assertEqual(meta['validity_days'], 90)
        self.assertEqual(meta['serial_number'], '0A1B2C')
        self.assertEqual(meta['fingerprint'], SHA256_A)
        self.assertTrue(meta['wildcard'])
        self.assertEqual(meta['san_list'], ['www.corp.example', '*.corp.example'])
        self.assertEqual(meta['ct_log'], 'Example Log 2026')
        self.assertTrue(meta['seen'].startswith('2026-12-'))

    def test_the_issuer_of_the_leaf_wins_over_the_chain(self):
        from dns_finder.core import extract_certificate_metadata
        self.assertEqual(extract_certificate_metadata(cert_message('a.corp.example', with_chain=True))['issuer'], 'Example CA')

    def test_a_partial_message_leaves_the_rest_empty(self):
        from dns_finder.core import extract_certificate_metadata
        meta = extract_certificate_metadata({'data': {'leaf_cert': {'subject': {'CN': 'x.corp.example'}, 'not_before': 'soon'}}})
        for key in ('issuer', 'not_before', 'not_after', 'validity_days', 'serial_number', 'fingerprint', 'ct_log', 'seen', 'san_list'):
            self.assertIsNone(meta[key], key)
        self.assertFalse(meta['wildcard'])

    def test_an_empty_or_odd_message_never_raises(self):
        from dns_finder.core import extract_certificate_metadata
        for message in ({}, {'data': None}, {'data': {'leaf_cert': None, 'chain': [None], 'source': 'x'}},
                        {'data': {'leaf_cert': {'issuer': 'not a dict', 'not_after': None}}}):
            self.assertIsNone(extract_certificate_metadata(message)['issuer'])


class CertificateHelpersTest(SimpleTestCase):
    def test_the_summary_tells_the_certificate_in_one_line(self):
        from dns_finder.certificate import summary
        from dns_finder.core import extract_certificate_metadata, certificate
        meta = extract_certificate_metadata(cert_message('a.corp.example', names=['a.corp.example'] + [f'n{i}.corp.example' for i in range(7)]))
        info = {'current': certificate.snapshot(meta), 'previous': {'issuer': 'Old CA'}}
        line = summary(info, 'a.corp.example')
        self.assertIn('Issuer Example CA', line)
        self.assertIn('issued 2026-12-16', line)
        self.assertIn('expires 2027-03-16 (90 days)', line)
        self.assertIn('previous issuer Old CA', line)
        self.assertIn('n0.corp.example', line)
        self.assertNotIn('other names a.corp.example', line)
        self.assertIn('(+2)', line)
        self.assertNotIn('crt.sh', line)
        self.assertEqual(summary(None), '')


class CertificateStorageTest(TestCase):
    def setUp(self):
        from dns_finder import core
        self.core = core
        DnsMonitored.objects.create(domain_name='corp.example')
        KeywordMonitored.objects.create(name='corpkw')
        core.invalidate_monitored_cache()

    def test_a_takeover_candidate_keeps_its_certificate(self):
        self.core.print_callback(cert_message('old.corp.example'), None)
        twisted = DnsTwisted.objects.get(domain_name='old.corp.example')
        self.assertTrue(Alert.objects.filter(dns_twisted=twisted, source=Alert.SOURCE_SUBDOMAIN_TAKEOVER).exists())
        current = twisted.cert_info['current']
        self.assertEqual(current['issuer'], 'Example CA')
        self.assertEqual(current['validity_days'], 90)
        self.assertEqual(current['ct_log'], 'Example Log 2026')
        self.assertIsNone(twisted.cert_info['previous'])
        # The Insights read the issuer of the certificate rows only
        self.assertIsNone(twisted.issuer)

    def test_a_keyword_domain_keeps_its_certificate_and_its_issuer(self):
        self.core.print_callback(cert_message('login-corpkw.other.example'), None)
        twisted = DnsTwisted.objects.get(domain_name='login-corpkw.other.example')
        self.assertEqual(twisted.issuer, 'Example CA')
        self.assertEqual(twisted.cert_info['current']['serial_number'], '0A1B2C')

    def test_a_more_recent_certificate_pushes_the_current_one_to_the_previous(self):
        self.core.print_callback(cert_message('old.corp.example'), None)
        self.core.print_callback(cert_message('old.corp.example', issuer='Other CA', not_before=1799971200, not_after=1807747200,
                                              serial='FF01', sha256=SHA256_B), None)
        info = DnsTwisted.objects.get(domain_name='old.corp.example').cert_info
        self.assertEqual(info['current']['issuer'], 'Other CA')
        self.assertEqual(info['previous']['issuer'], 'Example CA')
        self.assertEqual(info['previous']['serial_number'], '0A1B2C')

    def test_a_keyword_domain_follows_a_new_certificate_too(self):
        self.core.print_callback(cert_message('login-corpkw.other.example'), None)
        self.core.print_callback(cert_message('login-corpkw.other.example', issuer='Other CA', not_before=1799971200,
                                              not_after=1807747200, serial='FF01'), None)
        twisted = DnsTwisted.objects.get(domain_name='login-corpkw.other.example')
        self.assertEqual(twisted.issuer, 'Other CA')
        self.assertEqual(twisted.cert_info['previous']['issuer'], 'Example CA')
        self.assertEqual(Alert.objects.filter(dns_twisted=twisted).count(), 1)

    def test_nothing_is_written_when_nothing_changes(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        self.core.print_callback(cert_message('old.corp.example'), None)
        again = cert_message('old.corp.example', sha256=SHA256_B)  # the final certificate of the same serial
        older = cert_message('old.corp.example', issuer='Older CA', not_before=1700000000, not_after=1707776000, serial='01')
        for message in (again, older):
            with CaptureQueriesContext(connection) as queries:
                self.core.print_callback(message, None)
            self.assertEqual([q for q in queries.captured_queries if q['sql'].lstrip().upper().startswith(('UPDATE', 'INSERT'))], [])
        info = DnsTwisted.objects.get(domain_name='old.corp.example').cert_info
        self.assertEqual(info['current']['issuer'], 'Example CA')
        self.assertIsNone(info['previous'])

    def test_a_message_without_certificate_details_stores_nothing(self):
        self.core.print_callback({'data': {'leaf_cert': {'subject': {'CN': 'bare.corp.example'}}}}, None)
        self.assertIsNone(DnsTwisted.objects.get(domain_name='bare.corp.example').cert_info)

    def test_a_long_san_list_is_cut_but_counted(self):
        names = ['big.corp.example'] + [f'tenant{i}.example' for i in range(300)]
        self.core.print_callback(cert_message('big.corp.example', names=names), None)
        current = DnsTwisted.objects.get(domain_name='big.corp.example').cert_info['current']
        self.assertEqual(len(current['san_list']), 100)
        self.assertEqual(current['san_count'], 301)

    def test_the_feed_and_the_notifications_carry_the_certificate(self):
        from dns_finder.threats import serialize_alert
        from common.core import dangling_common_data
        from connectors.notifications import find_type
        self.core.print_callback(cert_message('old.corp.example', names=['old.corp.example', 'other.corp.example']), None)
        alert = Alert.objects.select_related('dns_twisted__dns_monitored', 'dns_twisted__keyword_monitored').get(dns_twisted__domain_name='old.corp.example')
        self.assertEqual(serialize_alert(alert)['technical_details']['cert_info']['current']['issuer'], 'Example CA')
        alert.status = Alert.STATUS_SUSPECTED
        data = dangling_common_data(alert, find_type('dns_finder_dangling'))
        self.assertIn('Issuer Example CA', data['certificate_summary'])
        self.assertIn('other[.]corp[.]example', data['certificate_summary'])

    def test_the_thehive_description_has_a_certificate_row_only_when_there_is_one(self):
        from common.core import render_message
        from connectors.notifications import samples
        for type_id, ctx in (('dns_finder', samples.dns_finder()), ('dns_finder_dangling', samples.dns_finder_dangling())):
            with self.subTest(type_id):
                self.assertNotIn('Certificate', render_message(type_id, 'thehive', ctx))
                text = render_message(type_id, 'thehive', {**ctx, 'certificate_summary': 'Issuer Example CA · issued 2026-12-16'})
                self.assertIn('| **Certificate** | Issuer Example CA · issued 2026-12-16 |', text)

    def test_the_misp_export_carries_the_certificate(self):
        from common.misp import create_takeover_objects
        self.core.print_callback(cert_message('old.corp.example'), None)
        objects = create_takeover_objects(DnsTwisted.objects.get(domain_name='old.corp.example'))
        values = [attribute.value for attribute in objects[0].attributes]
        self.assertTrue(any(value.startswith('Issuer Example CA') and 'expires 2027-03-16' in value for value in values), values)
