import importlib
import inspect
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest import mock

from django.apps import apps as global_apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework import serializers
from rest_framework.test import APIClient, APITestCase
from rest_framework.throttling import ScopedRateThrottle

from operations.calculator import (
    DIVIDE_BY_ZERO_MESSAGE,
    INVALID_EXPRESSION_MESSAGE,
    MAX_NESTING_DEPTH,
    OUT_OF_RANGE_MESSAGE,
    TOO_FEW_NUMBERS_MESSAGE,
    TOO_LONG_MESSAGE,
    TOO_MANY_NUMBERS_MESSAGE,
    UNBALANCED_PARENTHESES_MESSAGE,
    evaluate,
    format_decimal,
)
from operations.models import EXPRESSION_MAX_LENGTH, Operation

LIST_URL = '/api/operations/'
CSRF_URL = '/api/auth/csrf/'
NOT_AUTHENTICATED = {'detail': 'Authentication credentials were not provided.'}
NOT_FOUND = {'detail': 'Not found.'}
INVALID_PAGE = {'detail': 'Invalid page.'}
OPERATION_KEYS = {'id', 'expression', 'result', 'created_at'}


def detail_url(pk):
    return f'/api/operations/{pk}/'


def d(value):
    return Decimal(value)


class UrlTests(SimpleTestCase):
    def test_urls_resolve(self):
        self.assertEqual(reverse('operations:list'), LIST_URL)
        self.assertEqual(reverse('operations:detail', args=[1]), detail_url(1))


MAX_INT = '999999999999999'  # 15 integer digits: the largest whole number allowed.
BIGGEST = '999999999999999.9999999999'  # The largest number allowed.


