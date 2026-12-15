from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import serializers
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import ScopedRateThrottle

from operations.calculator import (
    DIVIDE_BY_ZERO_MESSAGE,
    OUT_OF_RANGE_MESSAGE,
    compute,
    format_decimal,
)
from operations.models import Operation

LIST_URL = '/api/operations/'
CSRF_URL = '/api/auth/csrf/'
NOT_AUTHENTICATED = {'detail': 'Authentication credentials were not provided.'}
NOT_FOUND = {'detail': 'Not found.'}
INVALID_PAGE = {'detail': 'Invalid page.'}
OPERATION_KEYS = {'id', 'operand_a', 'operator', 'operand_b', 'result', 'created_at'}


def detail_url(pk):
    return f'/api/operations/{pk}/'


def d(value):
    return Decimal(value)


class UrlTests(SimpleTestCase):
    def test_urls_resolve(self):
        self.assertEqual(reverse('operations:list'), LIST_URL)
        self.assertEqual(reverse('operations:detail', args=[1]), detail_url(1))


class ComputeTests(SimpleTestCase):
    def assert_computes(self, a, op, b, expected):
        result = compute(d(a), op, d(b))
        self.assertEqual(format_decimal(result), expected)

    def test_operators(self):
        cases = [
            ('2', '+', '3', '5'),
            ('2', '-', '3', '-1'),
            ('-4', '*', '2.5', '-10'),
            ('7', '/', '2', '3.5'),
            ('-1.5', '+', '-1.5', '-3'),
            ('0.1', '+', '0.2', '0.3'),
            ('10', '/', '3', '3.3333333333'),
            ('2', '/', '3', '0.6666666667'),
            ('-2', '/', '3', '-0.6666666667'),
            ('0.00001', '*', '0.00001', '0.0000000001'),
            ('0.000001', '*', '0.00001', '0'),
            ('0.0000000001', '/', '0.0000000001', '1'),
        ]
        for a, op, b, expected in cases:
            with self.subTest(f'{a} {op} {b}'):
                self.assert_computes(a, op, b, expected)

    def test_largest_operands_fit_the_result(self):
        biggest = d('999999999999999.9999999999')
        for op, b in (('*', biggest), ('/', d('0.0000000001')), ('+', biggest)):
            with self.subTest(op=op):
                self.assertLess(compute(biggest, op, b).adjusted(), 30)

    def test_rounding_is_half_even_to_10_places(self):
        self.assertEqual(compute(d('0.00000000005'), '+', d('0')), d('0E-10'))
        self.assertEqual(compute(d('0.00000000015'), '+', d('0')), d('0.0000000002'))
        self.assertEqual(compute(d('0.00000000025'), '+', d('0')), d('0.0000000002'))

    def test_division_by_zero(self):
        for zero in ('0', '-0', '0.0000000000'):
            with self.subTest(zero=zero):
                with self.assertRaises(serializers.ValidationError) as ctx:
                    compute(d('1'), '/', d(zero))
                self.assertEqual(ctx.exception.detail, {'operand_b': [DIVIDE_BY_ZERO_MESSAGE]})

    def test_negative_zero_is_normalized(self):
        for a, op, b in (('-1', '*', '0'), ('0', '/', '-5'), ('-0', '+', '-0')):
            with self.subTest(f'{a} {op} {b}'):
                result = compute(d(a), op, d(b))
                self.assertFalse(result.is_signed())
                self.assertEqual(format_decimal(result), '0')

    def test_out_of_range(self):
        for a, op, b in (
            ('1E+30', '+', '0'),
            ('1E+29', '*', '10'),
            ('1E+55', '*', '1E+55'),
            ('999999999999999999999999999999.99999999999', '+', '0'),
        ):
            with self.subTest(f'{a} {op} {b}'):
                with self.assertRaises(serializers.ValidationError) as ctx:
                    compute(d(a), op, d(b))
                self.assertEqual(ctx.exception.detail, {'non_field_errors': [OUT_OF_RANGE_MESSAGE]})

    def test_largest_result_fits(self):
        result = compute(d('999999999999999999999999999999.9999999999'), '+', d('0'))
        self.assertEqual(format_decimal(result), '999999999999999999999999999999.9999999999')

    def test_unknown_operator(self):
        with self.assertRaises(ValueError):
            compute(d('1'), '%', d('2'))

    def test_format_decimal(self):
        cases = {
            '100': '100',
            '1E+2': '100',
            '100.0000000000': '100',
            '0.5000000000': '0.5',
            '-2.50': '-2.5',
            '0E-10': '0',
            '-0': '0',
            '1E-10': '0.0000000001',
            '123456789012345678901234567890': '123456789012345678901234567890',
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(format_decimal(d(value)), expected)


class OperationsTestCase(APITestCase):
    def create_user(self, email='ada@example.com'):
        return User.objects.create_user(username=email, email=email, first_name='Ada')

    def setUp(self):
        # Throttle counters live in the cache: never let them leak between tests.
        cache.clear()
        self.user = self.create_user()
        self.client.force_login(self.user)

    def post(self, data, client=None, **kwargs):
        return (client or self.client).post(LIST_URL, data, format='json', **kwargs)

    def make(self, user=None, created_at=None, a='1', op='+', b='2', result='3', deleted=False):
        operation = Operation.objects.create(
            user=user or self.user,
            operand_a=d(a),
            operator=op,
            operand_b=d(b),
            result=d(result),
        )
        updates = {}
        if created_at is not None:
            updates['created_at'] = created_at
        if deleted:
            updates['deleted_at'] = created_at or datetime.now(UTC)
        if updates:
            Operation.objects.filter(pk=operation.pk).update(**updates)
            operation.refresh_from_db()
        return operation


class CreateTests(OperationsTestCase):
    def test_creates_and_returns_201(self):
        response = self.post({'operand_a': '10', 'operator': '/', 'operand_b': '3'})
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(set(body), {'operation'})
        operation = Operation.objects.get()
        self.assertEqual(set(body['operation']), OPERATION_KEYS)
        self.assertEqual(body['operation']['id'], operation.pk)
        self.assertEqual(body['operation']['operand_a'], '10')
        self.assertEqual(body['operation']['operator'], '/')
        self.assertEqual(body['operation']['operand_b'], '3')
        self.assertEqual(body['operation']['result'], '3.3333333333')
        self.assertTrue(body['operation']['created_at'].endswith('Z'))
        self.assertEqual(operation.user, self.user)
        self.assertIsNone(operation.deleted_at)
        self.assertEqual(operation.result, d('3.3333333333'))

    def test_numbers_and_strings_are_accepted(self):
        cases = [
            ({'operand_a': 0.1, 'operator': '+', 'operand_b': 0.2}, '0.3'),
            ({'operand_a': 12, 'operator': '*', 'operand_b': '3'}, '36'),
            ({'operand_a': '-2.5', 'operator': '-', 'operand_b': '-2.5'}, '0'),
            ({'operand_a': ' 50 ', 'operator': '*', 'operand_b': '2'}, '100'),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                response = self.post(data)
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(response.json()['operation']['result'], expected)

    def test_operand_limits_accepted(self):
        response = self.post(
            {
                'operand_a': '999999999999999.9999999999',
                'operator': '+',
                'operand_b': '-0.0000000001',
            }
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['result'], '999999999999999.9999999998')

    def assert_rejected(self, data, expected):
        response = self.post(data)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json(), expected)
        self.assertFalse(Operation.objects.exists())

    def test_exponent_input_is_accepted_and_echoed_plainly(self):
        response = self.post({'operand_a': '1e5', 'operator': '+', 'operand_b': '2.50'})
        self.assertEqual(response.status_code, 201, response.content)
        operation = response.json()['operation']
        self.assertEqual(
            (operation['operand_a'], operation['operand_b'], operation['result']),
            ('100000', '2.5', '100002.5'),
        )

    def test_null_operand_message(self):
        self.assert_rejected(
            {'operand_a': None, 'operator': '+', 'operand_b': '1'},
            {'operand_a': ['This field may not be null.']},
        )

    def test_division_by_zero_is_rejected_and_not_stored(self):
        self.assert_rejected(
            {'operand_a': '8', 'operator': '/', 'operand_b': '0'},
            {'operand_b': [DIVIDE_BY_ZERO_MESSAGE]},
        )

    def test_invalid_operator(self):
        self.assert_rejected(
            {'operand_a': '8', 'operator': '%', 'operand_b': '1'},
            {'operator': ['"%" is not a valid choice.']},
        )

    def test_invalid_numbers(self):
        for value in ('abc', '', 'NaN', 'nan', 'Infinity', '-inf', True, None, [1]):
            with self.subTest(value=value):
                response = self.post({'operand_a': value, 'operator': '+', 'operand_b': '1'})
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn('operand_a', response.json())
        self.assertFalse(Operation.objects.exists())

    def test_non_numeric_message(self):
        self.assert_rejected(
            {'operand_a': 'abc', 'operator': '+', 'operand_b': '1'},
            {'operand_a': ['A valid number is required.']},
        )

    def test_too_many_integer_digits(self):
        self.assert_rejected(
            {'operand_a': '1' * 16, 'operator': '+', 'operand_b': '1'},
            {
                'operand_a': [
                    'Ensure that there are no more than 15 digits before the decimal point.'
                ]
            },
        )

    def test_too_many_decimal_places(self):
        self.assert_rejected(
            {'operand_a': '1', 'operator': '+', 'operand_b': '0.00000000001'},
            {'operand_b': ['Ensure that there are no more than 10 decimal places.']},
        )

    def test_too_many_total_digits(self):
        self.assert_rejected(
            {'operand_a': '1' * 16 + '.' + '1' * 10, 'operator': '+', 'operand_b': '1'},
            {'operand_a': ['Ensure that there are no more than 25 digits in total.']},
        )

    def test_missing_fields(self):
        response = self.post({})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.json(),
            {
                'operand_a': ['This field is required.'],
                'operator': ['This field is required.'],
                'operand_b': ['This field is required.'],
            },
        )

    def test_extra_fields_are_ignored(self):
        other = self.create_user('grace@example.com')
        response = self.post(
            {
                'operand_a': '1',
                'operator': '+',
                'operand_b': '1',
                'result': '999',
                'user': other.pk,
                'deleted_at': '2026-01-01T00:00:00Z',
            }
        )
        self.assertEqual(response.status_code, 201)
        operation = Operation.objects.get()
        self.assertEqual(operation.result, d('2'))
        self.assertEqual(operation.user, self.user)
        self.assertIsNone(operation.deleted_at)

    def test_anonymous_gets_401(self):
        self.client.logout()
        response = self.post({'operand_a': '1', 'operator': '+', 'operand_b': '1'})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), NOT_AUTHENTICATED)
        self.assertEqual(response['WWW-Authenticate'], 'Session')
        self.assertFalse(Operation.objects.exists())

    def test_form_encoded_body_returns_415(self):
        response = self.client.post(
            LIST_URL,
            'operand_a=1&operator=%2B&operand_b=1',
            content_type='application/x-www-form-urlencoded',
        )
        self.assertEqual(response.status_code, 415)
        self.assertFalse(Operation.objects.exists())

    def test_missing_trailing_slash_returns_308(self):
        response = self.client.post('/api/operations', {}, format='json')
        self.assertEqual(response.status_code, 308)
        self.assertEqual(response['Location'], LIST_URL)

    def test_other_methods_are_rejected(self):
        for method in ('put', 'patch', 'delete'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(LIST_URL)
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'GET, POST')


