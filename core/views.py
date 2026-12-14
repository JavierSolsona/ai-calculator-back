from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

# Version of the HTTP API contract, which the frontend displays and checks. It is
# deliberately independent from the package version in pyproject.toml: it only
# changes when the API changes incompatibly.
API_VERSION = '1'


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
    http_method_names = ['get', 'head']

    def get(self, request: Request) -> Response:
        return Response({'status': 'ok', 'service': 'ai-calculator-back', 'version': API_VERSION})
