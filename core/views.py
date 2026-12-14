from collections.abc import Iterable

from rest_framework.negotiation import BaseContentNegotiation
from rest_framework.parsers import BaseParser
from rest_framework.permissions import AllowAny
from rest_framework.renderers import BaseRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

# Version of the HTTP API contract, which the frontend displays and checks. It is
# deliberately independent from the package version in pyproject.toml: it only
# changes when the API changes incompatibly.
API_VERSION = '1'


class IgnoreAcceptContentNegotiation(BaseContentNegotiation):
    """Always use the first renderer (JSON), whatever the ``Accept`` header says.

    Probes and load balancers may send ``Accept: text/plain`` (or similar); they must
    still get 200, not DRF's 406 Not Acceptable.
    """

    def select_parser(self, request: Request, parsers: Iterable[BaseParser]) -> BaseParser | None:
        return next(iter(parsers), None)

    def select_renderer(
        self, request: Request, renderers: Iterable[BaseRenderer], format_suffix: str | None = None
    ) -> tuple[BaseRenderer, str]:
        renderer = next(iter(renderers))
        return renderer, renderer.media_type


class HealthView(APIView):
    """Liveness check for the frontend, load balancers and uptime monitors (GET or HEAD).

    Public and stateless: no authentication (so no session or database access), no
    throttling. Only GET and HEAD are allowed; every other method, OPTIONS included,
    gets 405 with ``Allow: GET, HEAD``. CORS preflights are answered by the CORS
    middleware before reaching the view.
    """

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []
    content_negotiation_class = IgnoreAcceptContentNegotiation
    http_method_names = ['get', 'head']

    def get(self, request: Request) -> Response:
        return Response({'status': 'ok', 'service': 'ai-calculator-back', 'version': API_VERSION})