class EvaluateTests(SimpleTestCase):
    def result(self, text):
        return format_decimal(evaluate(text)[1])

    def assert_results(self, cases):
        for text, expected in cases:
            with self.subTest(text):
                self.assertEqual(self.result(text), expected)

    def assert_error(self, text, message, field='expression'):
        with self.assertRaises(serializers.ValidationError) as ctx:
            evaluate(text)
        self.assertEqual(ctx.exception.detail, {field: [message]})

    def assert_errors(self, texts, message, field='expression'):
        for text in texts:
            with self.subTest(text):
                self.assert_error(text, message, field)

    def test_single_operations(self):
        self.assert_results(
            [
                ('2 + 3', '5'),
                ('2 - 3', '-1'),
                ('-4 * 2.5', '-10'),
                ('7 / 2', '3.5'),
                ('-1.5 + -1.5', '-3'),
                ('0.1 + 0.2', '0.3'),
                ('10 / 3', '3.3333333333'),
                ('2 / 3', '0.6666666667'),
                ('-2 / 3', '-0.6666666667'),
                ('0.00001 * 0.00001', '0.0000000001'),
                ('0.000001 * 0.00001', '0'),
                ('0.0000000001 / 0.0000000001', '1'),
            ]
        )

    def test_precedence_and_associativity(self):
        self.assert_results(
            [
                ('2 + 3 * 4', '14'),
                ('2 * 3 + 4', '10'),
                ('10 - 4 - 3', '3'),
                ('100 / 10 / 5', '2'),
                ('8 / 4 * 2', '4'),
                ('2 - 3 + 4', '3'),
                ('1 + 2 * 3 - 4 / 2', '5'),
            ]
        )

    def test_parentheses(self):
        self.assert_results(
            [
                ('(2 + 3) * 4', '20'),
                ('((1 + 2) * (3 + 4)) / 7', '3'),
                ('((5)) + 1', '6'),
                ('(7 + 5) * 2 - 4 / 2', '22'),
                ('10 - (4 - 3)', '9'),
                ('100 / (10 / 5)', '50'),
                ('(((((1 + 2)))))  * 3', '9'),
            ]
        )

    def test_nesting_depth_limit(self):
        self.assertEqual(MAX_NESTING_DEPTH, 50)
        depth = MAX_NESTING_DEPTH
        text = '(' * depth + '1 + 2' + ')' * depth
        self.assertEqual(evaluate(text), (text, d('3')))
        # Depth counts parentheses open at the same time, not in total.
        side_by_side = ' + '.join(['(' * 30 + '1' + ')' * 30] * 2)
        self.assertEqual(evaluate(side_by_side), (side_by_side, d('2')))
        self.assert_error(
            '(' * (depth + 1) + '1 + 2' + ')' * (depth + 1), INVALID_EXPRESSION_MESSAGE
        )

    def test_deepest_nesting_within_the_length_limit_is_a_validation_error(self):
        # Rejected by the depth cap, never a RecursionError (which would be a 500), even
        # with only 250 frames of headroom left (the cap needs about 150).
        texts = ['(' * EXPRESSION_MAX_LENGTH, '(' * (EXPRESSION_MAX_LENGTH - 1) + '1']
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(len(inspect.stack(0)) + 250)
        try:
            for text in texts:
                with self.subTest(len(text)):
                    self.assertEqual(len(text), EXPRESSION_MAX_LENGTH)
                    self.assert_error(text, INVALID_EXPRESSION_MESSAGE)
        finally:
            sys.setrecursionlimit(limit)

    def test_number_count(self):
        self.assert_results(
            [
                ('1 + 2 + 3 + 4 + 5', '15'),
                ('(1 + 2) * (3 - -4) / -5', '-4.2'),
                ('((((1 + 2) + 3) + 4) + 5)', '15'),
            ]
        )
        self.assert_errors(
            ['1 + 2 + 3 + 4 + 5 + 6', '(1 + 2) * (3 + 4) * (5 + 6)'],
            TOO_MANY_NUMBERS_MESSAGE,
        )
        self.assert_errors(['5', '(5)', '-5', '((-5))', '0'], TOO_FEW_NUMBERS_MESSAGE)

    def test_unary_minus(self):
        self.assert_results(
            [
                ('-3 + 2', '-1'),
                ('2 * -3', '-6'),
                ('5 - -2', '7'),
                ('2 * - 3', '-6'),
                ('(-3 + 1) * 2', '-4'),
                ('-0.5 - -0.5', '0'),
            ]
        )
        self.assert_errors(
            ['-(2) + 1', '+3 + 1', '--3 + 1', '2 + +3', '2 - --3', '2 * -', '-'],
            INVALID_EXPRESSION_MESSAGE,
        )

    def test_unbalanced_parentheses(self):
        self.assert_errors(
            ['(2 + 3', '2 + 3)', '((2 + 3) * 4', '(2 + 3)) * 4', '(2 +', '((', '(2) * (3 +'],
            UNBALANCED_PARENTHESES_MESSAGE,
        )
        # Balanced but incomplete: a syntax error, not an unbalanced one.
        self.assert_errors(['(2) +', '(1 + 2) * 3 -'], INVALID_EXPRESSION_MESSAGE)

    def test_syntax_errors(self):
        self.assert_errors(
            [
                ')(',
                '()',
                '() + 1',
                '2 + ()',
                '2(3)',
                '(2)(3)',
                '(2)3',
                '(2(3)) + 1',
                '(2 3) + 1',
                '2 3',
                '1.2.3 + 1',
                '2 +',
                '* 2',
                '2 + * 3',
                '2 ** 3',
                '',
                '   ',
                'abc',
                '2 + x',
                '1e5 + 1',
                '2,5 + 1',
                '2 × 3',
                '2 ÷ 3',
                '2 − 3',
                '2 % 3',
                '2 ^ 3',
                '.',
                '. + 1',
                'NaN + 1',
                'Infinity + 1',
                '２ + 3',  # Full-width digit: only ASCII 0-9 are numbers.
                '٣ + 1',  # Arabic-Indic digit.
            ],
            INVALID_EXPRESSION_MESSAGE,
        )

    def test_number_forms(self):
        self.assertEqual(evaluate('5. + .5'), ('5 + 0.5', d('5.5')))
        self.assertEqual(evaluate('007 * 2.50'), ('7 * 2.5', d('17.5')))

    def test_whitespace_is_ignored(self):
        self.assertEqual(evaluate('\t(2+3)\n*4 '), ('(2 + 3) * 4', d('20')))

    def test_division_by_zero(self):
        self.assert_errors(
            [
                '1 / 0',
                '1 / -0',
                '5 / 0.000',
                '1 / 0.0000000000',
                '5 / (2 - 2)',
                '1 + 2 / (3 * 0)',
                '(1 / 0) * 0',
            ],
            DIVIDE_BY_ZERO_MESSAGE,
        )

    def test_number_limits(self):
        self.assert_error(
            '1' * 16 + ' + 1',
            'Ensure that there are no more than 15 digits before the decimal point.',
        )
        self.assert_error(
            '1 + 0.00000000001', 'Ensure that there are no more than 10 decimal places.'
        )
        self.assert_error(
            '1 + -' + '1' * 16 + '.' + '1' * 10,
            'Ensure that there are no more than 25 digits in total.',
        )
        # Leading zeros do not count.
        self.assertEqual(self.result('000' + MAX_INT + ' + 0'), MAX_INT)

    def test_largest_numbers_are_accepted(self):
        self.assertEqual(self.result(f'{BIGGEST} + -0.0000000001'), '999999999999999.9999999998')
        # (1e15 - 1e-10)² = 1e30 - 2e5 + 1e-20, rounded to 10 places.
        self.assertEqual(self.result(f'{BIGGEST} * {BIGGEST}'), '9' * 24 + '800000')

    def test_only_the_final_result_is_rounded(self):
        self.assert_results(
            [
                ('1 / 3 * 3', '1'),
                ('2 / 3 * 3', '2'),
                ('1 / 3 + 1 / 3 + 1', '1.6666666667'),
                ('10 / 3 * 3 / 10', '1'),
                ('10 / 3', '3.3333333333'),
                ('2 / 3', '0.6666666667'),
                ('0.0000000001 / 3 * 3', '0.0000000001'),
            ]
        )

    def test_rounding_is_half_even_to_10_places(self):
        self.assert_results(
            [
                ('0.0000000001 / 2', '0'),  # 0.00000000005 -> 0
                ('0.0000000003 / 2', '0.0000000002'),  # 0.00000000015 -> ...2
                ('0.0000000005 / 2', '0.0000000002'),  # 0.00000000025 -> ...2
                ('0.0000000007 / 2', '0.0000000004'),  # 0.00000000035 -> ...4
            ]
        )

    def test_negative_zero_is_normalized(self):
        for text in ('-1 * 0', '0 / -5', '-0 + -0', '-0.0000000001 / 3'):
            with self.subTest(text):
                result = evaluate(text)[1]
                self.assertFalse(result.is_signed())
                self.assertEqual(format_decimal(result), '0')

    def test_out_of_range(self):
        self.assert_errors(
            [
                f'{MAX_INT} * {MAX_INT} * {MAX_INT}',
                f'{MAX_INT} / 0.0000000001 / 0.0000000001',
                f'{MAX_INT} * {MAX_INT} * 1000',
            ],
            OUT_OF_RANGE_MESSAGE,
            field='non_field_errors',
        )

    # MAX_INT * 1e15 (written as 1e14 * 10: 1e15 has 16 digits) has 30 integer digits.
    SHIFTED = f'{MAX_INT} * 100000000000000 * 10'

    def test_largest_result_fits(self):
        # 30 nines and 10 decimal nines: exactly the largest value the column holds.
        self.assertEqual(self.result(f'{self.SHIFTED} + {BIGGEST}'), '9' * 30 + '.' + '9' * 10)

    def test_just_above_the_largest_result(self):
        self.assert_error(
            f'{self.SHIFTED} + {MAX_INT} + 1', OUT_OF_RANGE_MESSAGE, field='non_field_errors'
        )

    def test_rounding_up_out_of_range(self):
        # BIGGEST² + 199999.9999999999 = 1e30 - 1e-10 + 1e-20; adding 5e-11 keeps it below
        # 1e30 (fits before rounding) but it rounds up to 1e30, which does not fit.
        self.assert_error(
            f'{BIGGEST} * {BIGGEST} + 199999.9999999999 + 0.0000000001 / 2',
            OUT_OF_RANGE_MESSAGE,
            field='non_field_errors',
        )

    def test_canonical_form(self):
        cases = [
            (' ( 2.50+3 )*4/-1 ', '(2.5 + 3) * 4 / -1'),
            ('(7+5)*2-4/2', '(7 + 5) * 2 - 4 / 2'),
            ('((5))+1', '((5)) + 1'),
            ('5--2', '5 - -2'),
            ('-0 + .5', '0 + 0.5'),
            ('2*-3.000', '2 * -3'),
            ('0.1000000000 + 007.', '0.1 + 7'),
        ]
        for text, canonical in cases:
            with self.subTest(text):
                self.assertEqual(evaluate(text)[0], canonical)

    def test_canonical_form_round_trips(self):
        for text in (
            ' ( 2.50+3 )*4/-1 ',
            '10 - (4 - 3) - -2',
            '((1 + 2) * (3 + 4)) / 7',
            '1 / 3 * 3',
            '-.5 * (2 - (3 / 7))',
        ):
            with self.subTest(text):
                canonical, result = evaluate(text)
                self.assertEqual(evaluate(canonical), (canonical, result))

    def test_length_limit(self):
        padding = EXPRESSION_MAX_LENGTH - len('1 + 2')
        exactly = ' ' * padding + '1 + 2'
        self.assertEqual(len(exactly), 255)
        self.assertEqual(evaluate(exactly), ('1 + 2', d('3')))
        self.assert_error(' ' + exactly, TOO_LONG_MESSAGE)
        self.assertEqual(TOO_LONG_MESSAGE, 'Ensure this field has no more than 255 characters.')

    def test_canonical_form_longer_than_the_limit_is_rejected(self):
        # 254 characters typed: five ".1" each in 24 parentheses, joined by "+". The
        # canonical text adds a "0" per number and a space on each side of the 4
        # operators: 267 characters.
        group = '(' * 24 + '.1' + ')' * 24
        text = '+'.join([group] * 5)
        self.assertEqual(len(text), 254)
        self.assert_error(text, TOO_LONG_MESSAGE)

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

    def make(self, user=None, created_at=None, expression='1 + 2', result='3', deleted=False):
        operation = Operation.objects.create(
            user=user or self.user, expression=expression, result=d(result)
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
        response = self.post({'expression': '(2 + 3) * 4'})
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertEqual(set(body), {'operation'})
        operation = Operation.objects.get()
        self.assertEqual(set(body['operation']), OPERATION_KEYS)
        self.assertEqual(body['operation']['id'], operation.pk)
        self.assertEqual(body['operation']['expression'], '(2 + 3) * 4')
        self.assertEqual(body['operation']['result'], '20')
        self.assertTrue(body['operation']['created_at'].endswith('Z'))
        self.assertEqual(operation.user, self.user)
        self.assertIsNone(operation.deleted_at)
        self.assertEqual(operation.expression, '(2 + 3) * 4')
        self.assertEqual(operation.result, d('20'))
        # Legacy two-number columns stay empty on new rows.
        self.assertIsNone(operation.operand_a)
        self.assertIsNone(operation.operator)
        self.assertIsNone(operation.operand_b)

    def test_results(self):
        cases = [
            ('10 / 3', '3.3333333333'),
            ('2 + 3 * 4', '14'),
            ('(7 + 5) * 2 - 4 / 2', '22'),
            ('1 / 3 * 3', '1'),
            ('-3 + 2', '-1'),
            ('-1 * 0', '0'),
            ('0.1 + 0.2', '0.3'),
        ]
        for expression, expected in cases:
            with self.subTest(expression):
                response = self.post({'expression': expression})
                self.assertEqual(response.status_code, 201, response.content)
                operation = response.json()['operation']
                self.assertEqual(
                    (operation['expression'], operation['result']), (expression, expected)
                )

    def test_canonical_expression_is_stored_and_echoed(self):
        response = self.post({'expression': ' (2.50+3)*4 '})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['expression'], '(2.5 + 3) * 4')
        self.assertEqual(response.json()['operation']['result'], '22')
        self.assertEqual(Operation.objects.get().expression, '(2.5 + 3) * 4')

    def test_number_limits_accepted(self):
        response = self.post({'expression': '999999999999999.9999999999 + -0.0000000001'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['result'], '999999999999999.9999999998')

    def test_five_numbers_accepted(self):
        response = self.post({'expression': '(1 + 2) * (3 - -4) / -5'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['result'], '-4.2')

    def assert_rejected(self, data, expected):
        response = self.post(data)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json(), expected)
        self.assertFalse(Operation.objects.exists())

    def assert_expression_rejected(self, expression, message, field='expression'):
        self.assert_rejected({'expression': expression}, {field: [message]})

    def test_expression_errors_are_rejected_and_not_stored(self):
        cases = [
            ('8 / 0', DIVIDE_BY_ZERO_MESSAGE),
            ('5 / (2 - 2)', DIVIDE_BY_ZERO_MESSAGE),
            ('1 + 2 + 3 + 4 + 5 + 6', TOO_MANY_NUMBERS_MESSAGE),
            ('5', TOO_FEW_NUMBERS_MESSAGE),
            ('(5)', TOO_FEW_NUMBERS_MESSAGE),
            ('(2 + 3', UNBALANCED_PARENTHESES_MESSAGE),
            ('2 + 3)', UNBALANCED_PARENTHESES_MESSAGE),
            ('()', INVALID_EXPRESSION_MESSAGE),
            ('2(3)', INVALID_EXPRESSION_MESSAGE),
            ('2 +', INVALID_EXPRESSION_MESSAGE),
            ('1e5 + 1', INVALID_EXPRESSION_MESSAGE),
            ('2 × 3', INVALID_EXPRESSION_MESSAGE),
            ('abc', INVALID_EXPRESSION_MESSAGE),
            ('(' * 255, INVALID_EXPRESSION_MESSAGE),
            ('(' * 254 + '1', INVALID_EXPRESSION_MESSAGE),
            (
                '1' * 16 + ' + 1',
                'Ensure that there are no more than 15 digits before the decimal point.',
            ),
            ('1 + 0.00000000001', 'Ensure that there are no more than 10 decimal places.'),
            (
                '1' * 16 + '.' + '1' * 10 + ' + 1',
                'Ensure that there are no more than 25 digits in total.',
            ),
        ]
        for expression, message in cases:
            with self.subTest(expression):
                self.assert_expression_rejected(expression, message)

    def test_out_of_range_is_a_non_field_error(self):
        self.assert_expression_rejected(
            '999999999999999 * 999999999999999 * 999999999999999',
            OUT_OF_RANGE_MESSAGE,
            field='non_field_errors',
        )

    def test_length_limit_applies_after_trimming(self):
        padded = ' ' * 300 + '1 + 2' + ' ' * 300
        response = self.post({'expression': padded})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['expression'], '1 + 2')

    def test_255_characters_accepted(self):
        expression = '1 +' + ' ' * (EXPRESSION_MAX_LENGTH - 5) + ' 2'
        self.assertEqual(len(expression), EXPRESSION_MAX_LENGTH)
        response = self.post({'expression': expression})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['operation']['expression'], '1 + 2')

    def test_256_characters_rejected(self):
        expression = '1 +' + ' ' * (EXPRESSION_MAX_LENGTH - 4) + ' 2'
        self.assertEqual(len(expression), EXPRESSION_MAX_LENGTH + 1)
        self.assert_expression_rejected(expression, TOO_LONG_MESSAGE)

    def test_missing_expression(self):
        self.assert_rejected({}, {'expression': ['This field is required.']})

    def test_null_expression(self):
        self.assert_rejected({'expression': None}, {'expression': ['This field may not be null.']})

    def test_blank_expression(self):
        for value in ('', '   '):
            with self.subTest(value=value):
                self.assert_rejected(
                    {'expression': value}, {'expression': ['This field may not be blank.']}
                )

    def test_non_string_expression(self):
        for value in (5, 2.5, True, [1, '+', 2], {'a': 1}):
            with self.subTest(value=value):
                self.assert_rejected({'expression': value}, {'expression': ['Not a valid string.']})

    def test_legacy_body_is_rejected(self):
        self.assert_rejected(
            {'operand_a': '1', 'operator': '+', 'operand_b': '2'},
            {'expression': ['This field is required.']},
        )

    def test_extra_fields_are_ignored(self):
        other = self.create_user('grace@example.com')
        response = self.post(
            {
                'expression': '1 + 1',
                'operand_a': '5',
                'operator': '*',
                'operand_b': '5',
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
        self.assertIsNone(operation.operand_a)
        self.assertIsNone(operation.operator)
        self.assertIsNone(operation.operand_b)

    def test_anonymous_gets_401(self):
        self.client.logout()
        response = self.post({'expression': '1 + 1'})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), NOT_AUTHENTICATED)
        self.assertEqual(response['WWW-Authenticate'], 'Session')
        self.assertFalse(Operation.objects.exists())

    def test_form_encoded_body_returns_415(self):
        response = self.client.post(
            LIST_URL,
            'expression=1+%2B+1',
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
            expression='(7 + 5) * 2 - 4 / 2',
            result='22',
        )
        self.assertEqual(
            self.get().json()['operations'][0],
            {
                'id': operation.pk,
                'expression': '(7 + 5) * 2 - 4 / 2',
                'result': '22',
                'created_at': '2026-12-14T10:15:30.123456Z',
            },
        )

    def test_legacy_columns_are_not_returned(self):
        Operation.objects.create(
            user=self.user,
            expression='10 / 3',
            operand_a=d('10'),
            operator='/',
            operand_b=d('3'),
            result=d('3.3333333333'),
        )
        operation = self.get().json()['operations'][0]
        self.assertEqual(set(operation), OPERATION_KEYS)
        self.assertEqual(operation['expression'], '10 / 3')

    def test_legacy_row_with_empty_expression_is_listed_as_a_op_b(self):
        # A row inserted by old code during a rolling deploy has the database default ''
        # (see migration 0002); the list still returns a non-empty, canonical expression.
        for a, op, b, _ in LEGACY_ROWS:
            Operation.objects.create(
                user=self.user,
                expression='',
                operand_a=d(a),
                operator=op,
                operand_b=d(b),
                result=d('0'),
            )
        response = self.get(page_size=50)
        self.assertEqual(response.status_code, 200)
        expressions = [op['expression'] for op in response.json()['operations']]
        self.assertCountEqual(expressions, [expected for *_, expected in LEGACY_ROWS])
        for expression in expressions:
            with self.subTest(expression):
                self.assertEqual(evaluate(expression)[0], expression)

    def test_created_at_without_microseconds(self):
        self.make(created_at=datetime(2026, 12, 14, 10, 15, 30, tzinfo=UTC))
        self.assertEqual(self.get().json()['operations'][0]['created_at'], '2026-12-14T10:15:30Z')

    def test_large_values_have_no_exponent(self):
        self.make(expression='100 * 1', result='100')
        operation = self.get().json()['operations'][0]
        self.assertEqual(operation['result'], '100')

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
        operation = self.make(expression='(1 + 2) * 3', result='9')
        operation.refresh_from_db()
        self.assertEqual(str(operation), '(1 + 2) * 3 = 9.0000000000')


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
        self.assert_csrf_failure(self.post({'expression': '1 + 1'}))
        self.assertFalse(Operation.objects.exists())

    def test_post_with_token_succeeds(self):
        response = self.post(
            {'expression': '1 + 1'},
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
        return self.post({'expression': '1 + 2'}, client=client)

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


migration_0002 = importlib.import_module('operations.migrations.0002_operation_expression')

# (operand_a, operator, operand_b, expected expression) for legacy two-number rows.
LEGACY_ROWS = [
    ('10', '/', '3', '10 / 3'),
    ('5', '-', '-2', '5 - -2'),
    ('2.5000000000', '*', '4', '2.5 * 4'),
    ('-0', '+', '0.0000000001', '0 + 0.0000000001'),
    ('999999999999999.9999999999', '*', '100', '999999999999999.9999999999 * 100'),
]


class ExpressionBackfillTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='ada@example.com')

    def legacy(self, a, op, b, deleted=False):
        return Operation.objects.create(
            user=self.user,
            expression='',
            operand_a=d(a),
            operator=op,
            operand_b=d(b),
            result=d('0'),
            deleted_at=datetime.now(UTC) if deleted else None,
        )

    def test_backfill_writes_a_op_b(self):
        rows = [(self.legacy(a, op, b), expected) for a, op, b, expected in LEGACY_ROWS]
        deleted = self.legacy('1', '+', '2', deleted=True)
        migration_0002.backfill_expression(global_apps, None)
        for row, expected in rows:
            with self.subTest(expected):
                row.refresh_from_db()
                self.assertEqual(row.expression, expected)
        deleted.refresh_from_db()
        self.assertEqual(deleted.expression, '1 + 2')

    def test_backfilled_expressions_are_canonical(self):
        # The new grammar accepts every backfilled row and keeps its text unchanged.
        for a, op, b, expected in LEGACY_ROWS:
            with self.subTest(expected):
                self.assertEqual(migration_0002.legacy_expression(d(a), op, d(b)), expected)
                self.assertEqual(evaluate(expected)[0], expected)

    def test_reverse_allowed_with_only_legacy_rows(self):
        self.legacy('1', '+', '2')
        migration_0002.refuse_if_expression_only_rows(global_apps, None)

    def test_reverse_refuses_expression_only_rows(self):
        self.legacy('1', '+', '2')
        Operation.objects.create(user=self.user, expression='(1 + 2) * 3', result=d('9'))
        with self.assertRaises(RuntimeError):
            migration_0002.refuse_if_expression_only_rows(global_apps, None)


