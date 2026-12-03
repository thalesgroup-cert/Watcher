from unittest.mock import patch, MagicMock

import requests
from django.test import TestCase

from connectors.contrib.local_llm.connector import probe, health_check
from llm_gateway import local_ai
from threats_watcher import summary_manager as sm
from threats_watcher.models import Summary, TrendyWord


def _answer(status):
    return patch('connectors.contrib.local_llm.connector.requests.Session.get', return_value=MagicMock(status_code=status))


class ProbeTests(TestCase):
    def test_ready_when_health_is_200(self):
        with _answer(200):
            self.assertEqual(probe('http://llm:8080/v1'), (True, 'The local AI is ready.'))

    def test_loading_while_health_is_503(self):
        with _answer(503):
            self.assertEqual(probe('http://llm:8080/v1')[0], False)

    def test_asks_the_root_of_the_server(self):
        with _answer(200) as get:
            probe('http://llm:8080/v1/')
        self.assertEqual(get.call_args.args[0], 'http://llm:8080/health')

    def test_unreachable_says_what_to_check(self):
        with patch('connectors.contrib.local_llm.connector.requests.Session.get', side_effect=requests.ConnectionError()):
            ready, message = probe('http://llm:8080/v1')
        self.assertFalse(ready)
        self.assertIn('llm', message)

    def test_health_check_reports_the_probe(self):
        with _answer(200):
            self.assertEqual(health_check(lambda name: 'http://llm:8080/v1')['success'], True)


class WeeklyTemplateTests(TestCase):
    TOPICS = [{'theme': 'Cisco', 'date': '01/12/2026', 'titles': ['Cisco patches CVE-2026-1111 in IOS XE.', 'Second title'], 'ids': ['A1', 'A2']}]

    def test_template_lists_the_articles_and_cves_of_each_word(self):
        data = sm._weekly_template(self.TOPICS)
        self.assertIn('Cisco', data['executive_summary'])
        self.assertEqual(data['clusters'][0]['cves'], ['CVE-2026-1111'])
        html = sm._render_weekly(data, {'A1': 'https://example.com/a', 'A2': None}, '')
        self.assertIn('Cisco', html)
        self.assertIn('CVE-2026-1111', html)

    def test_titles_are_escaped(self):
        topics = [dict(self.TOPICS[0], titles=['<script>alert(1)</script>'])]
        html = sm._render_weekly(sm._weekly_template(topics), {}, '')
        self.assertNotIn('<script>', html)

    def test_an_apostrophe_is_written_once(self):
        topics = [dict(self.TOPICS[0], titles=["Postiz sends the post to the site's API"])]
        html = sm._render_weekly(sm._weekly_template(topics), {}, '')
        self.assertIn("site's API", html)
        self.assertNotIn('&amp;#39;', html)


class LocalChatTests(TestCase):
    @patch('llm_gateway.router.LLMRouter._call_litellm', return_value='  an answer ')
    def test_returns_the_text_and_the_local_model_name(self, call):
        text, model = sm._local_chat([{'role': 'user', 'content': 'x'}], 50)
        self.assertEqual(text, 'an answer')
        self.assertIsNone(model)
        self.assertEqual(call.call_args.args[1], 'local_llm')
        self.assertEqual(call.call_args.kwargs['max_tokens'], 50)

    @patch('llm_gateway.router.LLMRouter._call_litellm', return_value=None)
    def test_nothing_when_the_local_ai_does_not_answer(self, call):
        self.assertEqual(sm._local_chat([{'role': 'user', 'content': 'x'}], 50), (None, None))


class WriteAgainTests(TestCase):
    @patch('threats_watcher.summary_manager.generate_trendy_word_summary')
    @patch('threats_watcher.summary_manager.generate_breaking_news')
    @patch('threats_watcher.summary_manager.generate_weekly_summary')
    def test_summaries_written_without_ai_are_written_again(self, weekly, breaking, keyword):
        with patch('threats_watcher.summary_manager.generate_trendy_word_summary'):
            word = TrendyWord.objects.create(name='Cisco', occurrences=9)
        Summary.objects.create(type='weekly_summary', summary_text='x', ai_model=sm.TEMPLATE_MODEL)
        Summary.objects.create(type='breaking_news', keywords='Cisco', summary_text='x', ai_model=sm.TEMPLATE_MODEL)
        local_ai.write_again_without_ai()
        weekly.assert_called_once_with(notify=False)
        breaking.assert_called_once()
        keyword.assert_called_once_with(word.id)

    @patch('threats_watcher.summary_manager.generate_breaking_news')
    @patch('threats_watcher.summary_manager.generate_weekly_summary')
    def test_summaries_written_by_an_ai_are_left_alone(self, weekly, breaking):
        Summary.objects.create(type='weekly_summary', summary_text='x', ai_model='gpt')
        Summary.objects.create(type='breaking_news', keywords='Cisco', summary_text='x', ai_model='gpt')
        local_ai.write_again_without_ai()
        weekly.assert_not_called()
        breaking.assert_not_called()

    def test_the_watch_never_starts_under_the_tests(self):
        with patch('llm_gateway.local_ai.threading.Thread') as thread:
            local_ai.watch_local_ai()
        thread.assert_not_called()

    @patch('connectors.core.record_health_check')
    @patch('connectors.contrib.local_llm.connector.probe', return_value=(True, 'ok'))
    def test_check_records_what_the_service_said(self, probe_, record):
        self.assertTrue(local_ai.check_local_ai())
        record.assert_called_once_with('local_llm', True, 'ok')
