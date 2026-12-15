import importlib.util
import os
from unittest import mock

from django.conf import settings
from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import MinimumLengthValidator
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import ScopedRateThrottle

from accounts.serializers import EMAIL_TAKEN_MESSAGE, RegisterSerializer

CSRF_URL = '/api/auth/csrf/'
REGISTER_URL = '/api/auth/register/'
LOGIN_URL = '/api/auth/login/'
LOGOUT_URL = '/api/auth/logout/'
ME_URL = '/api/auth/me/'
SESSION_URL = '/api/auth/session/'
HEALTH_URL = '/api/health/'

STRONG_PASSWORD = 'Correct-Horse-Battery-42'
INVALID_CREDENTIALS = {'detail': 'Invalid email or password.'}


DEBUG_ENV = {'DJANGO_DEBUG': 'true'}
PRODUCTION_ENV = {
    'DJANGO_DEBUG': 'false',
    'DJANGO_SECRET_KEY': 'k3y-' + 'abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJKLMN',
    'DATABASE_URL': 'postgres://user:pass@db.example.com:5432/app',
}


def load_settings(env):
    """Execute config/settings.py as a fresh module with exactly ``env`` as environment.

    The .env file is not loaded, and the live ``config.settings`` / ``django.conf``
    settings are left untouched.
    """
    spec = importlib.util.find_spec('config.settings')
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(os.environ, env, clear=True), mock.patch('dotenv.load_dotenv'):
        spec.loader.exec_module(module)
    return module


def throttle_rates(**rates):
    """Patch DRF's throttle rates (bound at import, so override_settings can't)."""
    return mock.patch.dict(ScopedRateThrottle.THROTTLE_RATES, rates)


class AuthTestCase(APITestCase):
    def setUp(self):
        # Throttle counters live in the cache: never let them leak between tests.
        cache.clear()

    def register(self, client=None, **overrides):
        data = {'name': 'Ada Lovelace', 'email': 'ada@example.com', 'password': STRONG_PASSWORD}
        data.update(overrides)
        return (client or self.client).post(REGISTER_URL, data, format='json')

    def create_user(self, email='ada@example.com', password=STRONG_PASSWORD, name='Ada'):
        return User.objects.create_user(
            username=email, email=email, password=password, first_name=name
        )

    def login(self, client=None, email='ada@example.com', password=STRONG_PASSWORD, headers=None):
        return (client or self.client).post(
            LOGIN_URL, {'email': email, 'password': password}, format='json', headers=headers
        )


class UrlTests(SimpleTestCase):
    def test_urls_resolve(self):
        self.assertEqual(reverse('accounts:csrf'), CSRF_URL)
        self.assertEqual(reverse('accounts:register'), REGISTER_URL)
        self.assertEqual(reverse('accounts:login'), LOGIN_URL)
        self.assertEqual(reverse('accounts:logout'), LOGOUT_URL)
        self.assertEqual(reverse('accounts:me'), ME_URL)


