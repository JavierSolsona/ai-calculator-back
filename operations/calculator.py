"""Pure calculation logic for arithmetic expressions. Decimal only, never float.

User input is parsed by a small hand-written tokenizer and recursive-descent parser: no
``eval``, no ``ast`` and no third-party parser. Grammar (left-associative)::

    expression := term (('+' | '-') term)*
    term       := factor (('*' | '/') factor)*
    factor     := NUMBER | '-' NUMBER | '(' expression ')'

``evaluate()`` checks, in this order: the length, the characters, the syntax, the number
count (2 to 5), each number's limits, and then computes (division by zero, out of range).
"""

import re
from dataclasses import dataclass
from decimal import (
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
)

from rest_framework import serializers

from .models import (
    DECIMAL_PLACES,
    EXPRESSION_MAX_LENGTH,
    MAX_NUMBERS,
    MIN_NUMBERS,
    OPERAND_MAX_DIGITS,
    RESULT_MAX_DIGITS,
)

FIELD = 'expression'

DIVIDE_BY_ZERO_MESSAGE = 'Cannot divide by zero.'
OUT_OF_RANGE_MESSAGE = 'Result is out of range.'
INVALID_EXPRESSION_MESSAGE = 'Invalid expression.'
UNBALANCED_PARENTHESES_MESSAGE = 'Parentheses are not balanced.'
TOO_FEW_NUMBERS_MESSAGE = 'Enter at least one operation.'
TOO_MANY_NUMBERS_MESSAGE = f'Use at most {MAX_NUMBERS} numbers.'
# Same text as DRF's CharField(max_length=...) gives.
TOO_LONG_MESSAGE = f'Ensure this field has no more than {EXPRESSION_MAX_LENGTH} characters.'

# Far more than 5 numbers of 25 digits need, so +, - and * are exact; divisions are
# rounded at 200 significant digits and the result only once more, by the final quantize.
_CONTEXT = Context(
    prec=200,
    rounding=ROUND_HALF_EVEN,
    traps=[InvalidOperation, DivisionByZero, Overflow],
)
_QUANTUM = Decimal(1).scaleb(-DECIMAL_PLACES)
_MAX_INTEGER_DIGITS = RESULT_MAX_DIGITS - DECIMAL_PLACES

# One token per match: a number (``12``, ``1.5``, ``5.``, ``.5``), an operator, a
# parenthesis or whitespace. Anything else ends the scan and is an invalid expression.
# ASCII digits only ("\d" would also match e.g. full-width or Arabic-Indic digits).
_TOKEN_RE = re.compile(
    r'(?P<number>[0-9]+(?:\.[0-9]*)?|\.[0-9]+)|(?P<symbol>[-+*/()])|(?P<space>\s+)'
)
_OPERATORS = frozenset('+-*/')

# Parentheses open at the same time. Each level costs about three Python frames in the
# parser, so the cap keeps parsing far from the recursion limit (a RecursionError would
# be a 500); far more than 5 numbers can use.
MAX_NESTING_DEPTH = 50

# Validates one number with the same limits and messages as the old operand fields.
_NUMBER_FIELD = serializers.DecimalField(
    max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES
)


def _error(message: str, field: str = FIELD) -> serializers.ValidationError:
    return serializers.ValidationError({field: [message]})


@dataclass(frozen=True)
class _Number:
    text: str  # As typed, with its unary minus if any (e.g. "-2.50").


@dataclass(frozen=True)
class _Group:
    inner: '_Node'


@dataclass(frozen=True)
class _BinOp:
    left: '_Node'
    op: str
    right: '_Node'


_Node = _Number | _Group | _BinOp


def _tokenize(text: str) -> list[str]:
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if match is None:
            raise _error(INVALID_EXPRESSION_MESSAGE)
        if match.lastgroup != 'space':
            tokens.append(match.group())
        pos = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[str]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.depth = 0  # Parentheses opened and not closed yet.

    def peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self) -> str | None:
        token = self.peek()
        self.pos += 1
        return token

    def parse(self) -> _Node:
        node = self.expression()
        rest = self.peek()
        if rest == ')':
            raise _error(UNBALANCED_PARENTHESES_MESSAGE)
        if rest is not None:
            # A number or "(" right after a complete operand: implicit multiplication
            # such as "2(3)" or "(2)3", or two numbers in a row ("1.2.3").
            raise _error(INVALID_EXPRESSION_MESSAGE)
        return node

    def expression(self) -> _Node:
        node = self.term()
        while self.peek() in ('+', '-'):
            op = self.take()
            assert op is not None
            node = _BinOp(node, op, self.term())
        return node

    def term(self) -> _Node:
        node = self.factor()
        while self.peek() in ('*', '/'):
            op = self.take()
            assert op is not None
            node = _BinOp(node, op, self.factor())
        return node

    def factor(self) -> _Node:
        current = self.take()
        if current is None:
            # Ran out of input after an operator or "(": inside an unclosed "(" that is
            # reported as unbalanced, otherwise it is a trailing operator.
            if self.depth > 0:
                raise _error(UNBALANCED_PARENTHESES_MESSAGE)
            raise _error(INVALID_EXPRESSION_MESSAGE)
        if current == '-':
            number = self.take()
            if number is None or not _is_number(number):
                raise _error(INVALID_EXPRESSION_MESSAGE)
            return _Number('-' + number)
        if current == '(':
            self.depth += 1
            if self.depth > MAX_NESTING_DEPTH:
                raise _error(INVALID_EXPRESSION_MESSAGE)
            inner = self.expression()
            closing = self.take()
            if closing is None:
                raise _error(UNBALANCED_PARENTHESES_MESSAGE)
            if closing != ')':
                raise _error(INVALID_EXPRESSION_MESSAGE)
            self.depth -= 1
            return _Group(inner)
        if _is_number(current):
            return _Number(current)
        raise _error(INVALID_EXPRESSION_MESSAGE)


