"""
Phase 4: Interactive Session Analytical Comparison Engine (المقارنة التحليلية داخل جلسة التصويت).

Allows any authorized attending Board Member or Council Chairman inside a Council Meeting to:
  1. Click the "مقارنة تحليلية" button in the meeting room.
  2. Select ANY 2 or more files/reports docketed in that meeting (within the same dossier
     or across multiple agenda items/dossiers).
  3. Immediately generate a Formal Printable Analytical Comparison Report with:
     - Side-by-side executive comparison matrix across all selected files/reports
     - Standard & Indicator numeric variance analysis (Self-Study % vs External % vs Δ Gap + Evidence coverage)
     - Strengths vs. Deficiencies/Gaps synthesis
     - Automated advisory alignment & tier-guidance summary for Board decision support.
"""
from collections import defaultdict

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from apps.accounts.models import User, record_audit_log
from apps.accreditation.models import SelfStudyIndicatorResponse
from apps.standards.models import RubricEvaluationLevel
from .models import (
    CouncilMeeting,
    CouncilMeetingAttendance,
)
from .tier_utils import get_tier_meta


SSR_SCORE_MAP = {
    SelfStudyIndicatorResponse.ComplianceLevel.MET: 100.0,
    SelfStudyIndicatorResponse.ComplianceLevel.PARTIALLY_MET: 50.0,
    SelfStudyIndicatorResponse.ComplianceLevel.INSUFFICIENT_EVIDENCE: 25.0,
    SelfStudyIndicatorResponse.ComplianceLevel.NOT_MET: 0.0,
}

EXT_SCORE_MAP = {
    RubricEvaluationLevel.FULLY_MET: 100.0,
    RubricEvaluationLevel.SUBSTANTIALLY_MET: 75.0,
    RubricEvaluationLevel.PARTIALLY_MET: 45.0,
    RubricEvaluationLevel.NOT_MET: 0.0,
}


def _can_access_meeting_comparison(user, meeting):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or user.role in [
        User.Roles.COUNCIL_CHAIRMAN,
        User.Roles.COUNCIL_VICE_CHAIRMAN,
        User.Roles.COUNCIL_SECRETARY_GENERAL,
        User.Roles.COUNCIL_SECRETARY,
        User.Roles.ADMIN,
    ]:
        return True
    return CouncilMeetingAttendance.objects.filter(meeting=meeting, member=user).exists()


def _truncate(text, limit=340):
    t = (text or '').strip()
    if len(t) <= limit:
        return t
    return t[:limit].rstrip() + '...'


def _compute_ssr_metrics(app):
    ssr = getattr(app, 'self_study_report', None)
    if not ssr:
        return None
    responses = list(ssr.indicator_responses.select_related('indicator__category').all())
    by_indicator = {}
    scores = []
    met_c = partial_c = not_met_c = 0
    for r in responses:
        val = SSR_SCORE_MAP.get(r.compliance_level, 0.0)
        scores.append(val)
        if r.compliance_level == SelfStudyIndicatorResponse.ComplianceLevel.MET:
            met_c += 1
        elif r.compliance_level == SelfStudyIndicatorResponse.ComplianceLevel.PARTIALLY_MET:
            partial_c += 1
        else:
            not_met_c += 1
        by_indicator[r.indicator_id] = {
            'indicator': r.indicator,
            'score': val,
            'level_display': r.get_compliance_level_display(),
            'notes': r.justification or '',
            'strengths': r.strengths or '',
            'gaps': r.gaps_and_weaknesses or '',
        }
    avg = round(sum(scores) / len(scores), 1) if scores else None
    return {
        'ssr': ssr,
        'responses_count': len(responses),
        'met_count': met_c,
        'partial_count': partial_c,
        'not_met_count': not_met_c,
        'avg_pct': avg,
        'by_indicator': by_indicator,
    }


def _compute_external_metrics(app):
    final_rep = getattr(app, 'final_evaluation_report', None)
    ext_rep = getattr(app, 'external_report', None)
    scores_qs = list(app.indicator_scores.select_related('indicator__category', 'evaluator').all())
    grouped = defaultdict(list)
    ind_obj_map = {}
    strengths_list = []
    gaps_list = []
    for s in scores_qs:
        grouped[s.indicator_id].append(EXT_SCORE_MAP.get(s.score_level, 0.0))
        ind_obj_map[s.indicator_id] = s.indicator
        if s.strengths:
            strengths_list.append(s.strengths.strip())
        if s.weaknesses:
            gaps_list.append(s.weaknesses.strip())

    by_indicator = {}
    ind_avgs = []
    for ind_id, vals in grouped.items():
        ind_avg = round(sum(vals) / len(vals), 1)
        ind_avgs.append(ind_avg)
        by_indicator[ind_id] = {
            'indicator': ind_obj_map[ind_id],
            'score': ind_avg,
            'evaluators_count': len(vals),
        }
    avg = round(sum(ind_avgs) / len(ind_avgs), 1) if ind_avgs else None
    return {
        'final_rep': final_rep,
        'ext_rep': ext_rep,
        'scores_count': len(scores_qs),
        'indicators_evaluated': len(by_indicator),
        'avg_pct': avg,
        'by_indicator': by_indicator,
        'strengths_joined': ' | '.join(strengths_list[:4]),
        'gaps_joined': ' | '.join(gaps_list[:4]),
    }


