from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET

API_VERSION = '1'


# Read-only endpoint: exempt from CSRF so unsupported methods get a clean 405
# instead of a CSRF 403.
@csrf_exempt
@require_GET
def health(request):
    """Liveness check used by the frontend to verify the API is reachable."""
    return JsonResponse({'status': 'ok', 'service': 'ai-calculator-back', 'version': API_VERSION})
