from django.urls import path
from . import views, pdf_services, minister_views, phase3_views, council_hubs_views, policy_lifecycle_views, sovereign_hubs_views, promulgation_views, admin_cleanup_views, media_center_views, session_comparison_views, mohe_joint_views

app_name = 'decisions'

urlpatterns = [
    # System Administrator Exclusive Global Deletion Hub (Drafts & Board Nominations)
    path('admin/drafts-nominations/', admin_cleanup_views.admin_drafts_nominations_hub, name='admin_drafts_nominations_hub'),
    path('admin/nominations/<int:pk>/delete/', admin_cleanup_views.admin_delete_nomination, name='admin_delete_nomination'),
    path('admin/policies/<int:pk>/delete/', admin_cleanup_views.admin_delete_policy, name='admin_delete_policy'),
    path('admin/drafts/<str:record_type>/<int:pk>/delete/', admin_cleanup_views.admin_delete_draft_record, name='admin_delete_draft_record'),

    # Sovereign Executive Hubs: Minister (5 Sections), Prime Minister (4 Sections) & MOHE Stakeholders Hub
    path('minister-hub/', sovereign_hubs_views.minister_hub_dashboard, name='minister_hub'),
    path('pm-hub/', sovereign_hubs_views.pm_hub_dashboard, name='pm_hub'),
    path('mohe-hub/', sovereign_hubs_views.mohe_stakeholder_hub_dashboard, name='mohe_stakeholder_hub'),

    # Phase 9: Execution & Public Promulgation (Internal Registry + External Notices + Media Director Hub)
    path('certificate/<int:cert_pk>/publish-registry/', promulgation_views.publish_certificate_to_registry, name='publish_certificate_to_registry'),
    path('decisions/<int:decision_pk>/notices/create/', promulgation_views.secgen_create_external_notice, name='secgen_create_external_notice'),
    path('notices/<int:notice_pk>/submit-chairman/', promulgation_views.secgen_submit_notice_to_chairman, name='secgen_submit_notice_to_chairman'),
    path('notices/<int:notice_pk>/sign-dispatch/', promulgation_views.chairman_sign_dispatch_notice, name='chairman_sign_dispatch_notice'),
    path('notices/<int:notice_pk>/minister-ack/', promulgation_views.minister_acknowledge_notice, name='minister_acknowledge_notice'),
    path('notices/<int:notice_pk>/print/', promulgation_views.notice_print_view, name='notice_print'),
    path('media-hub/', promulgation_views.media_hub_dashboard, name='media_hub'),
    path('media-hub/certificate/<int:cert_pk>/publish/', promulgation_views.media_publish_press_release, name='media_publish_press_release'),
    # Interactive Media Center Management (Section 5: Posts & Comments, Section 6: Bottom News Ticker)
    path('media-hub/posts/create/', media_center_views.media_post_create, name='media_post_create'),
    path('media-hub/posts/<int:pk>/edit/', media_center_views.media_post_edit, name='media_post_edit'),
    path('media-hub/posts/<int:pk>/toggle-pin/', media_center_views.media_post_toggle_pin, name='media_post_toggle_pin'),
    path('media-hub/posts/<int:pk>/toggle-publish/', media_center_views.media_post_toggle_publish, name='media_post_toggle_publish'),
    path('media-hub/posts/<int:pk>/delete/', media_center_views.media_post_delete, name='media_post_delete'),
    path('media-hub/comments/<int:pk>/toggle-hide/', media_center_views.media_comment_toggle_hide, name='media_comment_toggle_hide'),
    path('media-hub/ticker/create/', media_center_views.media_ticker_item_create, name='media_ticker_create'),
    path('media-hub/ticker/<int:pk>/update/', media_center_views.media_ticker_item_update, name='media_ticker_update'),
    path('media-hub/ticker/<int:pk>/toggle/', media_center_views.media_ticker_item_toggle, name='media_ticker_toggle'),
    path('media-hub/ticker/<int:pk>/delete/', media_center_views.media_ticker_item_delete, name='media_ticker_delete'),
    path('media-hub/ticker/settings/', media_center_views.media_ticker_settings_save, name='media_ticker_settings'),
    path('news/', promulgation_views.public_press_releases_view, name='public_press_releases'),
    path('news/posts/', promulgation_views.public_news_posts_feed_view, name='public_news_posts'),
    path('news/posts/<int:pk>/react/', media_center_views.media_post_react_api, name='media_post_react_api'),
    path('news/posts/<int:pk>/comment/', media_center_views.media_post_comment_create_api, name='media_post_comment_create_api'),
    path('news/comments/<int:pk>/delete/', media_center_views.media_post_comment_delete_api, name='media_post_comment_delete_api'),
    path('news/<int:pk>/print/', promulgation_views.public_press_release_print_view, name='public_press_release_print'),

    # Unified Policies, Regulations, Official Circulars & Compliance Lifecycle
    path('policies/registry/', policy_lifecycle_views.published_policies_registry, name='policies_registry'),
    path('policies/draft/create/', policy_lifecycle_views.policy_create_draft, name='policy_create_draft'),
    path('policies/<int:policy_pk>/revise/', policy_lifecycle_views.policy_revise_draft, name='policy_revise_draft'),
    path('policies/<int:policy_pk>/docket/', policy_lifecycle_views.chairman_docket_policy_in_meeting, name='chairman_docket_policy'),
    path('policies/<int:policy_pk>/publish/', policy_lifecycle_views.publish_and_enforce_policy, name='policy_publish_enforce'),
    path('policies/<int:policy_pk>/acknowledge/', policy_lifecycle_views.policy_acknowledge, name='policy_acknowledge'),
    path('circulars/create/', policy_lifecycle_views.circular_create, name='circular_create'),
    path('circulars/<int:circular_pk>/publish/', policy_lifecycle_views.circular_publish, name='circular_publish'),
    path('circulars/<int:circular_pk>/acknowledge/', policy_lifecycle_views.circular_acknowledge, name='circular_acknowledge'),

    # Phase 8 Dedicated Council Chairman (6 Sections) & Board Member (4 Sections) Hubs
    path('chairman-hub/', council_hubs_views.chairman_hub_dashboard, name='chairman_hub'),
    path('chairman-hub/improvement-plan/<int:plan_pk>/decide/', council_hubs_views.chairman_decide_improvement_plan, name='chairman_decide_improvement_plan'),
    path('chairman-hub/annual-report/<int:report_pk>/decide/', council_hubs_views.chairman_decide_annual_report, name='chairman_decide_annual_report'),
    path('chairman-hub/policy/<int:policy_pk>/approve/', council_hubs_views.chairman_approve_policy, name='chairman_approve_policy'),
    path('board-member-hub/', council_hubs_views.board_member_hub_dashboard, name='board_member_hub'),

    # Phase 3 Strict Council Governance & Decision Cycle Endpoints
    path('phase3/send-final-to-secgen/<int:app_pk>/', phase3_views.dg_eval_send_final_to_secgen, name='phase3_dg_eval_send_secgen'),
    path('phase3/send-acc-to-secgen/<int:app_pk>/', phase3_views.dg_acc_send_reports_to_secgen, name='phase3_dg_acc_send_secgen'),
    path('phase3/dossier/<int:app_pk>/', phase3_views.phase3_dossier_detail, name='phase3_dossier_detail'),
    path('phase3/compile-dossier/<int:app_pk>/', phase3_views.secgen_compile_and_send_dossier, name='phase3_secgen_compile_dossier'),
    path('phase3/meetings/create/', phase3_views.chairman_create_meeting_with_dossier, name='phase3_meeting_create'),
    path('phase3/meetings/<int:meeting_pk>/', phase3_views.phase3_meeting_room, name='phase3_meeting_room'),
    path('phase3/meetings/<int:meeting_pk>/invite/', phase3_views.chairman_invite_board_members, name='phase3_invite_members'),
    path('phase3/meetings/<int:meeting_pk>/accept/', phase3_views.board_member_accept_invitation, name='phase3_accept_invite'),
    path('phase3/meetings/<int:meeting_pk>/start/', phase3_views.chairman_start_session, name='phase3_start_session'),
    path('phase3/meetings/<int:meeting_pk>/end/', phase3_views.chairman_end_session, name='phase3_end_session'),
    path('phase3/meetings/<int:meeting_pk>/results-report/', phase3_views.phase3_session_results_report, name='phase3_session_results_report'),
    path('phase3/meetings/<int:meeting_pk>/analytical-comparison/', session_comparison_views.phase3_analytical_comparison, name='phase3_analytical_comparison'),
    path('phase3/ballots/<int:ballot_pk>/vote/', phase3_views.board_member_cast_vote, name='phase3_cast_vote'),
    path('phase3/issue-decision/<int:app_pk>/', phase3_views.chairman_issue_final_decision, name='phase3_issue_decision'),

    path('workspace/', views.council_governance_dashboard, name='council_workspace'),
    path('meetings/', views.council_meetings_list, name='meetings_list'),
    path('meetings/create/', views.council_meeting_create, name='meeting_create'),
    path('meetings/<int:pk>/', views.meeting_detail, name='meeting_detail'),
    path('meetings/<int:pk>/status/', views.meeting_status_transition, name='meeting_status_transition'),
    path('meetings/<int:pk>/schedule/', views.meeting_update_schedule, name='meeting_update_schedule'),
    path('meetings/<int:pk>/participants/add/', views.meeting_add_participant, name='meeting_add_participant'),
    path('meetings/<int:pk>/attendance/record/', views.meeting_record_attendance, name='meeting_record_attendance'),
    path('meetings/<int:pk>/attachments/upload/', views.meeting_upload_attachment, name='meeting_upload_attachment'),
    path('meetings/<int:pk>/invite/', views.meeting_send_invitations, name='meeting_send_invitations'),
    path('meetings/<int:pk>/rsvp/', views.meeting_rsvp, name='meeting_rsvp'),
    path('meetings/<int:meeting_pk>/agenda/create/', views.agenda_item_create, name='agenda_item_create'),
    path('agenda-items/<int:item_pk>/', views.agenda_item_detail, name='agenda_item_detail'),
    path('agenda-items/<int:item_pk>/discuss/', views.agenda_item_add_discussion, name='agenda_item_add_discussion'),
    path('agenda-items/<int:item_pk>/carry-over/', views.agenda_item_carry_over, name='agenda_item_carry_over'),
    path('agenda-items/<int:item_pk>/ballot/open/', views.agenda_item_ballot_open, name='agenda_item_ballot_open'),
    path('meetings/<int:meeting_pk>/ballots/open/<int:app_pk>/', views.ballot_open, name='ballot_open'),
    path('ballots/<int:pk>/vote/', views.ballot_cast_vote, name='ballot_cast_vote'),
    path('ballots/<int:pk>/close/', views.ballot_close_and_tally, name='ballot_close_and_tally'),
    path('meetings/<int:meeting_pk>/minutes/manage/', views.meeting_minutes_manage, name='meeting_minutes_manage'),
    path('meetings/<int:meeting_pk>/minutes/approve/', views.meeting_minutes_approve, name='meeting_minutes_approve'),
    path('meetings/<int:meeting_pk>/minutes/print/', views.meeting_minutes_print, name='meeting_minutes_print'),
    path('meetings/<int:meeting_pk>/resolutions/create/', views.resolution_create, name='resolution_create'),
    path('resolutions/<int:pk>/status/', views.resolution_update_status, name='resolution_update_status'),
    path('transactions/', views.sovereign_transactions_list, name='sovereign_transactions_list'),
    path('transactions/<int:pk>/', views.sovereign_transaction_detail, name='sovereign_transaction_detail'),
    path('list/', views.council_meetings_list, name='decision_list'),
    path('issue/<int:app_pk>/', views.issue_decision_for_application, name='issue_decision'),
    path('certificate/<int:pk>/', views.certificate_detail, name='certificate_detail'),
    path('certificate/<int:pk>/pdf/', pdf_services.export_certificate_pdf_view, name='certificate_pdf_export'),
    path('certificate/<int:pk>/manage-status/', views.certificate_status_manage, name='certificate_status_manage'),
    path('verify/<uuid:uuid>/', views.verify_certificate_public, name='verify_certificate_public'),
    path('verify/<uuid:uuid>/pdf/', pdf_services.export_certificate_pdf_by_uuid_view, name='verify_certificate_pdf_public'),

    # H.E. Minister of Higher Education and Scientific Research Endpoints
    path('minister/', minister_views.minister_dashboard, name='minister_dashboard'),
    path('minister/nominations/', minister_views.minister_nominations_list, name='minister_nominations_list'),
    path('minister/nominations/create/', minister_views.minister_nomination_create, name='minister_nomination_create'),
    path('minister/nominations/<int:pk>/update/', minister_views.minister_nomination_update, name='minister_nomination_update'),
    path('minister/nominations/<int:pk>/pm-decree/', minister_views.pm_nomination_decree, name='pm_nomination_decree'),
    path('minister/policies/', minister_views.minister_policies_list, name='minister_policies_list'),
    path('minister/policies/create/', minister_views.minister_policy_create, name='minister_policy_create'),
    path('minister/policies/<int:pk>/ratify/', minister_views.minister_policy_ratify, name='minister_policy_ratify'),

    # Phase 3: MoHESR <-> CAQA Joint Enforcement & Unified Admissions Capacity Endpoints
    path('joint-orders/<int:order_pk>/minister-action/', mohe_joint_views.minister_act_joint_order, name='minister_act_joint_order'),
    path('joint-orders/<int:order_pk>/admissions-execute/', mohe_joint_views.admissions_execute_joint_order, name='admissions_execute_joint_order'),
    path('mohe/programs/<int:program_pk>/admissions-update/', mohe_joint_views.admissions_update_program_capacity, name='admissions_update_program_capacity'),

    # Phase 4: Article 41 National Quality Status Reports & Historical Equivalency / Attestation Verifier
    path('national-quality-reports/', mohe_joint_views.national_quality_reports_list, name='national_quality_reports_list'),
    path('national-quality-reports/<int:report_pk>/', mohe_joint_views.national_quality_report_detail, name='national_quality_report_detail'),
    path('national-quality-reports/<int:report_pk>/action/', mohe_joint_views.national_quality_report_action, name='national_quality_report_action'),
    path('equivalency-verify/', mohe_joint_views.historical_equivalency_verifier, name='historical_equivalency_verifier'),
]