def _compute_evidence_metrics(app):
    evidences = list(app.evidences.select_related('indicator__category').all())
    by_indicator = defaultdict(int)
    verified_c = 0
    for ev in evidences:
        by_indicator[ev.indicator_id] += 1
        if ev.is_verified:
            verified_c += 1
    total_inds = 0
    if app.standard_version_id:
        for cat in app.standard_version.categories.prefetch_related('indicators').all():
            total_inds += cat.indicators.count()
    covered_inds = len(by_indicator)
    if total_inds == 0:
        ssr = getattr(app, 'self_study_report', None)
        if ssr:
            total_inds = ssr.indicator_responses.count()
    coverage_pct = round((covered_inds * 100.0) / total_inds, 1) if total_inds > 0 else (100.0 if covered_inds else 0.0)
    return {
        'total_count': len(evidences),
        'verified_count': verified_c,
        'covered_indicators': covered_inds,
        'total_indicators': total_inds,
        'coverage_pct': min(100.0, coverage_pct),
        'by_indicator': dict(by_indicator),
    }


def discover_meeting_comparable_files(meeting):
    """
    Enumerates EVERY file and report docketed in `meeting`, grouped by agenda item.
    Returns (groups_list, flat_registry_dict) where flat_registry_dict maps file_key -> rich descriptor.
    """
    agenda_items = meeting.agenda_items.select_related(
        'application__institution',
        'application__college',
        'application__program__college',
        'application__standard_version',
        'evaluation_dossier__compiled_by',
        'registry_grievance__institution',
        'registry_grievance__committee__chairperson',
        'registry_grievance__finance_cleared_by',
    ).prefetch_related(
        'attachments',
        'opening_requests',
    ).all()

    groups = []
    registry = {}

    for item in agenda_items:
        item_files = []
        app = item.application
        dossier = item.evaluation_dossier
        reg_grv = item.registry_grievance
        opening_req = item.opening_requests.select_related('institution', 'target_college').first()
        surv_cycle = item.surveillance_cycles.select_related('closure_report', 'site_visit').first() if hasattr(item, 'surveillance_cycles') else None

        # ------------------------------------------------------------------
        # A. Evaluation Dossier / Accreditation Application Reports
        # ------------------------------------------------------------------
        if app and not reg_grv:
            inst_name = app.institution.name
            scope_lbl = app.program.name if app.program else 'اعتماد مؤسسي شامل'

            # 1. Application Official Report (Signatures + Cost)
            k_app = f"app_report:{item.pk}"
            endorsements = []
            if app.dean_endorsed:
                endorsements.append("عميد الكلية ✓")
            if app.president_endorsed:
                endorsements.append("رئيس الجامعة ✓")
            f_app = {
                'key': k_app,
                'kind': 'APP_REPORT',
                'agenda_item_id': item.pk,
                'application_id': app.pk,
                'app': app,
                'title': f"تقرير طلب الاعتماد الرسمي ({app.application_number})",
                'short_title': 'تقرير الطلب والتوقيعات',
                'subtitle': f"{inst_name} — {scope_lbl}",
                'category_badge': 'طلب الاعتماد والتكلفة',
                'icon': 'fa-file-signature',
                'source_authority': f"{inst_name} + إدارة الاعتماد والمالية",
                'metric_label': 'التوقيعات والموقف',
                'metric_value': ' / '.join(endorsements) if endorsements else app.get_status_display(),
                'metric_pct': None,
                'recommendation': app.get_track_display(),
                'strengths': f"المسار: {app.get_track_display()} | النطاق: {scope_lbl} | جهة التواصل: {app.contact_person_name or 'مسجلة'}",
                'gaps': (
                    f"التكلفة المعتمدة: {f'{app.cost_amount:,.0f} {app.cost_currency}' if app.cost_amount else '—'} | "
                    f"ملاحظات المالية: {app.cost_breakdown_notes or 'لا توجد ملاحظات'}"
                ),
                'summary': f"طلب رقم ({app.application_number}) لـ ({inst_name}) بحالة ({app.get_status_display()}).",
                'date_display': str(app.submission_date.date() if app.submission_date else app.created_at.date()),
            }
            item_files.append(f_app)
            registry[k_app] = f_app

            # 2. Self-Study Report (SSR)
            ssr_m = _compute_ssr_metrics(app)
            k_ssr = f"ssr:{item.pk}"
            if ssr_m:
                ssr = ssr_m['ssr']
                ssr_pct = ssr_m['avg_pct']
                f_ssr = {
                    'key': k_ssr,
                    'kind': 'SSR',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'ssr_metrics': ssr_m,
                    'title': f"تقرير دراسة التقييم الذاتي ({app.application_number})",
                    'short_title': 'التقييم الذاتي (SSR)',
                    'subtitle': f"{inst_name} — {ssr_m['responses_count']} مؤشر مُقيّم ذاتياً",
                    'category_badge': 'التقييم الذاتي',
                    'icon': 'fa-clipboard-list',
                    'source_authority': f"مركز الجودة / لجنة التقييم الذاتي — {inst_name}",
                    'metric_label': 'متوسط الاستيفاء الذاتي',
                    'metric_value': f"{ssr_pct:.1f}%" if ssr_pct is not None else 'تقييم وصفي',
                    'metric_pct': ssr_pct,
                    'recommendation': f"مستوفى: {ssr_m['met_count']} | جزئي: {ssr_m['partial_count']} | غير مستوفى: {ssr_m['not_met_count']}",
                    'strengths': _truncate(ssr.strengths_overview or ssr.executive_summary or 'غير مدونة'),
                    'gaps': _truncate(ssr.weaknesses_and_challenges or 'لم تسجل تحديات ذاتية'),
                    'summary': _truncate(ssr.executive_summary or 'دراسة تقييم ذاتي مقدمة من المؤسسة.'),
                    'date_display': str(ssr.updated_at.date()),
                }
                item_files.append(f_ssr)
                registry[k_ssr] = f_ssr

            # 3. Evidences & Supporting Proof Portfolio
            ev_m = _compute_evidence_metrics(app)
            k_ev = f"evidences:{item.pk}"
            f_ev = {
                'key': k_ev,
                'kind': 'EVIDENCES',
                'agenda_item_id': item.pk,
                'application_id': app.pk,
                'app': app,
                'evidence_metrics': ev_m,
                'title': f"ملف الأدلة والشواهد الثبوتية ({ev_m['total_count']} شاهد)",
                'short_title': 'الأدلة والشواهد',
                'subtitle': f"{inst_name} — تغطية {ev_m['covered_indicators']} مؤشر ({ev_m['coverage_pct']:.1f}%)",
                'category_badge': 'الشواهد والأدلة',
                'icon': 'fa-folder-open',
                'source_authority': f"{inst_name} (تحقق بصمة SHA-256)",
                'metric_label': 'نسبة تغطية المؤشرات بالشواهد',
                'metric_value': f"{ev_m['coverage_pct']:.1f}% ({ev_m['total_count']} شاهد)",
                'metric_pct': ev_m['coverage_pct'],
                'recommendation': f"متحقق من سلامة البصمة: {ev_m['verified_count']} من {ev_m['total_count']}",
                'strengths': f"تم إرفاق ({ev_m['total_count']}) شاهد ثبوتي تغطي ({ev_m['covered_indicators']}) مؤشر من معايير الاعتماد.",
                'gaps': (
                    f"يوجد ({max(0, ev_m['total_indicators'] - ev_m['covered_indicators'])}) مؤشر بدون شواهد مرفوعة."
                    if ev_m['total_indicators'] > ev_m['covered_indicators']
                    else "تغطية مكتملة للمؤشرات المسجلة بالشواهد."
                ),
                'summary': f"إجمالي الشواهد ({ev_m['total_count']}) — نسبة التغطية ({ev_m['coverage_pct']:.1f}%).",
                'date_display': str(app.updated_at.date()),
            }
            item_files.append(f_ev)
            registry[k_ev] = f_ev

            # 4. Desk Review Evaluation (if exists)
            latest_desk = app.desk_reviews.select_related('reviewer').order_by('-reviewed_at').first()
            if latest_desk:
                k_desk = f"desk_review:{item.pk}"
                f_desk = {
                    'key': k_desk,
                    'kind': 'DESK_REVIEW',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'title': f"تقرير الفحص المكتبي الأولي ({app.application_number})",
                    'short_title': 'الفحص المكتبي',
                    'subtitle': f"اكتمال {latest_desk.completeness_percentage}% — {latest_desk.get_decision_display()}",
                    'category_badge': 'الفحص المكتبي',
                    'icon': 'fa-magnifying-glass-chart',
                    'source_authority': f"الفحص الفني / السكرتارية ({latest_desk.reviewer.get_full_name() or latest_desk.reviewer.username})",
                    'metric_label': 'نسبة الاكتمال الشكلي والمكتبي',
                    'metric_value': f"{latest_desk.completeness_percentage}%",
                    'metric_pct': float(latest_desk.completeness_percentage),
                    'recommendation': latest_desk.get_decision_display(),
                    'strengths': _truncate(latest_desk.technical_remarks or 'مستوفى مكتبياً'),
                    'gaps': _truncate(latest_desk.deficiencies_requested or 'لا توجد نواقص جوهرية متبقية'),
                    'summary': _truncate(latest_desk.technical_remarks),
                    'date_display': str(latest_desk.reviewed_at.date()),
                }
                item_files.append(f_desk)
                registry[k_desk] = f_desk

            # 5. Final External Evaluation Report (12 sections + rubric scores)
            ext_m = _compute_external_metrics(app)
            if ext_m['final_rep'] or ext_m['ext_rep'] or ext_m['scores_count'] > 0:
                fr = ext_m['final_rep']
                er = ext_m['ext_rep']
                k_ext = f"external_final:{item.pk}"
                ext_pct = ext_m['avg_pct']
                rec_txt = (
                    fr.get_final_recommendation_display()
                    if fr else (er.get_final_recommendation_display() if er else 'تقييم مؤشرات خارجي')
                )
                f_ext = {
                    'key': k_ext,
                    'kind': 'EXTERNAL_FINAL',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'external_metrics': ext_m,
                    'title': f"التقرير النهائي للتقييم الخارجي ({app.application_number})",
                    'short_title': 'التقييم الخارجي النهائي',
                    'subtitle': f"{inst_name} — {rec_txt}",
                    'category_badge': 'التقييم الخارجي',
                    'icon': 'fa-user-check',
                    'source_authority': "فريق المراجعة والتقييم الخارجي المستقل",
                    'metric_label': 'متوسط التقييم الخارجي للمؤشرات',
                    'metric_value': f"{ext_pct:.1f}%" if ext_pct is not None else 'تقييم فني نوعي',
                    'metric_pct': ext_pct,
                    'recommendation': rec_txt,
                    'strengths': _truncate((fr.key_strengths if fr else '') or (er.preliminary_strengths if er else '') or ext_m['strengths_joined'] or '—'),
                    'gaps': _truncate((fr.deficiencies_and_gaps if fr else '') or (er.preliminary_gaps if er else '') or ext_m['gaps_joined'] or 'لا توجد فجوات حرجة مسجلة'),
                    'summary': _truncate((fr.executive_summary if fr else '') or (er.final_report_text if er else '') or (er.draft_executive_summary if er else '') or 'التقرير النهائي لفريق التقييم الخارجي.'),
                    'technical_opinion': _truncate((fr.technical_opinion if fr else '') or (fr.actionable_recommendations if fr else '')),
                    'date_display': str(fr.updated_at.date() if fr else app.updated_at.date()),
                }
                item_files.append(f_ext)
                registry[k_ext] = f_ext

            # 6. Institution Right-to-Reply Memorandum (if exists)
            er_only = ext_m['ext_rep']
            if er_only and (er_only.institution_reply_text or er_only.team_response_to_reply):
                k_rep = f"inst_reply:{item.pk}"
                f_rep = {
                    'key': k_rep,
                    'kind': 'INST_REPLY',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'title': f"مذكرة رد المؤسسة وتعقيب فريق التقييم ({app.application_number})",
                    'short_title': 'رد المؤسسة (حق الرد)',
                    'subtitle': inst_name,
                    'category_badge': 'حق الرد',
                    'icon': 'fa-reply-all',
                    'source_authority': f"{inst_name} + تعقيب لجنة المراجعة",
                    'metric_label': 'تاريخ تسليم الرد',
                    'metric_value': str(er_only.institution_reply_date.date()) if er_only.institution_reply_date else 'مسجّل',
                    'metric_pct': None,
                    'recommendation': 'مناقشة الوقائع والأخطاء المادية',
                    'strengths': _truncate(er_only.institution_reply_text or '—'),
                    'gaps': _truncate(er_only.team_response_to_reply or 'لم يُدوَّن تعقيب إضافي'),
                    'summary': _truncate(er_only.institution_reply_text),
                    'date_display': str(er_only.institution_reply_date.date() if er_only.institution_reply_date else app.updated_at.date()),
                }
                item_files.append(f_rep)
                registry[k_rep] = f_rep

            # 7. Secretariat Prior Comparison Report (if exists)
            sec_comp = app.comparison_reports.select_related('generated_by').order_by('-created_at').first()
            if sec_comp:
                k_sc = f"sec_comparison:{item.pk}"
                f_sc = {
                    'key': k_sc,
                    'kind': 'SEC_COMPARISON',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'title': sec_comp.title or f"تقرير المقارنة الفني للأمانة ({app.application_number})",
                    'short_title': 'مقارنة الأمانة الفنية',
                    'subtitle': f"أعده: {sec_comp.generated_by.get_full_name() or sec_comp.generated_by.username}",
                    'category_badge': 'الأمانة الفنية',
                    'icon': 'fa-scale-balanced',
                    'source_authority': "الأمانة العامة للمجلس — اللجنة الفنية",
                    'metric_label': 'التوثيق',
                    'metric_value': 'مرفق بمذكرة المجلس',
                    'metric_pct': None,
                    'recommendation': 'تقرير مقارن مرجعي للأمانة العامة',
                    'strengths': _truncate(sec_comp.secretariat_analytical_summary or '—'),
                    'gaps': 'تُراجع الفروقات الرقمية التفصيلية في جدول المؤشرات أدناه.',
                    'summary': _truncate(sec_comp.secretariat_analytical_summary),
                    'date_display': str(sec_comp.created_at.date()),
                }
                item_files.append(f_sc)
                registry[k_sc] = f_sc

            # 8. Financial Clearance & Executive Memo (if dossier exists)
            if dossier:
                k_fin = f"financial_clearance:{item.pk}"
                inv = dossier.latest_invoice
                fin_val = (
                    f"{inv.get_status_display()} ({inv.total_amount:,.0f})"
                    if inv else (dossier.financial_clearance_summary or 'الإخلاء المالي موثق')
                )
                f_fin = {
                    'key': k_fin,
                    'kind': 'FINANCIAL_CLEARANCE',
                    'agenda_item_id': item.pk,
                    'application_id': app.pk,
                    'app': app,
                    'title': f"سند الإخلاء المالي ومذكرة الأمين العام ({dossier.dossier_number})",
                    'short_title': 'الإخلاء المالي ومذكرة الأمين العام',
                    'subtitle': inst_name,
                    'category_badge': 'الإخلاء المالي والملف الجامع',
                    'icon': 'fa-file-invoice-dollar',
                    'source_authority': "الأمين العام للمجلس + الإدارة العامة للشؤون المالية",
                    'metric_label': 'الموقف المالي',
                    'metric_value': fin_val,
                    'metric_pct': 100.0 if (inv and inv.status == 'PAID') else None,
                    'recommendation': dossier.get_status_display(),
                    'strengths': _truncate(dossier.secgen_executive_memo or 'ملف تقييم جامع مكتمل الأركان.'),
                    'gaps': _truncate(dossier.financial_clearance_summary or 'تم التحقق من الإخلاء المالي.'),
                    'summary': _truncate(dossier.secgen_executive_memo),
                    'date_display': str(dossier.compiled_at.date() if dossier.compiled_at else dossier.created_at.date()),
                }
                item_files.append(f_fin)
                registry[k_fin] = f_fin

        # ------------------------------------------------------------------
        # B. Opening Readiness Dossier (if OpeningRequest docketed)
        # ------------------------------------------------------------------
        if opening_req:
            k_op = f"opening_dossier:{item.pk}"
            f_op = {
                'key': k_op,
                'kind': 'OPENING_DOSSIER',
                'agenda_item_id': item.pk,
                'application_id': None,
                'app': None,
                'title': f"ملف جاهزية الافتتاح ({opening_req.request_number}): {opening_req.proposed_name}",
                'short_title': f"جاهزية افتتاح {opening_req.proposed_name}",
                'subtitle': f"{opening_req.institution.name} — {opening_req.get_entity_type_display()}",
                'category_badge': 'دورة الافتتاح',
                'icon': 'fa-door-open',
                'source_authority': "اللجنة الميدانية + سكرتارية الأمانة + الأمين العام",
                'metric_label': 'الطاقة الاستيعابية المقترحة',
                'metric_value': f"{opening_req.field_recommended_capacity or opening_req.proposed_capacity} مقعداً",
                'metric_pct': None,
                'recommendation': opening_req.get_stage_display(),
                'strengths': _truncate(opening_req.field_readiness_report or opening_req.secretariat_final_memo or '—'),
                'gaps': _truncate(opening_req.secgen_endorsement_notes or '—'),
                'summary': _truncate(opening_req.secretariat_final_memo or opening_req.field_readiness_report),
                'date_display': str(opening_req.updated_at.date()),
            }
            item_files.append(f_op)
            registry[k_op] = f_op

        # ------------------------------------------------------------------
        # C. Registry Grievance Appeal Dossier (if docketed)
        # ------------------------------------------------------------------
        if reg_grv:
            committee = getattr(reg_grv, 'committee', None)
            k_grv = f"grievance_dossier:{item.pk}"
            f_grv = {
                'key': k_grv,
                'kind': 'GRIEVANCE_DOSSIER',
                'agenda_item_id': item.pk,
                'application_id': reg_grv.decision.application_id if reg_grv.decision_id else None,
                'app': reg_grv.decision.application if reg_grv.decision_id else None,
                'title': f"ملف التظلم الرسمي وتقرير اللجنة ({reg_grv.grievance_number})",
                'short_title': f"تظلم {reg_grv.grievance_number}",
                'subtitle': f"{reg_grv.institution.name} — {reg_grv.get_ground_category_display()}",
                'category_badge': 'تظلم وطعن قانوني',
                'icon': 'fa-gavel',
                'source_authority': "لجنة التظلم + مدير عام الشؤون القانونية + الشؤون المالية",
                'metric_label': 'سند الإخلاء المالي',
                'metric_value': reg_grv.finance_clearance_number or 'معتمد',
                'metric_pct': None,
                'recommendation': committee.get_committee_recommendation_display() if committee else reg_grv.get_status_display(),
                'strengths': _truncate(reg_grv.petition_summary),
                'gaps': _truncate(committee.reasoned_opinion if committee else '—'),
                'summary': _truncate(committee.reasoned_opinion if committee else reg_grv.petition_summary),
                'date_display': str(reg_grv.updated_at.date()),
            }
            item_files.append(f_grv)
            registry[k_grv] = f_grv

        # ------------------------------------------------------------------
        # D. Surveillance / Improvement Closure Report (if docketed)
        # ------------------------------------------------------------------
        if surv_cycle:
            crep = getattr(surv_cycle, 'closure_report', None)
            k_surv = f"surveillance_closure:{item.pk}"
            pct_v = float(crep.overall_closure_percent) if crep else float(surv_cycle.completion_percentage or 0)
            f_surv = {
                'key': k_surv,
                'kind': 'SURVEILLANCE_CLOSURE',
                'agenda_item_id': item.pk,
                'application_id': surv_cycle.decision.application_id,
                'app': surv_cycle.decision.application,
                'title': f"تقرير مستوى التحسين وإغلاق الفجوات ({surv_cycle.cycle_number})",
                'short_title': f"تقرير التحسين ({surv_cycle.cycle_number})",
                'subtitle': f"{surv_cycle.decision.application.institution.name} — إنجاز {pct_v:.1f}%",
                'category_badge': 'دورة التحسين',
                'icon': 'fa-chart-line',
                'source_authority': "الأمانة العامة (لجنة المتابعة الفنية)",
                'metric_label': 'نسبة إغلاق الفجوات',
                'metric_value': f"{pct_v:.1f}%",
                'metric_pct': pct_v,
                'recommendation': crep.get_secretariat_recommendation_display() if crep else surv_cycle.get_current_stage_display(),
                'strengths': _truncate(crep.comparative_analysis_summary if crep else surv_cycle.opening_directives),
                'gaps': (
                    f"مغلق كلياً: {crep.fully_closed_count} | جزئياً: {crep.partially_closed_count} | غير مغلق: {crep.not_closed_count}"
                    if crep else '—'
                ),
                'summary': _truncate(crep.recommendation_justification if crep else ''),
                'date_display': str(surv_cycle.updated_at.date()),
            }
            item_files.append(f_surv)
            registry[k_surv] = f_surv

        # ------------------------------------------------------------------
        # E. Explicit Uploaded Attachments on this Agenda Item
        # ------------------------------------------------------------------
        for att in item.attachments.all():
            if att.file:
                k_att = f"attachment:{att.pk}"
                f_att = {
                    'key': k_att,
                    'kind': 'ATTACHMENT',
                    'agenda_item_id': item.pk,
                    'application_id': item.application_id,
                    'app': item.application,
                    'title': f"مرفق رسمي: {att.title}",
                    'short_title': att.title[:45],
                    'subtitle': f"نوع الوثيقة: {att.document_type}",
                    'category_badge': 'مرفق بالجلسة',
                    'icon': 'fa-paperclip',
                    'source_authority': att.uploaded_by.get_full_name() if att.uploaded_by else 'الأمانة العامة',
                    'metric_label': 'التصنيف',
                    'metric_value': 'وثيقة سرية' if att.is_confidential else 'مرفق رسمي',
                    'metric_pct': None,
                    'recommendation': 'وثيقة مساندة للمداولة',
                    'strengths': f"ملف مرفق ضمن البند ({item.item_number}): {att.title}",
                    'gaps': '—',
                    'summary': att.title,
                    'file_url': att.file.url,
                    'date_display': str(att.uploaded_at.date()),
                }
                item_files.append(f_att)
                registry[k_att] = f_att

        if item_files:
            groups.append({
                'item': item,
                'files': item_files,
            })

    return groups, registry


