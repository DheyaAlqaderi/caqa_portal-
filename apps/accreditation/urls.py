from django.urls import path
from . import views, reviewer_views, final_report_views, phase1_views, phase2_views

app_name = 'accreditation'

urlpatterns = [
    # Applications List by Track
    path('institutional/', views.institutional_list, name='institutional_list'),
    path('programmatic/', views.programmatic_list, name='programmatic_list'),
    
    # Central Board Applications Review
    path('board-management/', views.board_applications_list, name='board_applications_list'),
    path('board-review/<int:pk>/', views.board_application_review, name='board_application_review'),
    
    # Application Intake & Phase 1 Strict Workflow Endpoints
    path('create/', views.application_create, name='application_create'),
    path('<int:pk>/', views.application_detail, name='application_detail'),
    path('applications/<int:pk>/', views.application_detail, name='application_detail_alias'),
    path('<int:pk>/report/', views.application_report, name='application_report'),
    path('<int:pk>/submit-draft/', views.application_submit_draft, name='application_submit_draft'),
    path('<int:pk>/resubmit/', views.application_resubmit, name='application_resubmit'),
    path('<int:pk>/dean-endorse/', phase1_views.college_dean_endorse, name='college_dean_endorse'),
    path('<int:pk>/president-endorse/', phase1_views.university_president_endorse_phase1, name='president_endorse'),
    path('<int:pk>/endorse/', phase1_views.university_president_endorse_phase1, name='university_president_endorse'),
    path('<int:pk>/refer-to-finance/', phase1_views.dg_accreditation_refer_to_finance, name='dg_refer_to_finance'),
    path('<int:pk>/finance-determine-cost/', phase1_views.dg_finance_determine_cost, name='dg_finance_determine_cost'),
    path('<int:pk>/dg-initial-decision/', phase1_views.dg_accreditation_initial_decision, name='dg_initial_decision'),

    # Phase 2 Strict Evaluation Cycle Endpoints
    path('<int:pk>/refer-to-evaluation/', phase2_views.dg_accreditation_refer_to_evaluation, name='dg_refer_to_evaluation'),
    path('<int:pk>/dispatch-visit-plan/', phase2_views.dg_evaluation_dispatch_visit_plan, name='dg_dispatch_visit_plan'),
    path('<int:pk>/preliminary-comparison/', phase2_views.chairperson_preliminary_comparison_report, name='preliminary_comparison_report'),
    path('<int:pk>/team-tasks/', phase2_views.team_tasks_manage, name='team_tasks_manage'),
    path('team-tasks/<int:task_pk>/submit/', phase2_views.team_task_submit, name='team_task_submit'),

    # Self-Study (SSR) & Indicators Evaluation
    path('<int:pk>/self-study/', views.self_study_edit, name='self_study_edit'),
    path('<int:pk>/self-study/alias/', views.self_study_edit, name='self_study'),
    path('<int:pk>/self-study/indicators/', views.self_study_indicators_edit, name='self_study_indicators_edit'),
    path('<int:pk>/self-study/report/', views.self_study_report_view, name='self_study_report_view'),

    # Evidence, Desk Review & External Review
    path('<int:pk>/evidences/', views.evidence_manage, name='evidence_manage'),
    path('<int:pk>/desk-review/', views.desk_review_process, name='desk_review_process'),
    path('<int:pk>/review-team/', views.assign_review_team, name='assign_review_team'),
    path('<int:pk>/assign-team/', views.assign_review_team, name='assign_review_team_alias'),
    path('<int:pk>/evaluation-rubrics/', views.external_rubrics_evaluation, name='external_rubrics_evaluation'),
    path('<int:pk>/coi/', views.coi_declare, name='coi_declare'),
    path('<int:pk>/coi-declare/', views.coi_declare, name='coi_declare_alias'),
    path('<int:pk>/external-report/', views.external_report_manage, name='external_report_manage'),
    
    # مخرجات وتقارير التقييم الخارجي السبعة وسجل الوثائق
    path('<int:pk>/desk-report/', reviewer_views.reviewer_desk_report_manage, name='reviewer_desk_report_manage'),
    path('<int:pk>/desk-report/view/', reviewer_views.reviewer_desk_report_manage, name='reviewer_desk_report'),
    path('<int:pk>/clarifications/', reviewer_views.reviewer_clarifications_manage, name='reviewer_clarifications_manage'),
    path('<int:pk>/clarifications/view/', reviewer_views.reviewer_clarifications_manage, name='reviewer_clarifications'),
    path('<int:pk>/clarifications/create/', reviewer_views.reviewer_clarification_create, name='reviewer_clarification_create'),
    path('clarifications/<int:pk>/respond/', reviewer_views.reviewer_clarification_respond, name='reviewer_clarification_respond'),
    path('<int:pk>/visit-minutes/', reviewer_views.reviewer_visit_minutes_manage, name='reviewer_visit_minutes_manage'),
    path('<int:pk>/visit-minutes/view/', reviewer_views.reviewer_visit_minutes_manage, name='reviewer_visit_minutes'),
    path('<int:pk>/preliminary-findings/', reviewer_views.reviewer_preliminary_findings_manage, name='reviewer_preliminary_findings_manage'),
    path('<int:pk>/preliminary-findings/view/', reviewer_views.reviewer_preliminary_findings_manage, name='reviewer_preliminary_findings'),
    path('<int:pk>/dossier-registry/', reviewer_views.reviewer_dossier_registry_view, name='reviewer_dossier_registry'),
    
    # المخرج رقم 7: التقرير النهائي للتقييم الخارجي والمسار التنظيمي الخماسي
    path('<int:pk>/final-report/', final_report_views.final_external_report_detail, name='final_external_report_detail'),
    path('<int:pk>/final-report/edit/', final_report_views.final_external_report_edit, name='final_external_report_edit'),
    path('<int:pk>/final-report/dg-register/', final_report_views.final_report_dg_register, name='final_report_dg_register'),
    path('<int:pk>/final-report/docket-for-council/', final_report_views.final_report_docket_for_council, name='final_report_docket_for_council'),
    path('<int:pk>/final-report/discuss-council/', final_report_views.final_report_record_council_discussion, name='final_report_record_council_discussion'),
    
    path('<int:pk>/comparison-dashboard/', views.secretariat_comparison_dashboard, name='secretariat_comparison_dashboard'),
    path('<int:pk>/comparison-export/', views.secretariat_comparison_export, name='secretariat_comparison_export'),
    path('<int:pk>/dossier-17/', views.application_dossier_17_view, name='application_dossier_17_view'),
    path('<int:pk>/ai-analyzer/', views.ai_quality_analyzer_view, name='ai_quality_analyzer'),
    path('<int:pk>/grievance/create/', views.grievance_create, name='grievance_create'),
    path('grievances/', views.grievances_list, name='grievances_list'),
    path('grievances/<int:pk>/review/', views.grievance_review, name='grievance_review'),
    path('<int:pk>/timeline/', views.application_timeline, name='application_timeline'),
    path('evidence/download/<int:pk>/', views.evidence_download, name='evidence_download'),
    path('evidence/<int:pk>/delete/', views.evidence_delete, name='evidence_delete'),
]
