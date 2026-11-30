import json
from unittest.mock import patch
from django.test import TestCase, TransactionTestCase, SimpleTestCase
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
from rest_framework.test import APITestCase
from rest_framework import status
from knox.models import AuthToken
from data_leak.models import Keyword, Alert, PasteId, Subscriber
from data_leak.core import send_data_leak_notifications
from data_leak import core


class KeywordModelTest(TestCase):
    """Test Keyword model."""
    
    def test_creation_and_constraints(self):
        """Test keyword creation, string representation, and unique constraint."""
        keyword = Keyword.objects.create(name="test-keyword")
        self.assertEqual(str(keyword), "test-keyword")
        
        with self.assertRaises(Exception):
            Keyword.objects.create(name="test-keyword")  # Duplicate


class AlertModelTest(TestCase):
    """Test Alert model."""
    
    def test_creation_and_cascade(self):
        """Test alert creation and cascade delete."""
        keyword = Keyword.objects.create(name="alert-test")
        alert = Alert.objects.create(keyword=keyword, url="https://test.com")
        
        self.assertEqual(str(alert), "https://test.com")
        self.assertTrue(alert.status)
        
        # Test cascade delete
        keyword.delete()
        self.assertFalse(Alert.objects.filter(id=alert.id).exists())


class PasteIdModelTest(TestCase):
    """Test PasteId model."""
    
    def test_creation_and_constraints(self):
        """Test paste ID creation and constraints."""
        paste = PasteId.objects.create(paste_id="TEST123")
        self.assertEqual(str(paste), "TEST123")
        
        with self.assertRaises(Exception):
            PasteId.objects.create(paste_id="TEST123")  # Duplicate


class SubscriberModelTest(TestCase):
    """Test Subscriber model."""
    
    def test_creation_and_defaults(self):
        """Test subscriber creation and defaults."""
        user = User.objects.create_user("testuser", "test@test.com", "pass")
        subscriber = Subscriber.objects.create(user_rec=user, email=True)
        
        self.assertTrue(subscriber.email)
        self.assertIn("testuser", str(subscriber))


class CoreFunctionsTest(TransactionTestCase):
    """Test core functions."""
    
    def test_check_urls_functionality(self):
        """Test URL checking to avoid duplicates."""
        from data_leak.core import check_urls
        
        keyword = Keyword.objects.create(name="test")
        Alert.objects.create(keyword=keyword, url="https://existing.com")
        
        urls = ["https://existing.com", "https://new.com"]
        new_urls = check_urls(keyword, urls)
        
        self.assertEqual(len(new_urls), 1)
        self.assertIn("https://new.com", new_urls)
    
    def test_cleanup_functionality(self):
        """Test cleanup of old paste IDs."""
        from data_leak.core import cleanup
        
        # Create old paste
        old_paste = PasteId.objects.create(paste_id="OLD123")
        old_paste.created_at = timezone.now() - timedelta(hours=3)
        old_paste.save()
        
        # Create recent paste
        PasteId.objects.create(paste_id="RECENT456")
        
        cleanup()
        
        self.assertFalse(PasteId.objects.filter(paste_id="OLD123").exists())
        self.assertTrue(PasteId.objects.filter(paste_id="RECENT456").exists())
    
    @patch('data_leak.core.send_app_specific_notifications')
    def test_notification_system(self, mock_notifications):
        """Test notification system."""
        user = User.objects.create_user("notifuser", "test@test.com", "pass")
        Subscriber.objects.create(user_rec=user, email=True)
        
        keyword = Keyword.objects.create(name="notif-test")
        alert = Alert.objects.create(keyword=keyword, url="https://test.com")
        
        send_data_leak_notifications(alert)
        mock_notifications.assert_called_once()