def _build_indicator_variance_matrix(selected_files):
    """
    When selected files include SSR and/or External Evaluation and/or Evidences for one or more
    applications, constructs a detailed indicator-by-indicator comparison matrix computing:
      - Self-Study compliance (%)
      - External Evaluation compliance (%)
      - Delta gap (Δ = External - Self)
      - Evidence count per indicator
      - Analytical verdict (تطابق تام / تباين مقبول / تضخيم ذاتي / فجوة حرجة)
    """
    app_buckets = {}
    for f in selected_files:
        app_id = f.get('application_id')
        if not app_id:
            continue
        bucket = app_buckets.setdefault(app_id, {
            'app': f['app'],
            'ssr': None,
            'ext': None,
            'ev': None,
        })
        if f['kind'] == 'SSR':
            bucket['ssr'] = f.get('ssr_metrics')
        elif f['kind'] == 'EXTERNAL_FINAL':
            bucket['ext'] = f.get('external_metrics')
        elif f['kind'] == 'EVIDENCES':
            bucket['ev'] = f.get('evidence_metrics')

    matrices = []
    for app_id, b in app_buckets.items():
        if not (b['ssr'] or b['ext'] or b['ev']):
            continue
        ssr_map = b['ssr']['by_indicator'] if b['ssr'] else {}
        ext_map = b['ext']['by_indicator'] if b['ext'] else {}
        ev_map = b['ev']['by_indicator'] if b['ev'] else {}

        all_ind_ids = list(dict.fromkeys(list(ssr_map.keys()) + list(ext_map.keys()) + list(ev_map.keys())))
        rows = []
        abs_diffs = []
        ext_scores = []
        ssr_scores = []
        critical_gaps = 0

        for ind_id in all_ind_ids:
            s_entry = ssr_map.get(ind_id)
            e_entry = ext_map.get(ind_id)
            ev_cnt = ev_map.get(ind_id, 0)
            ind_obj = (s_entry['indicator'] if s_entry else None) or (e_entry['indicator'] if e_entry else None)
            if not ind_obj:
                continue

            s_val = s_entry['score'] if s_entry else None
            e_val = e_entry['score'] if e_entry else None
            if s_val is not None:
                ssr_scores.append(s_val)
            if e_val is not None:
                ext_scores.append(e_val)

            delta = None
            verdict = 'بيانات أحادية'
            verdict_badge = 'bg-secondary'
            if s_val is not None and e_val is not None:
                delta = round(e_val - s_val, 1)
                abs_diffs.append(abs(delta))
                if abs(delta) <= 10.0 and e_val >= 75.0:
                    verdict = 'تطابق عالٍ واستيفاء قوي'
                    verdict_badge = 'bg-success'
                elif delta < -25.0:
                    verdict = 'تضخيم ذاتي ملحوظ (فجوة حرجة)'
                    verdict_badge = 'bg-danger'
                    critical_gaps += 1
                elif e_val < 50.0:
                    verdict = 'قصور مؤكد يتطلب معالجة'
                    verdict_badge = 'bg-danger'
                    critical_gaps += 1
                elif abs(delta) <= 25.0:
                    verdict = 'تباين متوسط مقبول'
                    verdict_badge = 'bg-warning text-dark'
                else:
                    verdict = 'تقييم خارجي أعلى من الذاتي'
                    verdict_badge = 'bg-info text-dark'
            elif e_val is not None:
                if e_val >= 75.0:
                    verdict = 'استيفاء خارجي قوي'
                    verdict_badge = 'bg-success'
                elif e_val >= 45.0:
                    verdict = 'استيفاء خارجي جزئي'
                    verdict_badge = 'bg-warning text-dark'
                else:
                    verdict = 'غير مستوفى خارجياً'
                    verdict_badge = 'bg-danger'
                    critical_gaps += 1

            rows.append({
                'indicator': ind_obj,
                'category_title': ind_obj.category.title if ind_obj.category_id else '—',
                'ssr_score': f"{s_val:.1f}%" if s_val is not None else '—',
                'ext_score': f"{e_val:.1f}%" if e_val is not None else '—',
                'delta': f"{delta:+.1f}%" if delta is not None else '—',
                'delta_num': delta,
                'ev_count': ev_cnt,
                'verdict': verdict,
                'verdict_badge': verdict_badge,
            })

        avg_ssr = round(sum(ssr_scores) / len(ssr_scores), 1) if ssr_scores else None
        avg_ext = round(sum(ext_scores) / len(ext_scores), 1) if ext_scores else None
        alignment_pct = round(max(0.0, 100.0 - (sum(abs_diffs) / len(abs_diffs))), 1) if abs_diffs else None

        # Advisory tier guidance (strictly indicative; Board Member remains sovereign)
        ref_score = avg_ext if avg_ext is not None else avg_ssr
        advisory_tier = None
        if ref_score is not None:
            if ref_score >= 90.0 and critical_gaps == 0:
                advisory_tier = get_tier_meta('GOLD')
            elif ref_score >= 80.0 and critical_gaps <= 1:
                advisory_tier = get_tier_meta('SILVER')
            elif ref_score >= 70.0:
                advisory_tier = get_tier_meta('BRONZE')
            elif ref_score >= 60.0:
                advisory_tier = get_tier_meta('GOOD')
            else:
                advisory_tier = {
                    'code': 'DENIED',
                    'label': 'مؤشرات دون الحد الأدنى (يُوصى بالتأجيل أو الرفض)',
                    'icon': 'fa-circle-xmark',
                    'badge_style': 'background-color: #dc2626; color: #ffffff;',
                }

        matrices.append({
            'app': b['app'],
            'rows': rows,
            'has_ssr': bool(b['ssr']),
            'has_ext': bool(b['ext']),
            'has_ev': bool(b['ev']),
            'avg_ssr_str': f"{avg_ssr:.1f}%" if avg_ssr is not None else '—',
            'avg_ext_str': f"{avg_ext:.1f}%" if avg_ext is not None else '—',
            'alignment_pct_str': f"{alignment_pct:.1f}%" if alignment_pct is not None else '—',
            'critical_gaps': critical_gaps,
            'advisory_tier': advisory_tier,
        })

    return matrices