def _is_number(token: str) -> bool:
    return token not in _OPERATORS and token not in ('(', ')')


def _numbers(node: _Node) -> list[_Number]:
    if isinstance(node, _Number):
        return [node]
    if isinstance(node, _Group):
        return _numbers(node.inner)
    return _numbers(node.left) + _numbers(node.right)


def _value(number: _Number) -> Decimal:
    try:
        return _NUMBER_FIELD.to_internal_value(number.text)
    except serializers.ValidationError as exc:
        assert isinstance(exc.detail, list)
        raise _error(str(exc.detail[0])) from None


def _compute(node: _Node, values: dict[int, Decimal]) -> Decimal:
    if isinstance(node, _Number):
        return values[id(node)]
    if isinstance(node, _Group):
        return _compute(node.inner, values)
    left = _compute(node.left, values)
    right = _compute(node.right, values)
    if node.op == '+':
        return _CONTEXT.add(left, right)
    if node.op == '-':
        return _CONTEXT.subtract(left, right)
    if node.op == '*':
        return _CONTEXT.multiply(left, right)
    if right.is_zero():
        raise _error(DIVIDE_BY_ZERO_MESSAGE)
    return _CONTEXT.divide(left, right)


def _canonical(node: _Node, values: dict[int, Decimal]) -> str:
    if isinstance(node, _Number):
        return format_decimal(values[id(node)])
    if isinstance(node, _Group):
        return f'({_canonical(node.inner, values)})'
    return f'{_canonical(node.left, values)} {node.op} {_canonical(node.right, values)}'


def _finalize(raw: Decimal) -> Decimal:
    """Round half-even to 10 places; reject results that do not fit the column."""
    # Checked before and after rounding: rounding can carry 99…9.99999999999 up a digit.
    if not raw.is_zero() and raw.adjusted() >= _MAX_INTEGER_DIGITS:
        raise _error(OUT_OF_RANGE_MESSAGE, 'non_field_errors')
    result = raw.quantize(_QUANTUM, context=_CONTEXT)
    if not result.is_zero() and result.adjusted() >= _MAX_INTEGER_DIGITS:
        raise _error(OUT_OF_RANGE_MESSAGE, 'non_field_errors')
    if result.is_zero():
        # Normalize -0 (e.g. -1 * 0) to 0.
        result = abs(result)
    return result


def evaluate(text: str) -> tuple[str, Decimal]:
    """Return ``(canonical expression, result)`` for an arithmetic expression.

    The result is rounded half-even to 10 decimal places (intermediate values are not
    rounded). The canonical expression has ASCII operators with one space around each
    binary operator, the user's parentheses kept, and numbers in ``format_decimal`` form.

    Raises a DRF ``ValidationError`` keyed on ``expression``, or on ``non_field_errors``
    for a result that would not fit the ``result`` column.
    """
    if len(text) > EXPRESSION_MAX_LENGTH:
        raise _error(TOO_LONG_MESSAGE)
    tokens = _tokenize(text)
    if not tokens:
        raise _error(INVALID_EXPRESSION_MESSAGE)
    tree = _Parser(tokens).parse()

    numbers = _numbers(tree)
    if len(numbers) < MIN_NUMBERS:
        raise _error(TOO_FEW_NUMBERS_MESSAGE)
    if len(numbers) > MAX_NUMBERS:
        raise _error(TOO_MANY_NUMBERS_MESSAGE)
    values = {id(number): _value(number) for number in numbers}

    result = _finalize(_compute(tree, values))
    canonical = _canonical(tree, values)
    if len(canonical) > EXPRESSION_MAX_LENGTH:
        raise _error(TOO_LONG_MESSAGE)
    return canonical, result


def format_decimal(value: Decimal) -> str:
    """Plain notation, no exponent, no trailing zeros: 100, 0.5, -2.5, 0."""
    if value.is_zero():
        return '0'
    text = format(value, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text