class ListTests(OperationsTestCase):
    def get(self, **params):
        return self.client.get(LIST_URL, params)

    def test_response_is_not_cacheable(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('private', response['Cache-Control'])

    def test_empty_list_shape(self):
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {'operations': [], 'count': 0, 'page': 1, 'page_size': 10, 'total_pages': 0},
        )

    def test_only_own_alive_operations_newest_first(self):
        base = datetime(2026, 12, 14, 10, tzinfo=UTC)
        older = self.make(created_at=base)
        newer = self.make(created_at=base + timedelta(minutes=1))
        same_time = self.make(created_at=base + timedelta(minutes=1))
        self.make(created_at=base + timedelta(minutes=2), deleted=True)
        self.make(user=self.create_user('grace@example.com'), created_at=base)

        body = self.get().json()
        self.assertEqual(
            [op['id'] for op in body['operations']], [same_time.pk, newer.pk, older.pk]
        )
        self.assertEqual(body['count'], 3)
        for op in body['operations']:
            self.assertEqual(set(op), OPERATION_KEYS)

    def test_operation_representation(self):
        operation = self.make(
            created_at=datetime(2026, 12, 14, 10, 15, 30, 123456, tzinfo=UTC),
            a='10',
            op='/',
            b='3',
            result='3.3333333333',
        )
        self.assertEqual(
            self.get().json()['operations'][0],
            {
                'id': operation.pk,
                'operand_a': '10',
                'operator': '/',
                'operand_b': '3',
                'result': '3.3333333333',
                'created_at': '2026-12-14T10:15:30.123456Z',
            },
        )

    def test_created_at_without_microseconds(self):
        self.make(created_at=datetime(2026, 12, 14, 10, 15, 30, tzinfo=UTC))
        self.assertEqual(self.get().json()['operations'][0]['created_at'], '2026-12-14T10:15:30Z')

    def test_large_values_have_no_exponent(self):
        self.make(a='100', op='*', b='1', result='100')
        operation = self.get().json()['operations'][0]
        self.assertEqual(operation['result'], '100')
        self.assertEqual(operation['operand_a'], '100')

    def test_pagination(self):
        for _ in range(23):
            self.make()
        body = self.get().json()
        self.assertEqual(len(body['operations']), 10)
        self.assertEqual(
            {k: body[k] for k in ('count', 'page', 'page_size', 'total_pages')},
            {'count': 23, 'page': 1, 'page_size': 10, 'total_pages': 3},
        )
        body = self.get(page=3).json()
        self.assertEqual(len(body['operations']), 3)
        self.assertEqual(body['page'], 3)

        body = self.get(page=2, page_size=5).json()
        self.assertEqual(len(body['operations']), 5)
        self.assertEqual((body['page'], body['page_size'], body['total_pages']), (2, 5, 5))

    def test_page_size_is_clamped_to_100(self):
        for _ in range(3):
            self.make()
        body = self.get(page_size=500).json()
        self.assertEqual(body['page_size'], 100)
        self.assertEqual(body['total_pages'], 1)

    def test_invalid_page_size_falls_back_to_default(self):
        for value in ('0', '-1', 'abc'):
            with self.subTest(value=value):
                response = self.get(page_size=value)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['page_size'], 10)

    def test_invalid_page_returns_404(self):
        self.make()
        for page in ('2', '0', 'abc'):
            with self.subTest(page=page):
                response = self.get(page=page)
                self.assertEqual(response.status_code, 404)
                self.assertEqual(response.json(), INVALID_PAGE)

    def test_page_one_of_empty_list_is_valid(self):
        self.assertEqual(self.get(page=1).status_code, 200)

    def test_last_page_is_valid(self):
        self.make()
        self.assertEqual(self.get(page='last').json()['page'], 1)

    def test_anonymous_gets_401(self):
        self.client.logout()
        response = self.get()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), NOT_AUTHENTICATED)


