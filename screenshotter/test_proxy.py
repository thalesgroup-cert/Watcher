"""`python -m unittest test_proxy` from this folder: the proxy of the browser, with or without a login."""
import unittest

from proxy import proxy_settings


class ProxySettingsTest(unittest.TestCase):
    def test_an_address_without_login_is_left_as_it_is(self):
        self.assertEqual(proxy_settings('http://proxy.example:3128'), {'server': 'http://proxy.example:3128'})
        self.assertEqual(proxy_settings('127.0.0.1:3128'), {'server': '127.0.0.1:3128'})

    def test_the_login_goes_in_its_own_keys_and_not_in_the_server(self):
        self.assertEqual(
            proxy_settings('http://ana:secret@proxy.example:3128'),
            {'server': 'http://proxy.example:3128', 'username': 'ana', 'password': 'secret'})

    def test_the_login_is_percent_decoded(self):
        found = proxy_settings('http://ana:p%40ss%3Aw%2Frd@proxy.example:3128')
        self.assertEqual((found['username'], found['password']), ('ana', 'p@ss:w/rd'))

    def test_a_login_without_password_and_an_address_without_port(self):
        self.assertEqual(
            proxy_settings('https://ana@proxy.example'), {'server': 'https://proxy.example', 'username': 'ana', 'password': ''})

    def test_an_ipv6_address_keeps_its_brackets(self):
        self.assertEqual(proxy_settings('http://ana:x@[::1]:3128')['server'], 'http://[::1]:3128')


if __name__ == '__main__':
    unittest.main()
