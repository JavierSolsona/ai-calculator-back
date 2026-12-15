from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class OperationPagination(PageNumberPagination):
    """Page-number pagination in the project's wrapped-key style.

    ``page_size`` above 100 is clamped to 100; 0, negative or non-integer values fall
    back to the default (DRF behaviour). A page past the end or a non-integer ``page``
    gets DRF's 404 ``{"detail": "Invalid page."}``.
    """

    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data) -> Response:
        assert self.page is not None and self.request is not None
        paginator = self.page.paginator
        return Response(
            {
                'operations': data,
                'count': paginator.count,
                'page': self.page.number,
                'page_size': self.get_page_size(self.request),
                # Django's Paginator reports 1 page for an empty list; the API says 0.
                'total_pages': paginator.num_pages if paginator.count else 0,
            }
        )
