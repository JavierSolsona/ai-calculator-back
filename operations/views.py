from django.http import Http404
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle, ScopedRateThrottle
from rest_framework.views import APIView

from .models import Operation
from .pagination import OperationPagination
from .serializers import OperationCreateSerializer, OperationFilterSerializer, OperationSerializer


class OperationListCreateView(APIView):
    """List the current user's operations (paginated, date-filtered) or store a new one.

    Logged in only; CSRF on POST is checked by SessionAuthentication.
    """

    http_method_names = ['get', 'post']
    # Only POST is throttled (per user, see get_throttles): each call stores a row.
    throttle_scope = 'operations_create'

    def get_throttles(self) -> list[BaseThrottle]:
        if self.request.method == 'POST':
            return [ScopedRateThrottle()]
        return []

    # no-store: the history must not be reused from a browser or proxy cache after
    # logout (e.g. shown to the next user of the same browser).
    @method_decorator(never_cache)
    def get(self, request: Request) -> Response:
        filters = OperationFilterSerializer(data=request.query_params)
        filters.is_valid(raise_exception=True)
        queryset = (
            Operation.objects.alive()
            .filter(user=request.user, **filters.filters())
            .order_by('-created_at', '-id')
        )
        paginator = OperationPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        assert page is not None
        return paginator.get_paginated_response(OperationSerializer(page, many=True).data)

    def post(self, request: Request) -> Response:
        serializer = OperationCreateSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        operation = serializer.save()
        return Response(
            {'operation': OperationSerializer(operation).data}, status=status.HTTP_201_CREATED
        )


class OperationDetailView(APIView):
    """Soft-delete one of the current user's operations.

    Another user's operation, an already deleted one and an unknown id all get the
    same 404, so nothing leaks.
    """

    http_method_names = ['delete']

    def delete(self, request: Request, pk: int) -> Response:
        # One conditional UPDATE (no read-then-write), so two concurrent DELETEs of the
        # same id cannot both succeed: the loser matches no alive row and gets 404.
        if not Operation.objects.alive().filter(user=request.user, pk=pk).soft_delete():
            raise Http404
        return Response(status=status.HTTP_204_NO_CONTENT)