class DateFilterTests(OperationsTestCase):
    def setUp(self):
        super().setUp()
        self.base = datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
        self.before = self.make(created_at=self.base - timedelta(microseconds=1))
        self.at_start = self.make(created_at=self.base)
        self.midday = self.make(created_at=self.base + timedelta(hours=12))
        self.at_end = self.make(created_at=self.base + timedelta(days=1))

    def ids(self, **params):
        response = self.client.get(LIST_URL, params)
        self.assertEqual(response.status_code, 200, response.content)
        return [op['id'] for op in response.json()['operations']]

    def test_from_is_inclusive_and_to_is_exclusive(self):
        self.assertEqual(
            self.ids(**{'from': '2026-12-14T00:00:00Z', 'to': '2026-12-15T00:00:00Z'}),
            [self.midday.pk, self.at_start.pk],
        )

    def test_from_only(self):
        self.assertEqual(
            self.ids(**{'from': '2026-12-14T00:00:00Z'}),
            [self.at_end.pk, self.midday.pk, self.at_start.pk],
        )

    def test_to_only(self):
        self.assertEqual(
            self.ids(to='2026-12-14T00:00:00Z'),
            [self.before.pk],
        )

    def test_offsets_are_applied(self):
        # 2026-12-14 local day in UTC+05:00 is 2026-12-13T19:00Z .. 2026-12-14T19:00Z.
        self.assertEqual(
            self.ids(**{'from': '2026-12-14T00:00:00+05:00', 'to': '2026-12-15T00:00:00+05:00'}),
            [self.midday.pk, self.at_start.pk, self.before.pk],
        )
        # Same instant as the UTC day start, written with a negative offset.
        self.assertEqual(
            self.ids(**{'from': '2026-12-13T19:00:00-05:00', 'to': '2026-12-14T12:00:00Z'}),
            [self.at_start.pk],
        )

    def test_encoded_plus_in_query_string(self):
        response = self.client.get(
            LIST_URL + '?from=2026-12-14T05:00:00%2B05:00&to=2026-12-14T14:00:00%2B01:00'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [op['id'] for op in response.json()['operations']],
            [self.midday.pk, self.at_start.pk],
        )

    def test_unencoded_plus_is_a_format_error(self):
        # A literal "+" in a query string decodes to a space.
        response = self.client.get(LIST_URL + '?from=2026-12-14T00:00:00+05:00')
        self.assertEqual(response.status_code, 400)
        self.assertIn('from', response.json())

    def test_naive_datetime_is_rejected(self):
        for value in ('2026-12-14T00:00:00', '2026-12-14'):
            with self.subTest(value=value):
                response = self.client.get(LIST_URL, {'to': value})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'to': ['Include a timezone offset.']})

    def test_invalid_format_is_rejected(self):
        for value in ('yesterday', '14/12/2026', '2026-13-01T00:00:00Z'):
            with self.subTest(value=value):
                response = self.client.get(LIST_URL, {'from': value})
                self.assertEqual(response.status_code, 400)
                body = response.json()
                self.assertEqual(list(body), ['from'])
                self.assertTrue(body['from'][0].startswith('Datetime has wrong format.'))

    def test_empty_values_are_ignored(self):
        # DRF treats an empty optional query parameter as omitted.
        self.assertEqual(len(self.ids(**{'from': '', 'to': ''})), 4)

    def test_from_must_be_before_to(self):
        for start, end in (
            ('2026-12-14T00:00:00Z', '2026-12-14T00:00:00Z'),
            ('2026-12-15T00:00:00Z', '2026-12-14T00:00:00Z'),
            ('2026-12-14T01:00:00+01:00', '2026-12-14T00:00:00Z'),
        ):
            with self.subTest(start=start, end=end):
                response = self.client.get(LIST_URL, {'from': start, 'to': end})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json(),
                    {'non_field_errors': ['"from" must be earlier than "to".']},
                )

    def test_filter_with_pagination(self):
        for i in range(12):
            self.make(created_at=self.base + timedelta(hours=1, minutes=i))
        params = {'from': '2026-12-14T00:00:00Z', 'to': '2026-12-15T00:00:00Z', 'page_size': '5'}
        body = self.client.get(LIST_URL, params).json()
        self.assertEqual((body['count'], body['total_pages']), (14, 3))
        body = self.client.get(LIST_URL, {**params, 'page': '3'}).json()
        self.assertEqual(len(body['operations']), 4)
        self.assertEqual(body['operations'][-1]['id'], self.at_start.pk)

    def test_filter_excludes_deleted_operations(self):
        self.midday.soft_delete()
        self.assertEqual(
            self.ids(**{'from': '2026-12-14T00:00:00Z', 'to': '2026-12-15T00:00:00Z'}),
            [self.at_start.pk],
        )


