from typing import Any

from django.contrib.auth import password_validation
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from rest_framework import serializers

# Limits shared with the frontend (see tasks/register-login/api-contract.md).
NAME_MIN_LENGTH = 3
NAME_MAX_LENGTH = 150
# Well within auth.User.username's 150 characters; raise it there if ever needed.
EMAIL_MAX_LENGTH = 50
PASSWORD_MIN_LENGTH = 16

EMAIL_TAKEN_MESSAGE = 'An account with this email already exists.'


def normalize_email(email: str) -> str:
    """Trimmed, fully lower-cased email: the stored username and the login key."""
    return email.strip().lower()


class UserSerializer(serializers.ModelSerializer):
    """Public view of a user. Never includes the password or its hash."""

    name = serializers.CharField(source='first_name', read_only=True)

    class Meta:
        model = User
        fields = ['id', 'name', 'email']
        read_only_fields = fields


class RegisterSerializer(serializers.Serializer):
    name = serializers.CharField(
        min_length=NAME_MIN_LENGTH,
        max_length=NAME_MAX_LENGTH,
        trim_whitespace=True,
        error_messages={
            'min_length': f'Name must be at least {NAME_MIN_LENGTH} characters.',
            'max_length': f'Name must be at most {NAME_MAX_LENGTH} characters.',
        },
    )
    email = serializers.EmailField(
        max_length=EMAIL_MAX_LENGTH,
        error_messages={
            'max_length': f'Email must be at most {EMAIL_MAX_LENGTH} characters.',
        },
    )
    password = serializers.CharField(
        min_length=PASSWORD_MIN_LENGTH,
        write_only=True,
        trim_whitespace=False,
        style={'input_type': 'password'},
        error_messages={
            'min_length': f'Password must be at least {PASSWORD_MIN_LENGTH} characters.',
        },
    )

    def validate_email(self, value: str) -> str:
        email = normalize_email(value)
        if User.objects.filter(Q(username__iexact=email) | Q(email__iexact=email)).exists():
            raise serializers.ValidationError(EMAIL_TAKEN_MESSAGE)
        return email

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        # username would hold the same email, but is left out so the similarity message
        # says "email address" instead of "username", which users never see.
        candidate = User(email=attrs['email'], first_name=attrs['name'])
        try:
            password_validation.validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data: dict[str, Any]) -> User:
        email = validated_data['email']
        try:
            # A concurrent registration can pass validate_email; the unique username
            # column catches it here.
            with transaction.atomic():
                return User.objects.create_user(
                    username=email,
                    email=email,
                    password=validated_data['password'],
                    first_name=validated_data['name'],
                )
        except IntegrityError as exc:
            raise serializers.ValidationError({'email': [EMAIL_TAKEN_MESSAGE]}) from exc


class LoginSerializer(serializers.Serializer):
    # Only "required" rules here: length rules would reveal the password policy.
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True, trim_whitespace=False, style={'input_type': 'password'}
    )

    def validate_email(self, value: str) -> str:
        return normalize_email(value)
