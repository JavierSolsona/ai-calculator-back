from django.contrib.auth import authenticate, login, logout
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import CsrfEnforcedMixin
from .serializers import LoginSerializer, RegisterSerializer, UserSerializer
from .throttling import ClientIpScopedRateThrottle

INVALID_CREDENTIALS_MESSAGE = 'Invalid email or password.'


def user_payload(user) -> dict:
    return {'user': UserSerializer(user).data}


class CsrfView(APIView):
    """Set the csrftoken cookie and return the token for the X-CSRFToken header."""

    permission_classes = [AllowAny]
    http_method_names = ['get']

    @method_decorator(ensure_csrf_cookie)
    def get(self, request: Request) -> Response:
        return Response({'csrfToken': get_token(request._request)})


class RegisterView(CsrfEnforcedMixin, APIView):
    """Create an account. Does not log the new user in."""

    permission_classes = [AllowAny]
    throttle_classes = [ClientIpScopedRateThrottle]
    throttle_scope = 'auth_register'
    http_method_names = ['post']

    def post(self, request: Request) -> Response:
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(user_payload(user), status=status.HTTP_201_CREATED)


class LoginView(CsrfEnforcedMixin, APIView):
    """Start a session from email + password."""

    permission_classes = [AllowAny]
    throttle_classes = [ClientIpScopedRateThrottle]
    throttle_scope = 'auth_login'
    http_method_names = ['post']

    def post(self, request: Request) -> Response:
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # ModelBackend runs the password hasher even for unknown emails, so both
        # failures take about the same time and get the same message.
        user = authenticate(
            request._request,
            username=serializer.validated_data['email'],
            password=serializer.validated_data['password'],
        )
        if user is None:
            raise AuthenticationFailed(INVALID_CREDENTIALS_MESSAGE)
        # Rotates the session key and the CSRF token.
        login(request._request, user)
        return Response(user_payload(user))


class LogoutView(APIView):
    """End the session. CSRF is checked by SessionAuthentication (user is logged in)."""

    http_method_names = ['post']

    def post(self, request: Request) -> Response:
        logout(request._request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    """The logged-in user."""

    http_method_names = ['get']

    def get(self, request: Request) -> Response:
        return Response(user_payload(request.user))


class SessionView(APIView):
    """Session status: always 200, so a logged-out check logs no browser console error.

    Public and not throttled. The session cookie is still read (default
    SessionAuthentication), but only the requester's own user is ever returned.
    ``Cache-Control: no-store`` keeps browsers and proxies from reusing an answer across
    login and logout.
    """

    permission_classes = [AllowAny]
    http_method_names = ['get']

    @method_decorator(never_cache)
    def get(self, request: Request) -> Response:
        if request.user.is_authenticated:
            return Response({'authenticated': True, **user_payload(request.user)})
        return Response({'authenticated': False, 'user': None})