class DeleteTests(OperationsTestCase):
    def test_soft_deletes_and_returns_204(self):
        operation = self.make()
        response = self.client.delete(detail_url(operation.pk))
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        operation.refresh_from_db()
        self.assertIsNotNone(operation.deleted_at)
        self.assertEqual(Operation.objects.count(), 1)
        self.assertEqual(self.client.get(LIST_URL).json()['count'], 0)

    def test_second_delete_returns_404_and_keeps_timestamp(self):
        operation = self.make()
        self.client.delete(detail_url(operation.pk))
        operation.refresh_from_db()
        deleted_at = operation.deleted_at
        response = self.client.delete(detail_url(operation.pk))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), NOT_FOUND)
        operation.refresh_from_db()
        self.assertEqual(operation.deleted_at, deleted_at)

    def test_delete_racing_a_concurrent_delete_returns_404_and_keeps_timestamp(self):
        # Simulates two simultaneous DELETEs: another request soft-deletes the row after
        # this one started. The view must not read-then-write; its conditional UPDATE
        # matches nothing, so it answers 404 and the first timestamp is kept.
        operation = self.make()
        stale = Operation.objects.get(pk=operation.pk)
        self.assertTrue(stale.soft_delete())
        deleted_at = stale.deleted_at
        response = self.client.delete(detail_url(operation.pk))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), NOT_FOUND)
        operation.refresh_from_db()
        self.assertEqual(operation.deleted_at, deleted_at)

    def test_model_soft_delete_is_conditional(self):
        operation = self.make()
        stale = Operation.objects.get(pk=operation.pk)
        self.assertTrue(operation.soft_delete())
        first = operation.deleted_at
        self.assertIsNotNone(first)
        # A second call on a stale in-memory copy (still deleted_at=None) changes nothing.
        self.assertIsNone(stale.deleted_at)
        self.assertFalse(stale.soft_delete())
        self.assertEqual(stale.deleted_at, first)
        operation.refresh_from_db()
        self.assertEqual(operation.deleted_at, first)

    def test_other_users_operation_returns_404(self):
        operation = self.make(user=self.create_user('grace@example.com'))
        response = self.client.delete(detail_url(operation.pk))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), NOT_FOUND)
        operation.refresh_from_db()
        self.assertIsNone(operation.deleted_at)

    def test_unknown_id_returns_404(self):
        response = self.client.delete(detail_url(999999))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), NOT_FOUND)

    def test_anonymous_gets_401(self):
        operation = self.make()
        self.client.logout()
        response = self.client.delete(detail_url(operation.pk))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), NOT_AUTHENTICATED)
        operation.refresh_from_db()
        self.assertIsNone(operation.deleted_at)

    def test_other_methods_are_rejected(self):
        operation = self.make()
        for method in ('get', 'put', 'patch', 'post'):
            with self.subTest(method=method):
                response = getattr(self.client, method)(detail_url(operation.pk))
                self.assertEqual(response.status_code, 405)
                self.assertEqual(response['Allow'], 'DELETE')

    def test_model_str(self):
        operation = self.make()
        operation.refresh_from_db()
        self.assertEqual(str(operation), '1.0000000000 + 2.0000000000 = 3.0000000000')


