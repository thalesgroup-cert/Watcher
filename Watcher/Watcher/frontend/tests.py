from django.test import TestCase, override_settings


class ConfigAPITest(TestCase):
    def test_the_help_menu_settings_have_defaults(self):
        data = self.client.get('/api/config/').json()
        self.assertEqual(data['watcher_docs_url'], 'https://thalesgroup-cert.github.io/Watcher/')
        self.assertEqual(data['watcher_support_email'], '')

    @override_settings(WATCHER_DOCS_URL='https://wiki.example.org/watcher/', WATCHER_SUPPORT_EMAIL='cert@example.org')
    def test_the_documentation_address_and_the_support_address_are_settings(self):
        data = self.client.get('/api/config/').json()
        self.assertEqual(data['watcher_docs_url'], 'https://wiki.example.org/watcher/')
        self.assertEqual(data['watcher_support_email'], 'cert@example.org')