class RegisterTests(AuthTestCase):
    def test_creates_user_and_returns_201(self):
        response = self.register(name='  Ada Lovelace  ', email='  Ada@Example.COM ')
        self.assertEqual(response.status_code, 201)
        user = User.objects.get()
        self.assertEqual(
            response.json(),
            {'user': {'id': user.pk, 'name': 'Ada Lovelace', 'email': 'ada@example.com'}},
        )
        self.assertEqual(user.first_name, 'Ada Lovelace')
        self.assertEqual(user.username, 'ada@example.com')
        self.assertEqual(user.email, 'ada@example.com')

    def test_password_is_hashed_with_pbkdf2(self):
        self.register()
        user = User.objects.get()
        self.assertNotEqual(user.password, STRONG_PASSWORD)
        self.assertTrue(user.password.startswith('pbkdf2_sha256$'))
        self.assertTrue(user.check_password(STRONG_PASSWORD))

    def test_response_never_contains_password(self):
        response = self.register()
        self.assertNotIn('password', response.json()['user'])
        self.assertNotIn(STRONG_PASSWORD, response.content.decode())
        self.assertNotIn('pbkdf2', response.content.decode())

    def test_does_not_log_in(self):
        self.register()
        self.assertEqual(self.client.get(ME_URL).status_code, 401)

    def assert_field_error(self, response, field):
        self.assertEqual(response.status_code, 400, response.content)
        body = response.json()
        self.assertIn(field, body)
        self.assertIsInstance(body[field], list)
        self.assertFalse(User.objects.exists())
        return body[field]

    def test_name_validation(self):
        for label, name in {
            'blank': '',
            'spaces': '    ',
            'short': 'ab',
            'short after trim': '  ab  ',
            'long': 'a' * 151,
        }.items():
            with self.subTest(label):
                self.assert_field_error(self.register(name=name), 'name')

    def test_missing_fields(self):
        response = self.client.post(REGISTER_URL, {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()), {'name', 'email', 'password'})

    def test_name_boundaries_accepted(self):
        for name in ('abc', 'a' * 150):
            with self.subTest(length=len(name)):
                User.objects.all().delete()
                self.assertEqual(self.register(name=name).status_code, 201)

    def test_name_length_messages(self):
        self.assertEqual(
            self.assert_field_error(self.register(name='ab'), 'name'),
            ['Name must be at least 3 characters.'],
        )

    def test_email_validation(self):
        for label, email in {
            'blank': '',
            'invalid': 'not-an-email',
            'too long': 'a' * 39 + '@example.com',
        }.items():
            with self.subTest(label):
                self.assert_field_error(self.register(email=email), 'email')

    def test_email_of_50_characters_is_accepted(self):
        email = 'a' * 38 + '@example.com'
        self.assertEqual(len(email), 50)
        self.assertEqual(self.register(email=email).status_code, 201)

    def test_email_of_51_characters_is_rejected(self):
        email = 'a' * 39 + '@example.com'
        self.assertEqual(
            self.assert_field_error(self.register(email=email), 'email'),
            ['Email must be at most 50 characters.'],
        )

    def test_duplicate_email_is_rejected_case_insensitively(self):
        self.create_user(email='ada@example.com')
        response = self.register(email='ADA@Example.com')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'email': [EMAIL_TAKEN_MESSAGE]})
        self.assertEqual(User.objects.count(), 1)

    def test_race_on_unique_username_becomes_email_error(self):
        with mock.patch.object(User.objects, 'create_user', side_effect=IntegrityError):
            response = self.register()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {'email': [EMAIL_TAKEN_MESSAGE]})

    def test_password_validation(self):
        cases = {
            '15 characters': ('Xk9#mP2$vL7@qR4', 'Password must be at least 16 characters.'),
            'all digits': ('8264917305826491', 'This password is entirely numeric.'),
            'common': ('1q2w3e4r5t6y7u8i9o0p', 'This password is too common.'),
            'similar to email': (
                'adalovelace12345',
                'The password is too similar to the email address.',
            ),
            'similar to name': (
                'Grace Hopper Rear Admiral',
                'The password is too similar to the first name.',
            ),
        }
        for label, (password, message) in cases.items():
            with self.subTest(label):
                errors = self.assert_field_error(
                    self.register(
                        name='Grace Hopper Rear Admiral',
                        email='adalovelace12345@example.com',
                        password=password,
                    ),
                    'password',
                )
                self.assertIn(message, errors)

    def test_short_password_message(self):
        self.assertEqual(
            self.assert_field_error(self.register(password='short'), 'password'),
            ['Password must be at least 16 characters.'],
        )

    def test_password_is_not_trimmed(self):
        # 14 visible characters + 2 spaces: valid only if spaces are kept.
        response = self.register(password=' Xk9#mP2$vL7@qR ')
        self.assertEqual(response.status_code, 201)
        self.assertTrue(User.objects.get().check_password(' Xk9#mP2$vL7@qR '))

    def test_password_of_16_characters_is_accepted(self):
        password = 'Xk9#mP2$vL7@qR4!'
        self.assertEqual(len(password), 16)
        self.assertEqual(self.register(password=password).status_code, 201)

    def test_other_methods_are_rejected(self):
        for method in ('get', 'put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(REGISTER_URL)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'POST')


class RegisterSerializerTests(AuthTestCase):
    def test_password_is_write_only(self):
        serializer = RegisterSerializer()
        self.assertTrue(serializer.fields['password'].write_only)


class LoginTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.create_user(name='Ada Lovelace')

    def test_success_starts_session(self):
        response = self.login()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {'user': {'id': self.user.pk, 'name': 'Ada Lovelace', 'email': 'ada@example.com'}},
        )
        self.assertIn(settings.SESSION_COOKIE_NAME, response.cookies)
        session_cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        self.assertTrue(session_cookie['httponly'])
        self.assertEqual(session_cookie['samesite'], 'Lax')
        self.assertEqual(self.client.get(ME_URL).status_code, 200)

    def test_email_is_case_insensitive(self):
        self.assertEqual(self.login(email='  ADA@example.COM ').status_code, 200)

    def test_wrong_password_returns_generic_401(self):
        response = self.login(password='wrong-password-123456')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), INVALID_CREDENTIALS)
        self.assertEqual(response['WWW-Authenticate'], 'Session')
        self.assertEqual(self.client.get(ME_URL).status_code, 401)

    def test_unknown_email_returns_same_401(self):
        response = self.login(email='nobody@example.com')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), INVALID_CREDENTIALS)

    def test_inactive_user_returns_same_401(self):
        self.user.is_active = False
        self.user.save()
        response = self.login()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), INVALID_CREDENTIALS)

    def test_missing_fields_return_400(self):
        response = self.client.post(LOGIN_URL, {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()), {'email', 'password'})

    def test_invalid_email_returns_400(self):
        response = self.login(email='not-an-email')
        self.assertEqual(response.status_code, 400)
        self.assertIn('email', response.json())

    def test_response_never_contains_password(self):
        response = self.login()
        self.assertNotIn(STRONG_PASSWORD, response.content.decode())
        self.assertNotIn('password', response.json()['user'])

    def test_get_returns_405(self):
        response = self.client.get(LOGIN_URL)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'POST')