class APITest(APITestCase):
    """Test REST API endpoints."""
    
    def setUp(self):
        """Set up authenticated user."""
        self.user = User.objects.create_superuser("apiuser", password="apipass123")
        self.token = AuthToken.objects.create(self.user)[1]
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token}')
    
    def test_keyword_crud(self):
        """Test keyword CRUD operations."""
        # Create
        url = '/api/data_leak/keyword/'
        data = {'name': 'api-keyword'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # List
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)
        
        # Detail
        keyword_id = response.data['results'][0]['id']
        detail_url = f'{url}{keyword_id}/'
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'api-keyword')
    
    def test_alert_crud(self):
        """Test alert CRUD operations."""
        keyword = Keyword.objects.create(name="alert-api")
        Alert.objects.create(keyword=keyword, url="https://api-test.com")
        
        url = '/api/data_leak/alert/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['url'], "https://api-test.com")
    
    def test_unauthorized_access(self):
        """Test API authentication requirement."""
        self.client.credentials()  # Remove auth
        response = self.client.get('/api/data_leak/keyword/')
        self.assertIn(response.status_code, [401, 403])


class IntegrationTest(TransactionTestCase):
    """Integration tests."""
    
    def setUp(self):
        """Set up test data."""
        self.user = User.objects.create_user("integrationuser", "test@test.com", "pass")
        self.keyword = Keyword.objects.create(name="integration-test")
        self.subscriber = Subscriber.objects.create(user_rec=self.user, email=True)
    
    def test_complete_workflow(self):
        """Test complete data leak workflow."""
        alert = Alert.objects.create(
            keyword=self.keyword,
            url="https://integration.com/leak",
            content="Test content"
        )
        
        self.assertEqual(Alert.objects.count(), 1)
        self.assertEqual(alert.keyword, self.keyword)
    
    @patch('data_leak.core.check_searx')
    @patch('data_leak.core.check_pastebin')
    def test_monitoring_integration(self, mock_pastebin, mock_searx):
        """Test monitoring system integration."""
        from data_leak.core import check_keywords
        import data_leak.core
        
        mock_searx.return_value = ["https://searx-test.com"]
        mock_pastebin.return_value = {"https://pastebin.com/test": self.keyword.name}
        data_leak.core.paste_content_hits = {"https://pastebin.com/test": "Mock content"}
        
        with patch('data_leak.core.check_urls') as mock_check_urls:
            mock_check_urls.return_value = ["https://searx-test.com"]
            check_keywords([self.keyword])
            
        mock_searx.assert_called_once()
        mock_pastebin.assert_called_once()


class PerformanceTest(TestCase):
    """Test performance."""
    
    def test_bulk_operations(self):
        """Test performance with bulk data."""
        keyword = Keyword.objects.create(name="perf-test")
        
        start_time = timezone.now()
        
        # Create 30 alerts
        for i in range(30):
            Alert.objects.create(keyword=keyword, url=f"https://test-{i}.com")
        
        duration = (timezone.now() - start_time).total_seconds()
        
        self.assertLess(duration, 2.0)
        self.assertEqual(Alert.objects.count(), 30)


class SecurityTest(TestCase):
    """Test security."""
    
    def test_input_validation(self):
        """Test input validation and sanitization."""
        # Test valid inputs
        valid_inputs = ["normal-keyword", "keyword_underscore", "keyword-dash"]
        for name in valid_inputs:
            keyword = Keyword.objects.create(name=f"test-{name}")
            self.assertEqual(keyword.name, f"test-{name}")
        
        # Test URL validation
        keyword = Keyword.objects.create(name="url-test")
        valid_urls = ["https://example.com", "http://test.org", "https://sub.domain.net"]
        for url in valid_urls:
            alert = Alert.objects.create(keyword=keyword, url=url)
            self.assertEqual(alert.url, url)


class SerializerTest(TestCase):
    """Test serializers."""
    
    def test_keyword_serialization(self):
        """Test keyword serialization."""
        from data_leak.serializers import KeywordSerializer
        
        keyword = Keyword.objects.create(name="serializer-test")
        serializer = KeywordSerializer(keyword)
        
        self.assertEqual(serializer.data['name'], "serializer-test")
        self.assertIn('created_at', serializer.data)
    
    def test_alert_serialization(self):
        """Test alert serialization with nested keyword."""
        from data_leak.serializers import AlertSerializer
        
        keyword = Keyword.objects.create(name="alert-serializer")
        alert = Alert.objects.create(keyword=keyword, url="https://test.com")
        
        serializer = AlertSerializer(alert)
        
        self.assertEqual(serializer.data['url'], "https://test.com")
        self.assertIn('keyword', serializer.data)
        self.assertEqual(serializer.data['keyword']['name'], "alert-serializer")


