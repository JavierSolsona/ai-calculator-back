from django.middleware.common import CommonMiddleware
from django.utils.http import escape_leading_slashes


class SlashRedirectCommonMiddleware(CommonMiddleware):
    """CommonMiddleware that redirects a missing trailing slash with 301 for every method.

    Django's version raises a RuntimeError (a 500 page) for POST, PUT, PATCH and
    DELETE when DEBUG is on, but returns a 301 when DEBUG is off. This keeps the
    API's behaviour the same in development and production, as the API
    contract requires.
    """

    def get_full_path_with_slash(self, request):
        return escape_leading_slashes(request.get_full_path(force_append_slash=True))
