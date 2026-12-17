from django.urls import path
from . import views

app_name = 'standards'

urlpatterns = [
    path('', views.standards_guide_view, name='guide'),
    path('manage/', views.standards_manage_dashboard, name='manage_dashboard'),

    # Standard Versions CRUD, Cloning & Governance Lifecycle
    path('versions/create/', views.version_create, name='version_create'),
    path('versions/<int:pk>/edit/', views.version_edit, name='version_edit'),
    path('versions/<int:pk>/clone/', views.version_clone, name='version_clone'),
    path('versions/<int:pk>/transition/', views.version_transition, name='version_transition'),

    # Standard Categories & Indicators CRUD
    path('categories/create/', views.category_create, name='category_create'),
    path('categories/<int:pk>/edit/', views.category_edit, name='category_edit'),
    path('categories/<int:pk>/delete/', views.category_delete, name='category_delete'),
    path('categories/<int:category_pk>/indicators/create/', views.indicator_create, name='indicator_create'),
    path('indicators/<int:pk>/edit/', views.indicator_edit, name='indicator_edit'),
    path('indicators/<int:pk>/delete/', views.indicator_delete, name='indicator_delete'),

    # Unified Opening Readiness Standards & Indicators Management
    path('opening/standards/<int:pk>/edit/', views.opening_standard_edit, name='opening_standard_edit'),
    path('opening/indicators/create/', views.opening_indicator_create, name='opening_indicator_create'),
    path('opening/indicators/<int:pk>/edit/', views.opening_indicator_edit, name='opening_indicator_edit'),
]
