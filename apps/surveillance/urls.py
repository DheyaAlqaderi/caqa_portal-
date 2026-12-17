from django.urls import path
from . import views, cycle_views

app_name = 'surveillance'

urlpatterns = [
    path('', views.surveillance_dashboard, name='dashboard'),
    path('manage/<int:decision_pk>/', views.manage_decision_surveillance, name='manage'),

    # Phase 10: Unified 6-Stage Continuous Improvement & Surveillance Cycle
    path('cycle/<int:decision_pk>/', cycle_views.cycle_detail, name='cycle_detail'),
    path('cycle/<int:cycle_pk>/stage1/add-gap/', cycle_views.cycle_add_gap, name='cycle_add_gap'),
    path('cycle/<int:cycle_pk>/stage2/submit-plan/', cycle_views.cycle_submit_action_plan, name='cycle_submit_action_plan'),
    path('cycle/<int:cycle_pk>/stage2/approve-plan/', cycle_views.cycle_approve_action_plan, name='cycle_approve_action_plan'),
    path('cycle/<int:cycle_pk>/stage2/submit-progress/', cycle_views.cycle_submit_progress_report, name='cycle_submit_progress_report'),
    path('cycle/<int:cycle_pk>/stage3/desk-review/', cycle_views.cycle_desk_review, name='cycle_desk_review'),
    path('cycle/<int:cycle_pk>/stage4/assign-visit/', cycle_views.cycle_assign_site_visit, name='cycle_assign_site_visit'),
    path('cycle/<int:cycle_pk>/stage4/submit-visit-report/', cycle_views.cycle_submit_site_visit_report, name='cycle_submit_site_visit_report'),
    path('cycle/<int:cycle_pk>/stage5/closure-report/', cycle_views.cycle_submit_closure_report, name='cycle_submit_closure_report'),
    path('cycle/<int:cycle_pk>/stage6/docket-board/', cycle_views.cycle_docket_in_board_meeting, name='cycle_docket_board'),
    path('cycle/<int:cycle_pk>/stage6/final-decision/', cycle_views.cycle_issue_final_board_decision, name='cycle_final_decision'),
    
    # Continuous Improvement Plan Workflow
    path('plan/<int:plan_pk>/submit/', views.plan_submit, name='plan_submit'),
    path('plan/<int:plan_pk>/secretariat-review/', views.plan_secretariat_review, name='plan_secretariat_review'),
    path('plan/<int:plan_pk>/council-decision/', views.plan_council_decision, name='plan_council_decision'),
    
    # Corrective Action Items & Evidence
    path('plan/<int:plan_pk>/action-item/create/', views.action_item_create, name='action_item_create'),
    path('action-item/<int:item_pk>/edit/', views.action_item_edit, name='action_item_edit'),
    path('action-item/<int:item_pk>/delete/', views.action_item_delete, name='action_item_delete'),
    path('plan/<int:plan_pk>/evidence/upload/', views.evidence_upload, name='evidence_upload'),
    
    # Annual Reports Workflow
    path('report/<int:report_pk>/secretariat-review/', views.report_secretariat_review, name='report_secretariat_review'),
    path('report/<int:report_pk>/council-decision/', views.report_council_decision, name='report_council_decision'),
    
    # External Follow-up & Visits
    path('decision/<int:decision_pk>/visit/assign/', views.surveillance_visit_assign, name='visit_assign'),
    path('reviewer/assignments/', views.reviewer_assignments_dashboard, name='reviewer_assignments'),
    path('reviewer/visit/<int:visit_pk>/', views.reviewer_visit_detail, name='reviewer_visit_detail'),
    path('reviewer/visit/<int:visit_pk>/coi/', views.reviewer_visit_coi, name='reviewer_visit_coi'),
    path('visit/<int:visit_pk>/conclude/', views.visit_conclude, name='visit_conclude'),
    
    # Secure Document Access
    path('download/evidence/<int:evidence_pk>/', views.download_plan_evidence, name='download_evidence'),
    path('download/report/<int:report_pk>/', views.download_annual_report_file, name='download_report_file'),
]