class LogoutTests(AuthTestCase):
    def test_logout_ends_session(self):
        self.create_user()
        self.login()
        response = self.client.post(LOGOUT_URL)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        self.assertEqual(self.client.get(ME_URL).status_code, 401)

    def test_anonymous_logout_returns_401(self):
        response = self.client.post(LOGOUT_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json(), {'detail': 'Authentication credentials were not provided.'}
        )

    def test_get_returns_405(self):
        self.create_user()
        self.login()
        self.assertEqual(self.client.get(LOGOUT_URL).status_code, 405)


class MeTests(AuthTestCase):
    def test_anonymous_gets_401_with_www_authenticate(self):
        response = self.client.get(ME_URL)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Session')
        self.assertEqual(
            response.json(), {'detail': 'Authentication credentials were not provided.'}
        )

    def test_logged_in_user_is_returned(self):
        user = self.create_user(name='Ada Lovelace')
        self.client.force_login(user)
        response = self.client.get(ME_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {'user': {'id': user.pk, 'name': 'Ada Lovelace', 'email': 'ada@example.com'}},
        )

    def test_post_returns_405(self):
        self.client.force_login(self.create_user())
        self.assertEqual(self.client.post(ME_URL).status_code, 405)


class SessionTests(AuthTestCase):
    ANONYMOUS = {'authenticated': False, 'user': None}

    def test_url_resolves(self):
        self.assertEqual(reverse('accounts:session'), SESSION_URL)

    def test_anonymous_gets_200_not_401(self):
        response = self.client.get(SESSION_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), self.ANONYMOUS)
        self.assertNotIn('WWW-Authenticate', response)

    def test_logged_in_user_is_returned(self):
        user = self.create_user(name='Ada Lovelace')
        self.login()
        response = self.client.get(SESSION_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                'authenticated': True,
                'user': {'id': user.pk, 'name': 'Ada Lovelace', 'email': 'ada@example.com'},
            },
        )
        self.assertNotIn('password', response.content.decode())
        self.assertNotIn('pbkdf2', response.content.decode())

    def test_after_logout_is_anonymous(self):
        self.create_user()
        self.login()
        self.assertEqual(self.client.post(LOGOUT_URL).status_code, 204)
        self.assertEqual(self.client.get(SESSION_URL).json(), self.ANONYMOUS)

    def test_inactive_user_session_is_anonymous(self):
        user = self.create_user()
        self.client.force_login(user)
        user.is_active = False
        user.save()
        self.assertEqual(self.client.get(SESSION_URL).json(), self.ANONYMOUS)

    def test_response_is_not_cacheable(self):
        for logged_in in (False, True):
            with self.subTest(logged_in=logged_in):
                if logged_in:
                    self.client.force_login(self.create_user())
                response = self.client.get(SESSION_URL)
                self.assertIn('no-store', response['Cache-Control'])

    def test_other_methods_are_rejected(self):
        self.client.force_login(self.create_user())
        for method in ('post', 'put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(SESSION_URL)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'GET')

    def test_anonymous_post_is_405(self):
        self.assertEqual(self.client.post(SESSION_URL).status_code, 405)

    def test_not_throttled(self):
        with throttle_rates(auth_login='1/min', auth_register='1/min'):
            for _ in range(30):
                self.assertEqual(self.client.get(SESSION_URL).status_code, 200)

    def test_needs_no_csrf_token(self):
        client = APIClient(enforce_csrf_checks=True)
        self.assertEqual(client.get(SESSION_URL).json(), self.ANONYMOUS)
        client.force_login(self.create_user())
        self.assertTrue(client.get(SESSION_URL).json()['authenticated'])


class CsrfTests(AuthTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient(enforce_csrf_checks=True)

    def fetch_token(self):
        response = self.client.get(CSRF_URL)
        self.assertEqual(response.status_code, 200)
        token = response.json()['csrfToken']
        self.assertIsInstance(token, str)
        self.assertIn(settings.CSRF_COOKIE_NAME, response.cookies)
        return token

    def post(self, url, data=None, token=None):
        headers = {'X-CSRFToken': token} if token else {}
        return self.client.post(url, data, format='json', headers=headers)

    def assert_csrf_failure(self, response):
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertTrue(response.json()['detail'].startswith('CSRF Failed:'))

    def test_register_without_token_is_rejected(self):
        self.assert_csrf_failure(self.register())
        self.assertFalse(User.objects.exists())

    def test_login_without_token_is_rejected(self):
        self.create_user()
        self.assert_csrf_failure(self.login())

    def test_logout_without_token_is_rejected(self):
        self.create_user()
        token = self.fetch_token()
        self.assertEqual(
            self.post(
                LOGIN_URL, {'email': 'ada@example.com', 'password': STRONG_PASSWORD}, token
            ).status_code,
            200,
        )
        self.assert_csrf_failure(self.post(LOGOUT_URL))
        self.assertEqual(self.client.get(ME_URL).status_code, 200)

    def test_register_with_token_succeeds(self):
        token = self.fetch_token()
        data = {'name': 'Ada', 'email': 'ada@example.com', 'password': STRONG_PASSWORD}
        self.assertEqual(self.post(REGISTER_URL, data, token).status_code, 201)

    def test_login_rotates_token(self):
        self.create_user()
        old_token = self.fetch_token()
        response = self.post(
            LOGIN_URL, {'email': 'ada@example.com', 'password': STRONG_PASSWORD}, old_token
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(settings.CSRF_COOKIE_NAME, response.cookies)

        # The token from before login no longer works ...
        self.assert_csrf_failure(self.post(LOGOUT_URL, token=old_token))
        # ... a fresh one does.
        new_token = self.fetch_token()
        self.assertEqual(self.post(LOGOUT_URL, token=new_token).status_code, 204)
        self.assertEqual(self.client.get(ME_URL).status_code, 401)

    # Pinned so a local .env CSRF_TRUSTED_ORIGINS can't affect the result; the
    # default value itself is covered by SettingsTests on DEFAULT_FRONTEND_ORIGINS.
    @override_settings(CSRF_TRUSTED_ORIGINS=['http://127.0.0.1:5173'])
    def test_trusted_cross_origin_post_succeeds(self):
        # An origin in CSRF_TRUSTED_ORIGINS passes Django's Origin check.
        token = self.fetch_token()
        data = {'name': 'Ada', 'email': 'ada@example.com', 'password': STRONG_PASSWORD}
        response = self.client.post(
            REGISTER_URL,
            data,
            format='json',
            headers={'X-CSRFToken': token, 'Origin': 'http://127.0.0.1:5173'},
        )
        self.assertEqual(response.status_code, 201)

    @override_settings(CSRF_TRUSTED_ORIGINS=['http://127.0.0.1:5173'])
    def test_untrusted_cross_origin_post_is_rejected(self):
        self.create_user()
        token = self.fetch_token()
        response = self.client.post(
            LOGIN_URL,
            {'email': 'ada@example.com', 'password': STRONG_PASSWORD},
            format='json',
            headers={'X-CSRFToken': token, 'Origin': 'http://evil.example'},
        )
        self.assert_csrf_failure(response)
        self.assertTrue(response.json()['detail'].startswith('CSRF Failed: Origin checking failed'))
        self.assertEqual(self.client.get(ME_URL).status_code, 401)

    def test_safe_methods_need_no_token(self):
        self.assertEqual(self.client.get(CSRF_URL).status_code, 200)
        self.assertEqual(self.client.get(ME_URL).status_code, 401)


class ParsingTests(AuthTestCase):
    def test_malformed_json_returns_400(self):
        response = self.client.post(LOGIN_URL, '{"email": ', content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertTrue(response.json()['detail'].startswith('JSON parse error'))

    def test_form_encoded_body_returns_415(self):
        response = self.client.post(
            REGISTER_URL,
            'name=Ada&email=ada%40example.com',
            content_type='application/x-www-form-urlencoded',
        )
        self.assertEqual(response.status_code, 415)
        self.assertIn('detail', response.json())

    def test_missing_trailing_slash_returns_308(self):
        response = self.client.post('/api/auth/login', {}, format='json')
        self.assertEqual(response.status_code, 308)
        self.assertEqual(response['Location'], LOGIN_URL)


@override_settings(CORS_ALLOWED_ORIGINS=['http://localhost:5173'])
class CorsTests(AuthTestCase):
    origin = 'http://localhost:5173'

    def test_allowed_origin_gets_credentials_header(self):
        response = self.client.get(CSRF_URL, headers={'Origin': self.origin})
        self.assertEqual(response['Access-Control-Allow-Origin'], self.origin)
        self.assertEqual(response['Access-Control-Allow-Credentials'], 'true')

    def test_preflight_for_post_with_csrf_header(self):
        response = self.client.options(
            LOGIN_URL,
            headers={
                'Origin': self.origin,
                'Access-Control-Request-Method': 'POST',
                'Access-Control-Request-Headers': 'content-type, x-csrftoken',
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Access-Control-Allow-Origin'], self.origin)
        self.assertEqual(response['Access-Control-Allow-Credentials'], 'true')
        allowed = response['Access-Control-Allow-Headers'].lower()
        self.assertIn('content-type', allowed)
        self.assertIn('x-csrftoken', allowed)

    def test_throttled_response_exposes_retry_after(self):
        with throttle_rates(auth_login='1/min'):
            self.login(headers={'Origin': self.origin})
            response = self.login(headers={'Origin': self.origin})
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertEqual(response['Access-Control-Allow-Origin'], self.origin)
        exposed = [h.strip().lower() for h in response['Access-Control-Expose-Headers'].split(',')]
        self.assertIn('retry-after', exposed)

    def test_disallowed_origin_gets_no_cors_headers(self):
        response = self.client.get(CSRF_URL, headers={'Origin': 'http://evil.example'})
        self.assertNotIn('Access-Control-Allow-Origin', response)
        self.assertNotIn('Access-Control-Allow-Credentials', response)


class ThrottleTests(AuthTestCase):
    def assert_throttled(self, response):
        self.assertEqual(response.status_code, 429)
        self.assertIn('Retry-After', response)
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertRegex(
            response.json()['detail'],
            r'^Request was throttled\. Expected available in \d+ seconds?\.$',
        )

    def test_login_is_throttled(self):
        self.create_user()
        with throttle_rates(auth_login='2/min'):
            self.assertEqual(self.login(password='wrong-password-1234').status_code, 401)
            self.assertEqual(self.login().status_code, 200)
            self.assert_throttled(self.login())

    def test_logged_in_client_is_still_counted_per_ip(self):
        # DRF's stock ScopedRateThrottle would switch to a per-user counter here.
        user = self.create_user()
        with throttle_rates(auth_login='2/min'):
            self.client.force_login(user)
            self.assertEqual(self.login().status_code, 200)
            self.assertEqual(self.login().status_code, 200)
            self.assert_throttled(self.login())

    def test_register_is_throttled(self):
        with throttle_rates(auth_register='2/min'):
            self.assertEqual(self.register(email='a1@example.com').status_code, 201)
            self.assertEqual(self.register(email='bad').status_code, 400)
            self.assert_throttled(self.register(email='a3@example.com'))
        self.assertEqual(User.objects.count(), 1)

    def test_faked_x_forwarded_for_does_not_bypass_limit(self):
        with (
            throttle_rates(auth_login='2/min'),
            override_settings(REST_FRAMEWORK={**settings.REST_FRAMEWORK, 'NUM_PROXIES': 0}),
        ):
            for i in range(2):
                self.client.post(
                    LOGIN_URL,
                    {'email': 'x@example.com', 'password': 'x'},
                    format='json',
                    headers={'X-Forwarded-For': f'10.0.0.{i}'},
                )
            response = self.client.post(
                LOGIN_URL,
                {'email': 'x@example.com', 'password': 'x'},
                format='json',
                headers={'X-Forwarded-For': '10.0.0.99'},
            )
        self.assert_throttled(response)

    def test_default_rates(self):
        self.assertEqual(
            settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'],
            {'auth_login': '5/min', 'auth_register': '20/hour', 'operations_create': '60/min'},
        )
        self.assertEqual(settings.REST_FRAMEWORK['NUM_PROXIES'], 0)

    def test_other_endpoints_are_not_throttled(self):
        user = self.create_user()
        with throttle_rates(auth_login='1/min', auth_register='1/min'):
            for _ in range(5):
                self.assertEqual(self.client.get(CSRF_URL).status_code, 200)
                self.assertEqual(self.client.get(HEALTH_URL).status_code, 200)
                self.assertEqual(self.client.get(ME_URL).status_code, 401)
            self.client.force_login(user)
            for _ in range(5):
                self.assertEqual(self.client.get(ME_URL).status_code, 200)
            for _ in range(3):
                self.client.force_login(user)
                self.assertEqual(self.client.post(LOGOUT_URL).status_code, 204)


class HealthWithoutSessionTests(AuthTestCase):
    def test_health_needs_no_session_and_sets_no_cookie(self):
        response = self.client.get(HEALTH_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.cookies), 0)

    def test_health_ignores_logged_in_session_without_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.create_user())
        self.assertEqual(client.get(HEALTH_URL).status_code, 200)
        # Unsafe methods still get a clean 405, not a CSRF 403.
        response = client.post(HEALTH_URL)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(response['Allow'], 'GET, HEAD')


class SettingsTests(SimpleTestCase):
    def test_password_min_length_is_16(self):
        validators = password_validation.get_default_password_validators()
        self.assertEqual(len(validators), 4)
        min_length = next(v for v in validators if isinstance(v, MinimumLengthValidator))
        self.assertEqual(min_length.min_length, 16)

    def test_pbkdf2_is_the_default_hasher(self):
        self.assertEqual(
            settings.PASSWORD_HASHERS[0], 'django.contrib.auth.hashers.PBKDF2PasswordHasher'
        )

    def test_csrf_trusted_origins_default_includes_vite_dev_server(self):
        # Read with an empty environment (plus DEBUG on), so a local .env or shell value
        # for CSRF_TRUSTED_ORIGINS or CORS_ALLOWED_ORIGINS can't affect the result.
        module = load_settings(DEBUG_ENV)
        self.assertIn('http://localhost:5173', module.CSRF_TRUSTED_ORIGINS)
        self.assertIn('http://127.0.0.1:5173', module.CSRF_TRUSTED_ORIGINS)
        self.assertEqual(module.CSRF_TRUSTED_ORIGINS, module.CORS_ALLOWED_ORIGINS)

    def test_csrf_trusted_origins_default_is_empty_with_debug_off(self):
        self.assertEqual(load_settings(PRODUCTION_ENV).CSRF_TRUSTED_ORIGINS, [])

    def test_csrf_trusted_origins_can_be_set_with_debug_off(self):
        env = {**PRODUCTION_ENV, 'CSRF_TRUSTED_ORIGINS': 'https://app.example.com'}
        self.assertEqual(load_settings(env).CSRF_TRUSTED_ORIGINS, ['https://app.example.com'])

    def test_throttle_rates_from_environment(self):
        env = {
            **DEBUG_ENV,
            'AUTH_LOGIN_THROTTLE_RATE': ' 10/hour ',
            'AUTH_REGISTER_THROTTLE_RATE': '3/day',
            'OPERATIONS_CREATE_THROTTLE_RATE': '30/sec',
        }
        rates = load_settings(env).REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        self.assertEqual(
            rates,
            {'auth_login': '10/hour', 'auth_register': '3/day', 'operations_create': '30/sec'},
        )
        # Both values are accepted by DRF's own parser.
        throttle = ScopedRateThrottle()
        for rate in rates.values():
            throttle.parse_rate(rate)

    def test_blank_throttle_rates_use_the_defaults(self):
        env = {
            **DEBUG_ENV,
            'AUTH_LOGIN_THROTTLE_RATE': '',
            'AUTH_REGISTER_THROTTLE_RATE': '  ',
            'OPERATIONS_CREATE_THROTTLE_RATE': '',
        }
        rates = load_settings(env).REST_FRAMEWORK['DEFAULT_THROTTLE_RATES']
        self.assertEqual(
            rates,
            {'auth_login': '5/min', 'auth_register': '20/hour', 'operations_create': '60/min'},
        )

    def test_invalid_throttle_rates_fail_at_startup(self):
        invalid = ('5', '/min', 'five/min', '0/min', '-1/min', '5/', '5/week', '5/min/x', '²/min')
        names = (
            'AUTH_LOGIN_THROTTLE_RATE',
            'AUTH_REGISTER_THROTTLE_RATE',
            'OPERATIONS_CREATE_THROTTLE_RATE',
        )
        for name in names:
            for value in invalid:
                with self.subTest(name=name, value=value):
                    with self.assertRaisesMessage(ImproperlyConfigured, name):
                        load_settings({**DEBUG_ENV, name: value})

    def test_num_proxies_from_environment(self):
        for value, expected in (('', 0), ('0', 0), ('2', 2)):
            with self.subTest(value=value):
                module = load_settings({**DEBUG_ENV, 'DRF_NUM_PROXIES': value})
                self.assertEqual(module.REST_FRAMEWORK['NUM_PROXIES'], expected)

    def test_negative_num_proxies_fails_at_startup(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'DRF_NUM_PROXIES must be at least 0'):
            load_settings({**DEBUG_ENV, 'DRF_NUM_PROXIES': '-1'})

    def test_cors_allows_credentials(self):
        self.assertTrue(settings.CORS_ALLOW_CREDENTIALS)