class ExpressionMigrationTests(TransactionTestCase):
    """Runs the real migration: rows written with the 0001 schema get an expression."""

    MIGRATE_FROM = [('operations', '0001_initial')]
    MIGRATE_TO = [('operations', '0002_operation_expression')]

    def tearDown(self):
        # Leave the test database on the latest schema for the following tests.
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def test_forward_backfills_and_reverse_restores(self):
        old_apps = self.migrate(self.MIGRATE_FROM)
        OldUser = old_apps.get_model('auth', 'User')
        OldOperation = old_apps.get_model('operations', 'Operation')
        user = OldUser.objects.create(username='ada@example.com')
        legacy = OldOperation.objects.create(
            user=user, operand_a=d('5'), operator='-', operand_b=d('-2'), result=d('7')
        )

        new_apps = self.migrate(self.MIGRATE_TO)
        NewOperation = new_apps.get_model('operations', 'Operation')
        row = NewOperation.objects.get(pk=legacy.pk)
        self.assertEqual(row.expression, '5 - -2')
        self.assertEqual((row.operand_a, row.operator, row.operand_b), (d('5'), '-', d('-2')))

        # Reversible while only legacy rows exist; the legacy data is intact.
        old_apps = self.migrate(self.MIGRATE_FROM)
        row = old_apps.get_model('operations', 'Operation').objects.get(pk=legacy.pk)
        self.assertEqual((row.operand_a, row.operator, row.operand_b), (d('5'), '-', d('-2')))

    def test_old_code_can_still_insert_after_the_migration(self):
        # Rolling deploy: a replica still running the 0001 code inserts without the
        # expression column once 0002 is applied. The database default keeps it working.
        old_apps = self.migrate(self.MIGRATE_FROM)
        OldOperation = old_apps.get_model('operations', 'Operation')
        user = old_apps.get_model('auth', 'User').objects.create(username='ada@example.com')

        self.migrate(self.MIGRATE_TO)
        legacy = OldOperation.objects.create(
            user_id=user.pk, operand_a=d('1'), operator='+', operand_b=d('2'), result=d('3')
        )
        row = Operation.objects.get(pk=legacy.pk)
        self.assertEqual(row.expression, '')
        self.assertEqual((row.operand_a, row.operator, row.operand_b), (d('1'), '+', d('2')))

    def test_reverse_refuses_once_expression_rows_exist(self):
        new_apps = self.migrate(self.MIGRATE_TO)
        user = new_apps.get_model('auth', 'User').objects.create(username='ada@example.com')
        new_apps.get_model('operations', 'Operation').objects.create(
            user=user, expression='(1 + 2) * 3', result=d('9')
        )
        with self.assertRaises(RuntimeError):
            self.migrate(self.MIGRATE_FROM)
