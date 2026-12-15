from django.urls import path

from . import views

app_name = 'operations'

urlpatterns = [
    path('', views.OperationListCreateView.as_view(), name='list'),
    path('<int:pk>/', views.OperationDetailView.as_view(), name='detail'),
]
