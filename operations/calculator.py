"""Pure calculation logic for two-number operations. Decimal only, never float."""

from decimal import ROUND_HALF_EVEN, Context, Decimal, DivisionByZero, InvalidOperation

from rest_framework import serializers

from .models import DECIMAL_PLACES, RESULT_MAX_DIGITS, Operator

DIVIDE_BY_ZERO_MESSAGE = 'Cannot divide by zero.'
OUT_OF_RANGE_MESSAGE = 'Result is out of range.'

# Far more than any operand pair needs (25 + 25 digits), so +, - and * are exact and
# division is rounded only once, by the quantize below.
_CONTEXT = Context(prec=60, rounding=ROUND_HALF_EVEN, traps=[InvalidOperation, DivisionByZero])
_QUANTUM = Decimal(1).scaleb(-DECIMAL_PLACES)
_MAX_INTEGER_DIGITS = RESULT_MAX_DIGITS - DECIMAL_PLACES


def compute(a: Decimal, op: str, b: Decimal) -> Decimal:
    """Return ``a op b`` rounded half-even to 10 decimal places.

    Raises a DRF ``ValidationError`` for division by zero (on ``operand_b``) and for a
    result that would not fit the ``result`` column (``non_field_errors``).
    """
    if op == Operator.ADD:
        raw = _CONTEXT.add(a, b)
    elif op == Operator.SUBTRACT:
        raw = _CONTEXT.subtract(a, b)
    elif op == Operator.MULTIPLY:
        raw = _CONTEXT.multiply(a, b)
    elif op == Operator.DIVIDE:
        if b.is_zero():
            raise serializers.ValidationError({'operand_b': [DIVIDE_BY_ZERO_MESSAGE]})
        raw = _CONTEXT.divide(a, b)
    else:
        raise ValueError(f'Unknown operator: {op!r}')

    # Checked before and after rounding: rounding can carry 99…9.99999999999 up a digit.
    if not raw.is_zero() and raw.adjusted() >= _MAX_INTEGER_DIGITS:
        raise serializers.ValidationError({'non_field_errors': [OUT_OF_RANGE_MESSAGE]})
    result = raw.quantize(_QUANTUM, context=_CONTEXT)
    if not result.is_zero() and result.adjusted() >= _MAX_INTEGER_DIGITS:
        raise serializers.ValidationError({'non_field_errors': [OUT_OF_RANGE_MESSAGE]})
    if result.is_zero():
        # Normalize -0 (e.g. -1 * 0) to 0.
        result = abs(result)
    return result


def format_decimal(value: Decimal) -> str:
    """Plain notation, no exponent, no trailing zeros: 100, 0.5, -2.5, 0."""
    if value.is_zero():
        return '0'
    text = format(value, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text
