from rest_framework.request import Request
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView


class ClientIpScopedRateThrottle(ScopedRateThrottle):
    """ScopedRateThrottle that always counts per client IP.

    DRF's version counts per user id once the request is authenticated, so a client
    with a valid session would get a fresh allowance for login and register. The client
    IP comes from DRF's ``get_ident``: REMOTE_ADDR, or X-Forwarded-For only when
    ``NUM_PROXIES`` trusts a proxy.
    """

    def get_cache_key(self, request: Request, view: APIView) -> str:
        return self.cache_format % {'scope': self.scope, 'ident': self.get_ident(request)}