@login_required
def phase3_analytical_comparison(request, meeting_pk):
    """
    Interactive Analytical Comparison View for Council Meeting Members:
    - GET without >=2 selected files: renders interactive file picker pre-loaded with all docketed files.
    - GET/POST with >=2 selected file keys: generates the Formal Printable Analytical Comparison Report
      comparing ONLY the exact files chosen by the Board Member, with strict session RBAC & audit logging.
    """
    meeting = get_object_or_404(
        CouncilMeeting.objects.select_related('chairperson_user', 'secretary_user'),
        pk=meeting_pk,
    )
    if not _can_access_meeting_comparison(request.user, meeting):
        return HttpResponseForbidden(
            "غير مصرح لك: المقارنة التحليلية لملفات الجلسة مخصصة حصراً لرئيس وأعضاء مجلس الإدارة المدعوين لهذه الجلسة."
        )

    groups, registry = discover_meeting_comparable_files(meeting)

    raw_keys = request.POST.getlist('file_keys') if request.method == 'POST' else request.GET.getlist('file_keys')
    # Deduplicate while preserving selection order & strictly filtering to keys belonging to THIS meeting (anti-IDOR!)
    selected_keys = []
    seen = set()
    for k in raw_keys:
        k_clean = (k or '').strip()
        if k_clean in registry and k_clean not in seen:
            selected_keys.append(k_clean)
            seen.add(k_clean)

    selected_files = [registry[k] for k in selected_keys]
    selection_error = ''
    comparison_ready = False
    indicator_matrices = []
    primary_institution = None
    primary_college = None

    if raw_keys and len(selected_files) < 2:
        selection_error = "يرجى تحديد ملفين أو تقريرين على الأقل من الملفات المدرجة في الجلسة لإجراء المقارنة التحليلية."
    elif len(selected_files) >= 2:
        comparison_ready = True
        indicator_matrices = _build_indicator_variance_matrix(selected_files)
        inst_set = {f['app'].institution_id for f in selected_files if f.get('app')}
        if len(inst_set) == 1:
            first_app = next(f['app'] for f in selected_files if f.get('app'))
            primary_institution = first_app.institution
            primary_college = first_app.effective_college

        record_audit_log(
            user=request.user,
            action='PHASE3_SESSION_ANALYTICAL_COMPARISON_GENERATED',
            target_model='CouncilMeeting',
            target_id=meeting.pk,
            details=(
                f"توليد تقرير مقارنة تحليلي رسمي في الجلسة ({meeting.meeting_number}) "
                f"لعدد ({len(selected_files)}) ملفات مختارة: {', '.join(f['short_title'] for f in selected_files[:6])}."
            ),
            request=request,
        )

    return render(request, 'decisions/phase3_analytical_comparison.html', {
        'meeting': meeting,
        'file_groups': groups,
        'total_available_files': len(registry),
        'selected_keys': selected_keys,
        'selected_files': selected_files,
        'comparison_ready': comparison_ready,
        'selection_error': selection_error,
        'indicator_matrices': indicator_matrices,
        'primary_institution': primary_institution,
        'primary_college': primary_college,
        'generated_at': timezone.now(),
    })
