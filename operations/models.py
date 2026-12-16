from django.conf import settings
from django.db import models
from django.utils import timezone

# Limits shared with the frontend (see tasks/add-calculator-capabilities/api-contract.md):
# an expression has at most 255 characters and 2 to 5 numbers; each number has at most
# 15 integer digits and 10 decimal places (25 digits in total).
OPERAND_MAX_DIGITS = 25
RESULT_MAX_DIGITS = 40
DECIMAL_PLACES = 10
EXPRESSION_MAX_LENGTH = 255
MIN_NUMBERS = 2
MAX_NUMBERS = 5


class Operator(models.TextChoices):
    ADD = '+', 'add'
    SUBTRACT = '-', 'subtract'
    MULTIPLY = '*', 'multiply'
    DIVIDE = '/', 'divide'


class OperationQuerySet(models.QuerySet):
    def alive(self) -> 'OperationQuerySet':
        """Operations that have not been soft-deleted."""
        return self.filter(deleted_at__isnull=True)

    def soft_delete(self) -> int:
        """Mark the alive operations in this queryset as deleted; return how many changed.

        A single conditional ``UPDATE ... WHERE deleted_at IS NULL``: of two concurrent
        calls on the same row only one matches it, so the first timestamp is kept.
        """
        return self.alive().update(deleted_at=timezone.now())


class Operation(models.Model):
    """A completed calculation (an arithmetic expression), stored for its user's history.

    ``expression`` is the canonical text (see ``calculator.evaluate``). ``operand_a``,
    ``operator`` and ``operand_b`` are legacy columns from two-number calculations: kept
    for the rows created before expressions existed, ``NULL`` on new rows.

    Rows are never deleted by the API: ``soft_delete()`` sets ``deleted_at`` and the
    row disappears from every listing.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='operations'
    )
    # db_default '' only so code from before this column can still insert during a
    # rolling deploy (see migration 0002); new code always sets the expression.
    expression = models.CharField(max_length=EXPRESSION_MAX_LENGTH, db_default='')
    operand_a = models.DecimalField(
        max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES, null=True, blank=True
    )
    # Legacy column: NULL (not '') means "no operator", like the two operand columns.
    operator = models.CharField(  # noqa: DJ001
        max_length=1, choices=Operator.choices, null=True, blank=True
    )
    operand_b = models.DecimalField(
        max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES, null=True, blank=True
    )
    result = models.DecimalField(max_digits=RESULT_MAX_DIGITS, decimal_places=DECIMAL_PLACES)
    created_at = models.DateTimeField(auto_now_add=True)
    deleted_at = models.DateTimeField(null=True, blank=True, default=None)

    objects = OperationQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['user', 'deleted_at', 'created_at'], name='operation_user_alive_created'
            ),
        ]

    def __str__(self) -> str:
        return f'{self.expression} = {self.result}'

    def soft_delete(self) -> bool:
        """Soft-delete this row if it is still alive; return whether this call deleted it."""
        deleted = Operation.objects.filter(pk=self.pk).soft_delete() > 0
        self.refresh_from_db(fields=['deleted_at'])
        return deleted
