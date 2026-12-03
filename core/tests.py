from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse


class HealthEndpointTests(SimpleTestCase):
    url = '/api/health/'

    def test_url_resolves(self):
        self.assertEqual(reverse('core:health'), self.url)

    def test_get_returns_ok_payload(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertEqual(
            response.json(),
            {'status': 'ok', 'service': 'ai-calculator-back', 'version': '1'},
        )

    def test_non_get_methods_are_rejected(self):
        for method in ('post', 'put', 'patch', 'delete', 'head', 'options'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(self.url)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'GET')

    def test_non_get_methods_return_405_with_csrf_enforced(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(self.url)
        self.assertEqual(response.status_code, 405)

    def test_missing_trailing_slash_redirects(self):
        response = self.client.get('/api/health')
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response['Location'], self.url)

    def test_missing_trailing_slash_redirects_every_method_in_debug_and_production(self):
        # Django's stock CommonMiddleware returns a 500 for these methods when
        # DEBUG is on; the contract requires a 301 regardless of DEBUG.
        for debug in (True, False):
            for method in ('get', 'post', 'put', 'patch', 'delete'):
                with self.subTest(debug=debug, method=method), self.settings(DEBUG=debug):
                    response = getattr(self.client, method)('/api/health')
                    self.assertEqual(response.status_code, 301)
                    self.assertEqual(response['Location'], self.url)

    def test_unknown_api_route_returns_404(self):
        self.assertEqual(self.client.get('/api/does-not-exist/').status_code, 404)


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
