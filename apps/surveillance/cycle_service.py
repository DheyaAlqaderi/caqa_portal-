"""
Service helpers for Phase 10: Unified 6-Stage Continuous Improvement & Surveillance Cycle.
"""
from datetime import timedelta
from django.utils import timezone

from apps.accounts.models import User, send_notification, record_audit_log
from apps.decisions.models import AccreditationDecision
from apps.decisions.phase3_views import _dedupe_users, get_university_decision_trio
from apps.surveillance.models import ImprovementSurveillanceCycle, SurveillanceGapItem


SURVEILLANCE_SECRETARIAT_ROLES = (
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_QUALITY,
    User.Roles.ADMIN,
)


def get_surveillance_secretariat_users():
    return list(
        User.objects.filter(
            role__in=[
                User.Roles.COUNCIL_SECRETARY_GENERAL,
                User.Roles.COUNCIL_SECRETARY,
                User.Roles.DG_ACCREDITATION,
                User.Roles.DG_QUALITY,
            ],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        )
    )


def auto_activate_improvement_cycle(decision, actor=None, request=None, notify=True):
    """
    Stage 1 Auto-Activation (per A1):
    Automatically opens & activates an ImprovementSurveillanceCycle immediately upon
    Council Chairman signing a FULL_ACCREDITATION or CONDITIONAL_ACCREDITATION decision:
      - Extracts corrective_requirements lines into structured SurveillanceGapItem rows
      - Sets 30-day Action Plan due date + periodic reporting frequency (6m conditional / 12m full)
      - Transitions directly to STAGE_2_PLANNING and notifies University Trio + authorized Secretariat (A2).
    """
    if decision.decision_type not in [
        AccreditationDecision.DecisionType.FULL_ACCREDITATION,
        AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION,
    ]:
        return None

    today = timezone.now().date()
    is_conditional = (decision.decision_type == AccreditationDecision.DecisionType.CONDITIONAL_ACCREDITATION)
    freq_months = 6 if is_conditional else 12
    plan_due = today + timedelta(days=30)
    next_report_due = today + timedelta(days=30 * freq_months)
    cycle_num = f"IMP-{today.year}-{decision.pk:04d}"

    cycle, created = ImprovementSurveillanceCycle.objects.get_or_create(
        decision=decision,
        defaults={
            'cycle_number': cycle_num,
            'current_stage': ImprovementSurveillanceCycle.Stage.STAGE_2_PLANNING,
            'opened_at': timezone.now(),
            'opened_by': actor,
            'plan_due_date': plan_due,
            'reporting_frequency_months': freq_months,
            'next_report_due_date': next_report_due,
            'opening_directives': (
                f"ملف متابعة وتحسين مفعّل تلقائياً لقرار الاعتماد رقم ({decision.decree_number}) "
                f"[{decision.get_decision_type_display()}]. مطلوب رفع الخطة التنفيذية خلال 30 يوماً "
                f"(قبل {plan_due}) وتقارير الإنجاز كل ({freq_months}) أشهر."
            ),
        },
    )

    if created:
        # Parse corrective requirements into structured gap items
        raw_lines = [
            ln.strip("•-* \t")
            for ln in (decision.corrective_requirements or "").splitlines()
            if ln.strip("•-* \t")
        ]
        if not raw_lines:
            raw_lines = [
                (
                    "استيفاء كافة اشتراطات وتوصيات قرار الاعتماد المشروط وتقديم الأدلة الموثقة لإغلاق الفجوات."
                    if is_conditional else
                    "تنفيذ توصيات التحسين المستمر والمحافظة على معايير الجودة الأكاديمية المعتمدة."
                )
            ]

        priority_default = (
            SurveillanceGapItem.Priority.CRITICAL
            if is_conditional else
            SurveillanceGapItem.Priority.MEDIUM
        )
        for idx, desc in enumerate(raw_lines, start=1):
            SurveillanceGapItem.objects.create(
                cycle=cycle,
                order_index=idx,
                standard_reference=f"توصية قرار المجلس #{idx}",
                gap_description=desc,
                priority=priority_default,
            )

        record_audit_log(
            user=actor,
            action='SURVEILLANCE_CYCLE_AUTO_ACTIVATED',
            target_model='ImprovementSurveillanceCycle',
            target_id=cycle.pk,
            details=(
                f"فتح وتفعيل ملف دورة التحسين ({cycle.cycle_number}) تلقائياً لقرار الاعتماد ({decision.decree_number}) "
                f"بعدد ({len(raw_lines)}) فجوة/توصية."
            ),
            request=request,
        )

        if notify:
            app = decision.application
            # Notify University Trio
            for u in _dedupe_users(get_university_decision_trio(app)):
                send_notification(
                    user=u,
                    title=f"مطلوب إعداد خطة التحسين وتقارير المتابعة لقرار الاعتماد رقم ({decision.decree_number})",
                    message=(
                        f"تم فتح وتفعيل ملف دورة التحسين والمتابعة رقم ({cycle.cycle_number}) لمؤسسة ({app.institution.name}). "
                        f"يرجى إعداد خطة التحسين التنفيذية للفجوات والتوصيات المحددة ورفعها قبل ({plan_due})، "
                        f"مع تقديم تقارير الإنجاز الدورية كل ({freq_months}) أشهر."
                    ),
                    url=f"/surveillance/cycle/{decision.pk}/",
                )

            # Notify Authorized Secretariat Roles (A2: SecGen + Secretariat + DG Accreditation)
            for s in _dedupe_users(get_surveillance_secretariat_users()):
                send_notification(
                    user=s,
                    title=f"تفعيل ملف متابعة وتحسين جديد ({cycle.cycle_number}) — {app.institution.name}",
                    message=(
                        f"فُتح تلقائياً ملف دورة التحسين رقم ({cycle.cycle_number}) لقرار الاعتماد ({decision.decree_number}) "
                        f"[{decision.get_decision_type_display()}]. يمكنك إضافة/تعديل الفجوات ومتابعة استلام خطة الجامعة."
                    ),
                    url=f"/surveillance/cycle/{decision.pk}/",
                )

    return cycle