class CsrfTests(OperationsTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient(enforce_csrf_checks=True)
        self.client.force_login(self.user)

    def token(self):
        return self.client.get(CSRF_URL).json()['csrfToken']

    def assert_csrf_failure(self, response):
        self.assertEqual(response.status_code, 403)
        self.assertTrue(response.json()['detail'].startswith('CSRF Failed:'))

    def test_post_without_token_is_rejected(self):
        self.assert_csrf_failure(self.post({'operand_a': '1', 'operator': '+', 'operand_b': '1'}))
        self.assertFalse(Operation.objects.exists())

    def test_post_with_token_succeeds(self):
        response = self.post(
            {'operand_a': '1', 'operator': '+', 'operand_b': '1'},
            headers={'X-CSRFToken': self.token()},
        )
        self.assertEqual(response.status_code, 201)

    def test_delete_without_token_is_rejected(self):
        operation = self.make()
        self.assert_csrf_failure(self.client.delete(detail_url(operation.pk)))
        operation.refresh_from_db()
        self.assertIsNone(operation.deleted_at)

    def test_delete_with_token_succeeds(self):
        operation = self.make()
        response = self.client.delete(
            detail_url(operation.pk), headers={'X-CSRFToken': self.token()}
        )
        self.assertEqual(response.status_code, 204)

    def test_get_needs_no_token(self):
        self.assertEqual(self.client.get(LIST_URL).status_code, 200)


class CreateThrottleTests(OperationsTestCase):
    def throttle_rate(self, rate):
        """Patch DRF's throttle rates (bound at import, so override_settings can't)."""
        return mock.patch.dict(ScopedRateThrottle.THROTTLE_RATES, {'operations_create': rate})

    def valid_post(self, client=None):
        return self.post({'operand_a': '1', 'operator': '+', 'operand_b': '2'}, client=client)

    def test_create_is_throttled_per_user(self):
        with self.throttle_rate('2/min'):
            self.assertEqual(self.valid_post().status_code, 201)
            self.assertEqual(self.valid_post().status_code, 201)
            response = self.valid_post()
            self.assertEqual(response.status_code, 429)
            self.assertIn('Retry-After', response)
            # Another user from the same client IP has their own allowance.
            other = APIClient()
            other.force_login(self.create_user('grace@example.com'))
            self.assertEqual(self.valid_post(client=other).status_code, 201)
        self.assertEqual(Operation.objects.filter(user=self.user).count(), 2)

    def test_list_and_delete_are_not_throttled(self):
        operation = self.make()
        with self.throttle_rate('1/min'):
            self.assertEqual(self.valid_post().status_code, 201)
            self.assertEqual(self.valid_post().status_code, 429)
            for _ in range(3):
                self.assertEqual(self.client.get(LIST_URL).status_code, 200)
            self.assertEqual(self.client.delete(detail_url(operation.pk)).status_code, 204)

    def test_anonymous_gets_401_not_429(self):
        self.client.logout()
        with self.throttle_rate('1/min'):
            for _ in range(3):
                self.assertEqual(self.valid_post().status_code, 401)

    def test_default_rate(self):
        self.assertEqual(ScopedRateThrottle.THROTTLE_RATES['operations_create'], '60/min')
