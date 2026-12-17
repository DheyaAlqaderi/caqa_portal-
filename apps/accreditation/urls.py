from django.urls import path
from . import views, reviewer_views, final_report_views, phase1_views, phase2_views, secretariat_hub_views, dg_accreditation_hub_views, dg_evaluation_hub_views, dg_finance_hub_views, legal_director_hub_views, secgen_hub_views, reviewer_hub_views, dg_quality_hub_views

app_name = 'accreditation'

urlpatterns = [
    # DG Quality & Qualification Dedicated 5-Section Hub (مدير عام ضمان الجودة والتأهيل)
    path('dg-quality-hub/', dg_quality_hub_views.dg_quality_hub_dashboard, name='dg_quality_hub'),
    path('dg-quality-hub/cip/<int:plan_pk>/review/', dg_quality_hub_views.dg_quality_review_cip, name='dg_quality_review_cip'),
    path('dg-quality-hub/amr/<int:report_pk>/review/', dg_quality_hub_views.dg_quality_review_amr, name='dg_quality_review_amr'),
    path('dg-quality-hub/training/create/', dg_quality_hub_views.dg_quality_create_training, name='dg_quality_create_training'),
    path('dg-quality-hub/training/cert/<int:participant_pk>/', dg_quality_hub_views.dg_quality_issue_training_cert, name='dg_quality_issue_training_cert'),
    path('dg-quality-hub/ticket/<int:ticket_pk>/reply/', dg_quality_hub_views.dg_quality_reply_ticket, name='dg_quality_reply_ticket'),

    # External Reviewer Dual-Role Hub (رئيس الفريق 4 أقسام | عضو الفريق 3 أقسام)
    path('reviewer-hub/', reviewer_hub_views.reviewer_hub_dashboard, name='reviewer_hub'),

    # Secretary General Dedicated 4-Section Executive Hub (أمين عام الأمانة العامة)
    path('secgen-hub/', secgen_hub_views.secgen_hub_dashboard, name='secgen_hub'),
    path('secgen-hub/policy/<int:policy_pk>/elevate/', secgen_hub_views.secgen_elevate_policy_to_chairman, name='secgen_elevate_policy'),
    path('secgen-hub/nomination/<int:nomination_pk>/elevate/', secgen_hub_views.secgen_elevate_nomination_to_chairman, name='secgen_elevate_nomination'),
    path('secgen-hub/grievance/<int:grievance_pk>/elevate/', secgen_hub_views.secgen_elevate_grievance_to_chairman, name='secgen_elevate_grievance'),

    # Legal Director & Appeals Dedicated 3-Section Hub (مدير الشؤون القانونية والطعون)
    path('legal-hub/', legal_director_hub_views.legal_director_hub_dashboard, name='legal_director_hub'),
    path('legal-hub/grievance/<int:grievance_pk>/review/', legal_director_hub_views.legal_hub_review_grievance, name='legal_hub_review_grievance'),
    path('legal-hub/policy/<int:policy_pk>/opinion/', legal_director_hub_views.legal_hub_policy_opinion, name='legal_hub_policy_opinion'),
    path('legal-hub/nomination/<int:nomination_pk>/opinion/', legal_director_hub_views.legal_hub_nomination_opinion, name='legal_hub_nomination_opinion'),

    # DG Finance & Administration Dedicated 4-Section Hub (مدير عام الشؤون المالية والإدارية)
    path('dg-finance-hub/', dg_finance_hub_views.dg_finance_hub_dashboard, name='dg_finance_hub'),
    path('dg-finance-hub/fee-schedule/create/', dg_finance_hub_views.dg_finance_create_fee_schedule, name='dg_finance_create_fee_schedule'),
    path('dg-finance-hub/grievance/<int:grievance_pk>/clear-fee/', dg_finance_hub_views.dg_finance_clear_grievance_fee, name='dg_finance_clear_grievance_fee'),

    # DG Evaluation & External Review Dedicated 5-Section Hub (مدير عام التقييم والمراجعة الخارجية)
    path('dg-evaluation-hub/', dg_evaluation_hub_views.dg_evaluation_hub_dashboard, name='dg_evaluation_hub'),
    path('dg-evaluation-hub/<int:pk>/endorse-final/', dg_evaluation_hub_views.dg_eval_endorse_final_report, name='dg_eval_endorse_final'),

    # DG Accreditation & Licensing Dedicated 4-Section Hub (مدير عام الاعتماد والتراخيص)
    path('dg-accreditation-hub/', dg_accreditation_hub_views.dg_accreditation_hub_dashboard, name='dg_accreditation_hub'),

    # Unified Secretariat Central Hub (سكرتارية الأمانة العامة الموحدة — 9 أقسام)
    path('secretariat-hub/', secretariat_hub_views.secretariat_hub_dashboard, name='secretariat_hub'),
    path('secretariat-hub/<int:pk>/sec1-reject/', secretariat_hub_views.sec1_reject_application, name='sec1_reject_app'),
    path('secretariat-hub/<int:pk>/sec1-send-dg-acc/', secretariat_hub_views.sec1_send_app_to_dg_accreditation, name='sec1_send_dg_acc'),
    path('secretariat-hub/<int:pk>/dg-acc-sign-app/', secretariat_hub_views.dg_acc_sign_application_return_to_sec, name='dg_acc_sign_app'),
    path('secretariat-hub/<int:pk>/sec1-send-rejection-uni/', secretariat_hub_views.sec1_forward_dg_rejection_to_uni, name='sec1_send_rejection_uni'),
    path('secretariat-hub/<int:pk>/sec2-refer-desk/', secretariat_hub_views.sec2_refer_ssr_to_desk_review, name='sec2_refer_desk'),
    path('secretariat-hub/<int:pk>/sec3-external-action/', secretariat_hub_views.sec3_handle_external_report, name='sec3_external_action'),
    path('secretariat-hub/<int:pk>/sec4-send-ssr-dg-acc/', secretariat_hub_views.sec4_send_ssr_to_dg_accreditation, name='sec4_send_ssr_dg_acc'),
    path('secretariat-hub/<int:pk>/dg-acc-sign-ssr/', secretariat_hub_views.dg_acc_sign_ssr_return_to_sec, name='dg_acc_sign_ssr'),
    path('secretariat-hub/<int:pk>/sec4-send-dg-eval/', secretariat_hub_views.sec4_send_signed_ssr_to_dg_eval, name='sec4_send_dg_eval'),
    path('secretariat-hub/<int:pk>/sec4-dispatch-team/', secretariat_hub_views.sec4_dispatch_team_assignment, name='sec4_dispatch_team'),
    path('secretariat-hub/<int:pk>/sec4-dispatch-ssr-team/', secretariat_hub_views.sec4_dispatch_ssr_to_team, name='sec4_dispatch_ssr_team'),
    path('secretariat-hub/<int:pk>/send-visit-plan-chair/', secretariat_hub_views.sec_send_visit_plan_to_chair, name='sec_send_visit_plan_chair'),
    path('secretariat-hub/<int:pk>/sec5-promote-secgen/', secretariat_hub_views.sec5_promote_to_secgen_queue, name='sec5_promote_secgen'),
    path('secretariat-hub/sec6-grievance/<int:grievance_pk>/forward-chair/', secretariat_hub_views.sec6_forward_grievance_to_chair, name='sec6_forward_grievance_chair'),
    path('secretariat-hub/sec6-grievance/<int:grievance_pk>/forward-secgen/', secretariat_hub_views.sec6_forward_grievance_to_secgen, name='sec6_forward_grievance_secgen'),
    path('secretariat-hub/sec6-grievance/<int:grievance_pk>/send-ruling-uni/', secretariat_hub_views.sec6_send_grievance_ruling_to_institution, name='sec6_send_grievance_ruling_uni'),
    path('secretariat-hub/sec7-policy/<int:policy_pk>/dispatch/', secretariat_hub_views.sec7_dispatch_policy, name='sec7_dispatch_policy'),
    path('secretariat-hub/sec7-nomination/<int:nomination_pk>/dispatch/', secretariat_hub_views.sec7_dispatch_nomination, name='sec7_dispatch_nomination'),
    path('secretariat-hub/<int:pk>/sec8-send-dg-finance/', secretariat_hub_views.sec8_send_to_dg_finance, name='sec8_send_dg_finance'),
    path('secretariat-hub/<int:pk>/sec8-send-cost-uni/', secretariat_hub_views.sec8_send_cost_to_institution, name='sec8_send_cost_uni'),
    path('secretariat-hub/<int:pk>/dg-finance-clearance/', secretariat_hub_views.dg_finance_confirm_clearance, name='dg_finance_clearance'),
    path('secretariat-hub/<int:pk>/sec9-dispatch-secgen/', secretariat_hub_views.sec9_dispatch_to_secgen, name='sec9_dispatch_secgen'),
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
    path('clarifications/<int:pk>/forward/', reviewer_views.reviewer_clarification_forward_to_uni, name='reviewer_clarification_forward'),
    path('clarifications/<int:pk>/respond/', reviewer_views.reviewer_clarification_respond, name='reviewer_clarification_respond'),
    path('clarifications/<int:pk>/close/', reviewer_views.reviewer_clarification_close, name='reviewer_clarification_close'),
    path('<int:pk>/visit-minutes/', reviewer_views.reviewer_visit_minutes_manage, name='reviewer_visit_minutes_manage'),
    path('<int:pk>/visit-minutes/view/', reviewer_views.reviewer_visit_minutes_manage, name='reviewer_visit_minutes'),
    path('<int:pk>/preliminary-findings/', reviewer_views.reviewer_preliminary_findings_manage, name='reviewer_preliminary_findings_manage'),
    path('<int:pk>/preliminary-findings/view/', reviewer_views.reviewer_preliminary_findings_manage, name='reviewer_preliminary_findings'),
    path('<int:pk>/dossier-registry/', reviewer_views.reviewer_dossier_registry_view, name='reviewer_dossier_registry'),
    path('deliverable/<str:doc_kind>/<int:pk>/download/', reviewer_views.reviewer_deliverable_download, name='reviewer_deliverable_download'),
    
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
    path('evidence/<int:pk>/edit/', views.evidence_edit, name='evidence_edit'),
    path('evidence/<int:pk>/delete/', views.evidence_delete, name='evidence_delete'),
]
