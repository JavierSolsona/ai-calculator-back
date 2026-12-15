from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from .calculator import compute, format_decimal
from .models import DECIMAL_PLACES, OPERAND_MAX_DIGITS, Operation, Operator

NAIVE_DATETIME_MESSAGE = 'Include a timezone offset.'
FROM_NOT_BEFORE_TO_MESSAGE = '"from" must be earlier than "to".'


class PlainDecimalField(serializers.DecimalField):
    """Output a decimal as a string in plain notation: no exponent, no trailing zeros.

    DRF's ``normalize_output`` alone can produce ``"1E+2"``, which clients must never see.
    """

    def to_representation(self, value: Any) -> str:
        return format_decimal(Decimal(value))


class OperationSerializer(serializers.ModelSerializer):
    """Public view of an operation. Never includes ``user`` or ``deleted_at``."""

    operand_a = PlainDecimalField(max_digits=None, decimal_places=None, read_only=True)
    operand_b = PlainDecimalField(max_digits=None, decimal_places=None, read_only=True)
    result = PlainDecimalField(max_digits=None, decimal_places=None, read_only=True)

    class Meta:
        model = Operation
        fields = ['id', 'operand_a', 'operator', 'operand_b', 'result', 'created_at']
        read_only_fields = fields


class OperationCreateSerializer(serializers.Serializer):
    """Validate ``operand_a operator operand_b``, compute the result and store it."""

    operand_a = serializers.DecimalField(
        max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES
    )
    operator = serializers.ChoiceField(choices=Operator.values)
    operand_b = serializers.DecimalField(
        max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs['result'] = compute(attrs['operand_a'], attrs['operator'], attrs['operand_b'])
        return attrs

    def create(self, validated_data: dict[str, Any]) -> Operation:
        return Operation.objects.create(user=self.context['request'].user, **validated_data)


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
