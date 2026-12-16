from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from .calculator import evaluate, format_decimal
from .models import EXPRESSION_MAX_LENGTH, Operation

NAIVE_DATETIME_MESSAGE = 'Include a timezone offset.'
FROM_NOT_BEFORE_TO_MESSAGE = '"from" must be earlier than "to".'


class PlainDecimalField(serializers.DecimalField):
    """Output a decimal as a string in plain notation: no exponent, no trailing zeros.

    DRF's ``normalize_output`` alone can produce ``"1E+2"``, which clients must never see.
    """

    def to_representation(self, value: Any) -> str:
        return format_decimal(Decimal(value))


class OperationSerializer(serializers.ModelSerializer):
    """Public view of an operation. Never includes ``user``, ``deleted_at`` or the legacy
    ``operand_a`` / ``operator`` / ``operand_b`` columns."""

    result = PlainDecimalField(max_digits=None, decimal_places=None, read_only=True)

    class Meta:
        model = Operation
        fields = ['id', 'expression', 'result', 'created_at']
        read_only_fields = fields

    def to_representation(self, instance: Operation) -> dict[str, Any]:
        data = super().to_representation(instance)
        a, op, b = instance.operand_a, instance.operator, instance.operand_b
        if not data['expression'] and a is not None and op and b is not None:
            # A row inserted by pre-expression code during a rolling deploy gets the
            # database default '' (see migration 0002). Build the same "a op b" text the
            # migration backfill writes, so the API never returns an empty expression.
            data['expression'] = f'{format_decimal(a)} {op} {format_decimal(b)}'
        return data


class StrictCharField(serializers.CharField):
    """A ``CharField`` that only accepts JSON strings (DRF's also converts numbers)."""

    def to_internal_value(self, data: Any) -> str:
        if not isinstance(data, str):
            self.fail('invalid')
        return super().to_internal_value(data)


class OperationCreateSerializer(serializers.Serializer):
    """Validate an arithmetic expression, compute the result and store it."""

    expression = StrictCharField(max_length=EXPRESSION_MAX_LENGTH, trim_whitespace=True)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs['expression'], attrs['result'] = evaluate(attrs['expression'])
        return attrs

    def create(self, validated_data: dict[str, Any]) -> Operation:
        return Operation.objects.create(
            user=self.context['request'].user,
            expression=validated_data['expression'],
            result=validated_data['result'],
        )


class AwareDateTimeField(serializers.DateTimeField):
    """ISO 8601 datetime that must carry a timezone offset (or ``Z``)."""

    default_error_messages = {'naive': NAIVE_DATETIME_MESSAGE}

    def to_internal_value(self, value: Any):
        result = super().to_internal_value(value)
        parsed = parse_datetime(value) if isinstance(value, str) else None
        if parsed is not None and timezone.is_naive(parsed):
            self.fail('naive')
        return result


class OperationFilterSerializer(serializers.Serializer):
    """Query parameters of the list: ``from`` (inclusive) and ``to`` (exclusive)."""

    def get_fields(self) -> dict[str, serializers.Field]:
        # "from" is a Python keyword, so the fields cannot be class attributes.
        return {
            'from': AwareDateTimeField(required=False),
            'to': AwareDateTimeField(required=False),
        }

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        start, end = attrs.get('from'), attrs.get('to')
        if start is not None and end is not None and start >= end:
            raise serializers.ValidationError(FROM_NOT_BEFORE_TO_MESSAGE)
        return attrs

    def filters(self) -> dict[str, Any]:
        """Queryset lookups for the validated bounds."""
        lookups = {}
        if 'from' in self.validated_data:
            lookups['created_at__gte'] = self.validated_data['from']
        if 'to' in self.validated_data:
            lookups['created_at__lt'] = self.validated_data['to']
        return lookups
