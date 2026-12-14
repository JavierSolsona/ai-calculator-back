import os
from unittest import mock

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from config.env import DEV_DATABASE_URL, database_url, weak_secret_key_reason


class HealthEndpointTests(SimpleTestCase):
    url = '/api/health/'
    expected_payload = {'status': 'ok', 'service': 'ai-calculator-back', 'version': '1'}

    def test_url_resolves(self):
        self.assertEqual(reverse('core:health'), self.url)

    def test_get_returns_ok_payload(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(response.json(), self.expected_payload)

    def test_get_ignores_non_json_accept_header(self):
        for accept in ('text/plain', 'text/html', 'application/xml'):
            with self.subTest(accept=accept):
                response = self.client.get(self.url, headers={'Accept': accept})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/json')
                self.assertEqual(response.json(), self.expected_payload)

    def test_head_ignores_non_json_accept_header(self):
        response = self.client.head(self.url, headers={'Accept': 'text/plain'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'')

    def test_head_returns_ok_without_body(self):
        response = self.client.head(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(response.content, b'')

    def test_unsafe_methods_are_rejected(self):
        for method in ('post', 'put', 'patch', 'delete', 'options'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'GET, HEAD')

    def test_unsafe_methods_return_405_with_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        for method in ('post', 'put', 'patch', 'delete'):
            with self.subTest(method=method):
                self.assertEqual(getattr(client, method)(self.url).status_code, 405)

    def test_missing_trailing_slash_redirects_safe_methods_with_301(self):
        for debug in (True, False):
            for method in ('get', 'head'):
                with self.subTest(debug=debug, method=method), self.settings(DEBUG=debug):
                    response = getattr(self.client, method)('/api/health')
                    self.assertEqual(response.status_code, 301)
                    self.assertEqual(response['Location'], self.url)

    def test_missing_trailing_slash_redirects_unsafe_methods_with_308(self):
        # 308 keeps the method and body; a 301 would let clients turn it into a GET.
        # Django's stock CommonMiddleware returns a 500 here when DEBUG is on.
        for debug in (True, False):
            for method in ('post', 'put', 'patch', 'delete'):
                with self.subTest(debug=debug, method=method), self.settings(DEBUG=debug):
                    response = getattr(self.client, method)(
                        '/api/health?x=1', data='{"a": 1}', content_type='application/json'
                    )
                    self.assertEqual(response.status_code, 308)
                    self.assertEqual(response['Location'], self.url + '?x=1')

    def test_unknown_api_route_returns_404(self):
        self.assertEqual(self.client.get('/api/does-not-exist/').status_code, 404)

    def test_admin_is_not_exposed(self):
        self.assertEqual(self.client.get('/admin/').status_code, 404)


@override_settings(CORS_ALLOWED_ORIGINS=['http://localhost:5173'])
class CorsTests(SimpleTestCase):
    url = '/api/health/'

    def test_allowed_origin_gets_cors_header(self):
        response = self.client.get(self.url, headers={'Origin': 'http://localhost:5173'})
        self.assertEqual(response['Access-Control-Allow-Origin'], 'http://localhost:5173')

    def test_disallowed_origin_gets_no_cors_header(self):
        response = self.client.get(self.url, headers={'Origin': 'http://evil.example'})
        self.assertNotIn('Access-Control-Allow-Origin', response)

    def test_preflight_request(self):
        response = self.client.options(
            self.url,
            headers={
                'Origin': 'http://localhost:5173',
                'Access-Control-Request-Method': 'GET',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Access-Control-Allow-Origin'], 'http://localhost:5173')


class SecretKeyValidationTests(SimpleTestCase):
    strong_key = 'k7#Qz!pL2v@Rw9$Xe4^Tn6&Ym8*Ub1(Ic3)Od5_Ff0+Gh-Jj=Ss'

    def test_strong_key_is_accepted(self):
        self.assertIsNone(weak_secret_key_reason(self.strong_key))

    def test_weak_keys_are_rejected(self):
        weak_keys = {
            'empty': '',
            'placeholder': 'change-me',
            'placeholder, other case': 'CHANGE-ME',
            'django-insecure prefix': 'django-insecure-' + self.strong_key,
            'too short': self.strong_key[:49],
            'too few unique characters': 'ab' * 30,
        }
        for label, key in weak_keys.items():
            with self.subTest(label):
                self.assertIsNotNone(weak_secret_key_reason(key))


class DatabaseUrlTests(SimpleTestCase):
    url = 'postgres://user:pass@db.example:5432/calc'

    def test_set_value_is_returned(self):
        for debug in (True, False):
            with self.subTest(debug=debug), mock.patch.dict(os.environ, {'DATABASE_URL': self.url}):
                self.assertEqual(database_url(debug), self.url)

    def test_value_is_stripped(self):
        with mock.patch.dict(os.environ, {'DATABASE_URL': f'  {self.url}\n'}):
            self.assertEqual(database_url(False), self.url)

    def test_blank_value_is_treated_as_unset(self):
        with mock.patch.dict(os.environ, {'DATABASE_URL': '   '}):
            self.assertEqual(database_url(True), DEV_DATABASE_URL)
            with self.assertRaises(ImproperlyConfigured):
                database_url(False)

    def test_unset_with_debug_uses_local_dev_database(self):
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(
                database_url(True),
                'postgres://ai_calculator:ai_calculator@localhost:5432/ai_calculator',
            )

    def test_unset_without_debug_is_rejected(self):
        with mock.patch.dict(os.environ, clear=True), self.assertRaises(ImproperlyConfigured):
            database_url(False)

    def test_default_database_uses_postgresql(self):
        self.assertEqual(settings.DATABASES['default']['ENGINE'], 'django.db.backends.postgresql')
