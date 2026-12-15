from django.conf import settings
from django.db import models
from django.utils import timezone

# Limits shared with the frontend (see tasks/calculator/api-contract.md): operands have
# at most 15 integer digits and 10 decimal places.
OPERAND_MAX_DIGITS = 25
RESULT_MAX_DIGITS = 40
DECIMAL_PLACES = 10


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
    """A completed two-number calculation, stored for its user's history.

    Rows are never deleted by the API: ``soft_delete()`` sets ``deleted_at`` and the
    row disappears from every listing.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='operations'
    )
    operand_a = models.DecimalField(max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES)
    operator = models.CharField(max_length=1, choices=Operator.choices)
    operand_b = models.DecimalField(max_digits=OPERAND_MAX_DIGITS, decimal_places=DECIMAL_PLACES)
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
        return f'{self.operand_a} {self.operator} {self.operand_b} = {self.result}'

    def soft_delete(self) -> bool:
        """Soft-delete this row if it is still alive; return whether this call deleted it."""
        deleted = Operation.objects.filter(pk=self.pk).soft_delete() > 0
        self.refresh_from_db(fields=['deleted_at'])
        return deleted
