from rest_framework import authentication
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request


class SessionAuthentication(authentication.SessionAuthentication):
    """DRF session authentication that answers unauthenticated requests with 401.

    DRF only returns 401 when the first authentication class provides a
    ``WWW-Authenticate`` value; plain SessionAuthentication has none, so DRF falls back
    to 403. Returning one lets clients tell "not logged in" (401) apart from
    "forbidden or CSRF failure" (403).
    """

    def authenticate_header(self, request: Request) -> str:
        return 'Session'


class CsrfEnforcedMixin:
    """Enforce CSRF on unsafe methods of a view, even for anonymous users.

    DRF views are csrf_exempt, and SessionAuthentication only checks CSRF once a user is
    logged in. Register and login are used anonymously, so without this mixin they
    would be open to login CSRF. A failure is a JSON 403 ``{"detail": "CSRF Failed: …"}``.

    Never use csrf_exempt on a view that accepts POST, PUT, PATCH or DELETE.
    """

    def initial(self, request: Request, *args, **kwargs) -> None:
        super().initial(request, *args, **kwargs)  # type: ignore[misc]
        if request.method not in SAFE_METHODS:
            SessionAuthentication().enforce_csrf(request)
