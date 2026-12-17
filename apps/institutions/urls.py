from django.urls import path
from . import views, opening_views, license_vault_views, university_mgmt_views

app_name = 'institutions'

urlpatterns = [
    path('', views.institutions_list_view, name='list'),
    path('create/', views.institution_create, name='create'),
    path('<int:pk>/', views.institution_detail_view, name='detail'),
    path('<int:inst_pk>/colleges/create/', views.college_create, name='college_create'),
    path('colleges/<int:college_pk>/assign-leaders/', views.college_assign_leaders, name='college_assign_leaders'),
    path('colleges/<int:college_pk>/update/', university_mgmt_views.college_update, name='college_update'),
    path('colleges/<int:college_pk>/assign-quality-officer/', university_mgmt_views.college_dean_assign_quality_officer, name='college_dean_assign_qo'),
    path('<int:pk>/structure-toggle/', views.institution_structure_toggle, name='institution_structure_toggle'),
    path('colleges/<int:college_pk>/departments/create/', views.department_create, name='department_create'),
    path('departments/<int:dept_pk>/update/', university_mgmt_views.department_update, name='department_update'),
    path('colleges/<int:college_pk>/programs/create/', views.program_create, name='program_create'),
    path('programs/<int:prog_pk>/update/', university_mgmt_views.program_update, name='program_update'),

    # Dedicated Independent University & Staff Management Hub (University President)
    path('university-management/', university_mgmt_views.university_management_hub, name='university_management'),
    path('university-management/<int:inst_pk>/update-info/', university_mgmt_views.university_update_info, name='university_update_info'),
    path('university-management/<int:inst_pk>/staff/assign/', university_mgmt_views.university_staff_assign, name='university_staff_assign'),
    path('university-management/<int:inst_pk>/staff/create/', university_mgmt_views.university_staff_create, name='university_staff_create'),
    path('license/<str:entity_type>/<int:pk>/', views.license_document_view, name='license_document'),
    path('api/structure/', views.api_dependent_structure, name='api_dependent_structure'),

    # Phase 2: Independent 6-Stage Opening & Licensing Readiness Cycle
    path('opening/', opening_views.opening_requests_dashboard, name='opening_dashboard'),
    path('opening/create/', opening_views.opening_request_create, name='opening_create'),
    path('opening/<int:pk>/', opening_views.opening_request_detail, name='opening_detail'),
    path('opening/<int:pk>/stage1/save-submit/', opening_views.opening_save_indicators_and_submit, name='opening_save_submit'),
    path('opening/<int:pk>/stage1/dean-endorse/', opening_views.opening_dean_endorse, name='opening_dean_endorse'),
    path('opening/<int:pk>/stage1/president-endorse/', opening_views.opening_president_endorse, name='opening_president_endorse'),
    path('opening/<int:pk>/stage2/ministry-screen/', opening_views.opening_ministry_screen, name='opening_ministry_screen'),
    path('opening/<int:pk>/stage2/issue-initial-license/', opening_views.opening_issue_initial_license, name='opening_issue_initial_license'),
    path('opening/<int:pk>/stage2/submit-preparation/', opening_views.opening_submit_preparation, name='opening_submit_preparation'),
    path('opening/<int:pk>/stage3/issue-fee/', opening_views.opening_issue_fee_notice, name='opening_issue_fee'),
    path('opening/<int:pk>/stage3/pay-fee/', opening_views.opening_upload_fee_receipt, name='opening_pay_fee'),
    path('opening/<int:pk>/stage3/verify-fee/', opening_views.opening_verify_fee_payment, name='opening_verify_fee'),
    path('opening/<int:pk>/stage3/desk-review/', opening_views.opening_desk_review, name='opening_desk_review'),
    path('opening/<int:pk>/stage4/assign-committee/', opening_views.opening_assign_committee, name='opening_assign_committee'),
    path('opening/<int:pk>/stage4/field-report/', opening_views.opening_submit_field_report, name='opening_field_report'),
    path('opening/<int:pk>/stage5/secretariat-memo/', opening_views.opening_secretariat_memo, name='opening_secretariat_memo'),
    path('opening/<int:pk>/stage5/secgen-elevate/', opening_views.opening_secgen_elevate, name='opening_secgen_elevate'),
    path('opening/<int:pk>/stage5/docket-board/', opening_views.opening_docket_board_meeting, name='opening_docket_board'),
    path('opening/<int:pk>/stage5/board-decision/', opening_views.opening_board_recommendation, name='opening_board_decision'),
    path('opening/<int:pk>/stage5/submit-conditions/', opening_views.opening_submit_condition_fulfillment, name='opening_submit_conditions'),
    path('opening/<int:pk>/stage5/verify-conditions/', opening_views.opening_verify_condition_fulfillment, name='opening_verify_conditions'),
    path('opening/<int:pk>/stage6/supreme-council-ratify/', opening_views.opening_supreme_council_ratify, name='opening_supreme_council_ratify'),
    path('opening/<int:pk>/stage6/issue-license/', opening_views.opening_ministry_issue_license, name='opening_issue_license'),
    path('opening/<int:pk>/stage6/admissions-activate/', opening_views.opening_admissions_activate, name='opening_admissions_activate'),
    path('opening/<int:pk>/stage6/manage-license/', opening_views.opening_manage_license_status, name='opening_manage_license'),
    path('opening/evidence/<int:response_pk>/', opening_views.opening_evidence_view, name='opening_evidence_view'),
    path('opening/<int:pk>/doc/<str:doc_field>/', opening_views.opening_core_doc_view, name='opening_core_doc'),

    # Stage 5: Higher Education Licenses Vault (شهادات تراخيص التعليم العالي الأولية والنهائية)
    path('licenses-vault/', license_vault_views.licenses_vault_dashboard, name='licenses_vault'),
    path('licenses-vault/archive/', license_vault_views.license_archive_create, name='license_archive_create'),
    path('licenses-vault/<int:pk>/verify/', license_vault_views.license_verify_electronic, name='license_verify_electronic'),
    path('licenses-vault/<int:pk>/print/', license_vault_views.license_certificate_print, name='license_certificate_print'),
    path('licenses-vault/<int:pk>/document/', license_vault_views.license_document_download, name='license_document_download'),
    path('licenses-vault/api/usable/', license_vault_views.api_usable_licenses, name='api_usable_licenses'),
    path('verify-license/<uuid:verification_uuid>/', license_vault_views.license_public_verify, name='license_public_verify'),
]