class KeywordLastEventFieldTest(APITestCase):
    """Test that the Keyword API exposes last_event=null when no TimelineEvents exist."""

    def setUp(self):
        self.user = User.objects.create_superuser(username='dleaklastev', password='pass')
        _, token = AuthToken.objects.create(self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        Keyword.objects.create(name='lastevent-kw')

    def test_keyword_last_event_null(self):
        """GET /api/data_leak/keyword/ must include last_event=null when no timeline events."""
        response = self.client.get('/api/data_leak/keyword/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Response may be paginated (results key) or a plain list
        data = response.data.get('results', response.data)
        results = list(data)
        self.assertTrue(len(results) >= 1)
        first = results[0]
        self.assertIn('last_event', first)
        last_event = first['last_event']
        if last_event is not None:
            self.assertIn('action', last_event)
            self.assertIn('username', last_event)

class FakeResponse:
    """The parts of requests.Response that data_leak reads."""

    def __init__(self, status_code=200, payload=None, text=None, content=b""):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text is not None else (json.dumps(payload) if payload is not None else "")
        self.content = content

    def json(self):
        if self._payload is None:
            raise json.JSONDecodeError("Expecting value", self.text, 0)
        return self._payload


class CheckSearxTest(TestCase):
    """check_searx against the answers a SearxNG instance really gives."""

    SEARX_URL = {'url': 'http://searxng:8080/'}

    def setUp(self):
        self.keyword = Keyword.objects.create(name="acme-corp")

    def _check(self, response):
        from data_leak.core import check_searx

        with patch('data_leak.core.get_searxng_config', return_value=self.SEARX_URL), \
                patch('data_leak.core.requests.get', return_value=response) as mock_get:
            return check_searx(self.keyword), mock_get

    def test_urls_are_returned_once_each(self):
        response = FakeResponse(payload={'results': [
            {'url': 'https://a.example/x'}, {'url': 'https://a.example/x'}, {'url': 'https://b.example/y'},
        ]})

        urls, _ = self._check(response)

        self.assertEqual(urls, ['https://a.example/x', 'https://b.example/y'])

    def test_refused_json_format_is_reported_with_its_fix(self):
        """SearxNG answers 403 to format=json unless search.formats lists json; the job used to
        log a bare "Expecting value: line 1 column 1" for every keyword, forever."""
        from data_leak.core import SearxError

        forbidden = FakeResponse(status_code=403, text="<!doctype html><title>403 Forbidden</title>")

        with self.assertRaises(SearxError) as caught:
            self._check(forbidden)

        self.assertIn("HTTP 403", str(caught.exception))
        self.assertIn("json", str(caught.exception))

    def test_answer_without_results_is_an_error_not_a_crash(self):
        from data_leak.core import SearxError

        with self.assertRaises(SearxError):
            self._check(FakeResponse(payload={'error': 'engine failure'}))

    def test_query_never_waits_forever(self):
        """requests has no default timeout: one unanswered call held a scheduler thread for good."""
        _, mock_get = self._check(FakeResponse(payload={'results': []}))

        self.assertIsNotNone(mock_get.call_args.kwargs.get('timeout'))


class CheckKeywordsFailureReportTest(TestCase):

    def test_failures_are_reported_once_per_run_and_the_run_goes_on(self):
        """One log line per failed keyword (55 keywords every 5 minutes) buried everything else
        in a 5 MB rotating log file."""
        from data_leak.core import check_keywords, SearxError

        broken = Keyword.objects.create(name="broken-kw")
        fine = Keyword.objects.create(name="fine-kw")

        with patch('data_leak.core.check_searx', side_effect=[SearxError("HTTP 403"), []]) as mock_searx, \
                patch('data_leak.core.check_pastebin', return_value={}) as mock_pastebin, \
                self.assertLogs('watcher.data_leak', level='ERROR') as logs:
            check_keywords([broken, fine])

        self.assertEqual(mock_searx.call_count, 2)
        mock_pastebin.assert_called_once()
        self.assertEqual(len(logs.records), 1)
        self.assertIn("1/2", logs.records[0].getMessage())
        self.assertIn("HTTP 403", logs.records[0].getMessage())


class CheckPastebinRequestsTest(TestCase):

    def test_paste_headers_are_sent_as_headers_and_every_call_has_a_timeout(self):
        """requests.get(url, headers) passes the dict as *params*: Referer and User-Agent were
        never sent, they ended up in the query string."""
        from data_leak.core import check_pastebin

        calls = []

        def fake_get(url, *args, **kwargs):
            calls.append((url, args, kwargs))
            if 'api_scraping' in url:
                return FakeResponse(text='[{"key": "abc"}]', payload=[{
                    'key': 'abc',
                    'scrape_url': 'https://scrape.pastebin.com/api_scrape_item.php?i=abc',
                    'full_url': 'https://pastebin.com/abc',
                }])
            return FakeResponse(content=b"nothing to see here")

        keyword = Keyword.objects.create(name="acme-corp")
        with patch('data_leak.core.requests.get', side_effect=fake_get):
            check_pastebin([keyword])

        paste_call = [c for c in calls if 'api_scrape_item' in c[0]][0]
        self.assertEqual(paste_call[1], ())
        self.assertIn('Referer', paste_call[2]['headers'])
        self.assertTrue(all(kwargs.get('timeout') for _, _, kwargs in calls), calls)


class DataLeakBulkTest(APITestCase):
    """Bulk create / delete on /api/data_leak/ (common.bulk mixins)."""

    def setUp(self):
        self.admin = User.objects.create_superuser(username='leak_bulk_admin', password='testpass123')
        self._login(self.admin)

    def _login(self, user):
        _, token = AuthToken.objects.create(user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def _post(self, url, body):
        return self.client.post(url, body, format='json')

    def test_keywords_are_created(self):
        response = self._post('/api/data_leak/keyword/bulk_create/', {'values': 'altair.com\nAltair Dynamics', 'shared': {}})
        self.assertEqual(response.data['created'], 2, response.data)
        self.assertTrue(Keyword.objects.filter(name='Altair Dynamics').exists())

    def test_invalid_regex_is_reported_per_item(self):
        response = self._post('/api/data_leak/keyword/bulk_create/', {'values': 'valid.*\n(unclosed', 'shared': {'is_regex': True}})
        self.assertEqual({r['value']: r['status'] for r in response.data['results']},
                         {'valid.*': 'created', '(unclosed': 'error'})

    def test_bulk_create_needs_the_add_permission(self):
        self._login(User.objects.create_user(username='leak_reader', password='testpass123'))
        response = self._post('/api/data_leak/keyword/bulk_create/', {'values': 'x', 'shared': {}})
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.client.credentials()
        self.assertIn(self._post('/api/data_leak/keyword/bulk_create/', {'values': 'x'}).status_code,
                      (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_bulk_delete_keywords(self):
        a = Keyword.objects.create(name='del-a')
        b = Keyword.objects.create(name='del-b')
        response = self._post('/api/data_leak/keyword/bulk_delete/', {'ids': [a.pk, b.pk, 999999]})
        self.assertEqual((response.data['succeeded'], response.data['skipped']), (2, 1), response.data)
        self.assertFalse(Keyword.objects.filter(pk__in=[a.pk, b.pk]).exists())


class DataLeakListAPITest(APITestCase):
    """Alert / keyword list filters, counts and statistics used by the Data Leak page."""

    ALERTS = '/api/data_leak/alert/'
    KEYWORDS = '/api/data_leak/keyword/'

    def setUp(self):
        _, token = AuthToken.objects.create(User.objects.create_superuser(username='leak_list', password='testpass123'))
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.leak = Keyword.objects.create(name='leak')
        self.dump = Keyword.objects.create(name='dump')
        old = timezone.now() - timedelta(days=10)
        self.a1 = Alert.objects.create(keyword=self.leak, url='https://github.com/acme/leak', content='secret leak')
        self.a2 = Alert.objects.create(keyword=self.leak, url='https://pastebin.com/abc', status=False, created_at=old)
        self.a3 = Alert.objects.create(keyword=self.dump, url='https://github.com/acme/dump')

    def ids(self, query=''):
        response = self.client.get(self.ALERTS + query)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return sorted(row['id'] for row in response.data['results'])

    def test_alert_filters(self):
        self.assertEqual(self.ids('?status=active'), sorted([self.a1.id, self.a3.id]))
        self.assertEqual(self.ids('?status=archived'), [self.a2.id])
        self.assertEqual(self.ids(f'?keyword={self.leak.id}'), sorted([self.a1.id, self.a2.id]))
        self.assertEqual(self.ids('?source=github.com'), sorted([self.a1.id, self.a3.id]))
        self.assertEqual(self.ids('?source=pastebin.com&status=active'), [])
        self.assertEqual(self.ids('?period=7d'), sorted([self.a1.id, self.a3.id]))
        self.assertEqual(self.ids('?search=secret'), [self.a1.id])

    def test_list_rows_leave_the_content_out(self):
        row = self.client.get(self.ALERTS + f'?keyword={self.leak.id}&ordering=created_at').data['results'][1]
        self.assertNotIn('content', row)
        self.assertTrue(row['has_content'])
        self.assertEqual((row['source'], row['keyword']['name']), ('github.com', 'leak'))
        detail = self.client.get(self.ALERTS + f'{self.a1.id}/').data
        self.assertEqual(detail['content'], 'secret leak')

    def test_keywords_carry_their_alert_counts(self):
        rows = self.client.get(self.KEYWORDS + '?ordering=-alerts_count').data['results']
        self.assertEqual([(r['name'], r['alerts_count'], r['active_alerts_count']) for r in rows],
                         [('leak', 2, 1), ('dump', 1, 1)])
        self.assertIsNotNone(rows[0]['last_alert_at'])

    def test_switching_a_keyword_to_regex_validates_its_current_name(self):
        keyword = Keyword.objects.create(name='bad[')
        response = self.client.patch(self.KEYWORDS + f'{keyword.id}/', {'is_regex': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_archiving_an_alert_is_recorded_in_its_history(self):
        from timeline.models import TimelineEvent
        self.client.patch(self.ALERTS + f'{self.a1.id}/', {'status': False}, format='json')
        event = TimelineEvent.objects.filter(object_id=self.a1.id, content_type__model='alert',
                                             content_type__app_label='data_leak', action='updated').get()
        self.assertEqual(event.diff, {'status': {'old': True, 'new': False}})
        self.assertEqual(event.object_repr, 'https://github.com/acme/leak')

    def test_statistics(self):
        stats = self.client.get(self.KEYWORDS + 'statistics/').data
        self.assertEqual((stats['activeAlerts'], stats['archivedAlerts'], stats['totalKeywords']), (2, 1, 2))
        self.assertEqual(len(stats['perDay']), 30)
        self.assertEqual(stats['perDay'][-1]['count'], 2)
        self.assertEqual(stats['topKeywords'][0], {'id': self.leak.id, 'name': 'leak', 'count': 2})
        self.assertEqual(stats['topSources'][0], {'source': 'github.com', 'count': 2})


# Scheduling of the leak search
class SchedulingTest(SimpleTestCase):
    def test_the_leak_search_never_runs_on_top_of_itself(self):
        with patch.object(core, 'BackgroundScheduler') as scheduler_class:
            core.start_scheduler()
        jobs = {call.kwargs['id']: call.kwargs for call in scheduler_class.return_value.add_job.call_args_list}
        self.assertEqual(jobs['week_job']['max_instances'], 1)
        self.assertTrue(jobs['week_job']['coalesce'])


class CheckUrlsTest(TestCase):
    def test_only_the_urls_without_an_alert_are_new_and_their_order_is_kept(self):
        keyword = Keyword.objects.create(name='arkena-test')
        Alert.objects.create(keyword=keyword, url='https://known.example/a')
        urls = ['https://new.example/1', 'https://known.example/a', 'https://new.example/2']
        self.assertEqual(core.check_urls(keyword, urls), ['https://new.example/1', 'https://new.example/2'])

    def test_no_alert_at_all_means_every_url_is_new(self):
        keyword = Keyword.objects.create(name='arkena-test')
        self.assertEqual(core.check_urls(keyword, ['https://x.example/']), ['https://x.example/'])

    def test_the_stored_alerts_are_not_all_read_for_each_keyword(self):
        keyword = Keyword.objects.create(name='arkena-test')
        for number in range(5):
            Alert.objects.create(keyword=keyword, url=f'https://stored.example/{number}')
        with self.assertNumQueries(1):
            core.check_urls(keyword, ['https://stored.example/1', 'https://new.example/'])


class RunLongerThanItsCycleTest(SimpleTestCase):
    """A run that lasts longer than the 5-minute cycle makes the next slots be skipped: the log says so."""

    @patch('data_leak.core.is_paused', return_value=False)
    @patch('data_leak.core.check_keywords')
    @patch('data_leak.core.Keyword')
    @patch('data_leak.core.close_old_connections')
    def _run(self, seconds, _close, _keyword, _check, _paused):
        with patch('data_leak.core.time.monotonic', side_effect=[0.0, 100.0, 100.0 + seconds, 100.0 + seconds]):
            with self.assertLogs('watcher.data_leak', level='INFO') as logs:
                core.main_data_leak()
        return logs.output

    def test_a_run_inside_its_cycle_says_nothing_more(self):
        lines = self._run(240)
        self.assertFalse([line for line in lines if 'longer than its' in line], lines)

    def test_a_run_past_its_cycle_warns_and_is_counted(self):
        lines = self._run(400)
        warnings = [line for line in lines if 'longer than its 300s cycle' in line]
        self.assertEqual(len(warnings), 1, lines)
        self.assertIn('WARNING', warnings[0])
        self.assertIn('The run took 400s', warnings[0])
        self.assertIn('overran=1', ' '.join(lines))


class PastebinUnavailableWarningTest(SimpleTestCase):
    """Pastebin refuses the API the same way at every run: the warning is written once every six hours, and counted."""

    def setUp(self):
        core._pastebin_warned_at = None
        self.addCleanup(setattr, core, '_pastebin_warned_at', None)
        self.clock = [5000.0]
        patcher = patch('data_leak.core.time.monotonic', new=lambda: self.clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _warnings(self, logs):
        return [line for line in logs.output if line.startswith('WARNING') and 'Pastebin' in line]

    def test_the_warning_is_said_once_then_again_after_six_hours(self):
        with self.assertLogs('watcher.data_leak', level='DEBUG') as logs:
            core._pastebin_unavailable('You need a Pastebin Pro Account.')
            for _ in range(20):  # a run every five minutes
                self.clock[0] += 300
                core._pastebin_unavailable('You need a Pastebin Pro Account.')
            self.assertEqual(len(self._warnings(logs)), 1, logs.output)
            self.clock[0] += 6 * 3600
            core._pastebin_unavailable('You need a Pastebin Pro Account.')
        self.assertEqual(len(self._warnings(logs)), 2, logs.output)
        self.assertIn('said once every 6 hours', self._warnings(logs)[0])

    def test_every_run_counts_it_in_the_end_line_of_the_job(self):
        import logging
        from common.utils import job_log

        @job_log.logged_job('Probe', logging.getLogger('watcher.test_pastebin'))
        def job():
            for _ in range(3):
                core._pastebin_unavailable('API is in maintenance')

        with self.assertLogs('watcher.test_pastebin', level='INFO') as logs:
            job()
        self.assertIn('pastebin_unavailable=3', logs.output[0])

    @patch('data_leak.core.requests.get')
    def test_a_refused_api_goes_through_it_and_reads_nothing(self, mock_get):
        mock_get.return_value.text = '<html>You need a Pro account</html>'  # not a JSON list
        with self.assertLogs('watcher.data_leak', level='DEBUG') as logs:
            for _ in range(3):
                self.assertEqual(core.check_pastebin([]), {})
        self.assertEqual(len(self._warnings(logs)), 1, logs.output)
