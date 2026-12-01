from django.urls import path
from . import portal_views

app_name = 'portal'

urlpatterns = [
    # 1. الأمانة العامة وإدارات الاعتماد والتقييم (الفئة المستهدفة الأولى بالتنفيذ)
    path('secretariat/', portal_views.secretariat_dashboard, name='secretariat_dashboard'),

    # 2. بقية المستهدفين واللوحات المخصصة
    path('institution/', portal_views.institution_dashboard, name='institution_dashboard'),
    path('president/', portal_views.president_dashboard, name='president_dashboard'),
    path('college/', portal_views.college_dashboard, name='college_dashboard'),
    path('reviewer/', portal_views.reviewer_dashboard, name='reviewer_dashboard'),
    path('council/', portal_views.council_dashboard, name='council_dashboard'),
    path('finance/', portal_views.finance_dashboard, name='finance_dashboard'),
    path('legal/', portal_views.legal_dashboard, name='legal_dashboard'),
    path('surveillance/', portal_views.surveillance_dashboard, name='surveillance_dashboard'),
]
