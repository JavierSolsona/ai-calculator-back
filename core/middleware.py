from django.http import HttpResponsePermanentRedirect
from django.middleware.common import CommonMiddleware
from django.utils.http import escape_leading_slashes

# Methods for which a 301 is safe: clients may turn any other method into a body-less
# GET when they follow a 301, so those get a 308, which keeps the method and body.
REDIRECT_301_METHODS = frozenset({'GET', 'HEAD'})


class HttpResponsePermanentRedirectPreservingMethod(HttpResponsePermanentRedirect):
    status_code = 308


class SlashRedirectCommonMiddleware(CommonMiddleware):
    """CommonMiddleware with an APPEND_SLASH redirect that is safe for every method.

    A request whose URL lacks the trailing slash gets:
    - 301 for GET and HEAD
    - 308 for every other method, so the method and body are kept

    Django's version instead raises a RuntimeError (a 500 page) for POST, PUT, PATCH
    and DELETE when DEBUG is on, and returns a 301 that drops the body when DEBUG is
    off. This middleware behaves the same with DEBUG on or off.
    """

    def get_full_path_with_slash(self, request):
        # Same as Django's, minus the DEBUG RuntimeError.
        return escape_leading_slashes(request.get_full_path(force_append_slash=True))

    def process_response(self, request, response):
        if response.status_code == 404 and self.should_redirect_with_slash(request):
            redirect_class = (
                HttpResponsePermanentRedirect
                if request.method in REDIRECT_301_METHODS
                else HttpResponsePermanentRedirectPreservingMethod
            )
            return redirect_class(self.get_full_path_with_slash(request))
        return super().process_response(request, response)
