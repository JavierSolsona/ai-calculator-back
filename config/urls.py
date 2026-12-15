"""Root URL configuration."""

from django.urls import include, path

urlpatterns = [
    path('api/', include('core.urls')),
    path('api/auth/', include('accounts.urls')),
    path('api/operations/', include('operations.urls')),
]
