from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

# Version of the HTTP API contract, which the frontend displays and checks. It is
# deliberately independent from the package version in pyproject.toml: it only
# changes when the API changes incompatibly.
API_VERSION = '1'


# This view only accepts safe methods (require_safe), so it never changes state and
# CSRF protection has nothing to protect. The exemption only makes unsafe methods
# get a clean 405 instead of a CSRF 403. Do NOT copy it onto a view that accepts
# POST, PUT, PATCH or DELETE.
@csrf_exempt
@require_safe
def health(request):
    """Liveness check for the frontend, load balancers and uptime monitors (GET or HEAD)."""
    return JsonResponse({'status': 'ok', 'service': 'ai-calculator-back', 'version': API_VERSION})
