"""
Grievances & Appeals Registry — Permissions, RBAC Decorators & COI Gate Mixins
(صلاحيات وحوكمة وصول سجل التظلمات والطعون الأكاديمية)
"""
from functools import wraps
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import get_user_model

User = get_user_model()


# ──────────────────────────────────────────────────────────────────────────────
# ROLE CONSTANTS (shortcut references)
# ──────────────────────────────────────────────────────────────────────────────

GRIEVANCE_INITIATOR_ROLES = [
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_QUALITY_OFFICER,
]

# Institution roles: see only their own institution's grievances and drafts.
INSTITUTION_ROLES = [
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_QUALITY_OFFICER,
]

LEGAL_REVIEW_ROLES = [User.Roles.LEGAL_DIRECTOR]

COMMITTEE_FORMATION_ROLES = [
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.ADMIN,
]

COMMITTEE_MEMBER_ROLES = [
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.GRIEVANCE_COMMITTEE_MEMBER,
]

BOARD_VOTING_ROLES = [
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
]

FINAL_RULING_ROLES = [
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
]

SECRETARIAT_OVERSIGHT_ROLES = [
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.DG_FINANCE_ADMIN,
]

ADMIN_ROLES = [User.Roles.ADMIN]


# ──────────────────────────────────────────────────────────────────────────────
# BASE HELPERS
# ──────────────────────────────────────────────────────────────────────────────

def _can_view_any_grievance(user) -> bool:
    """Returns True for any role that may read grievance records."""
    privileged = (
        INSTITUTION_ROLES
        + LEGAL_REVIEW_ROLES
        + COMMITTEE_FORMATION_ROLES
        + COMMITTEE_MEMBER_ROLES
        + BOARD_VOTING_ROLES
        + SECRETARIAT_OVERSIGHT_ROLES
        + ADMIN_ROLES
    )
    return user.is_superuser or user.role in privileged


def _can_submit_grievance(user) -> bool:
    """Allowed for University President or Institution/College Quality Officer."""
    return user.role in GRIEVANCE_INITIATOR_ROLES


def _can_conduct_legal_review(user) -> bool:
    return user.role in LEGAL_REVIEW_ROLES or user.is_superuser


def _can_form_committee(user) -> bool:
    return user.role in COMMITTEE_FORMATION_ROLES or user.is_superuser


def _can_declare_coi(user, grievance) -> bool:
    """True only if user is a member of this grievance's committee."""
    try:
        return grievance.committee.members.filter(user=user, coi_signed=False).exists()
    except Exception:
        return False


def _has_coi_clearance(user, grievance) -> bool:
    """Level 5 Gate: COI must be signed before accessing case workspace."""
    try:
        member = grievance.committee.members.filter(user=user).first()
        if member:
            return member.coi_signed
    except Exception:
        pass
    # Admins, legal director, secretariat & chairman always have oversight clearance
    return user.is_superuser or user.role in (
        ADMIN_ROLES + LEGAL_REVIEW_ROLES + SECRETARIAT_OVERSIGHT_ROLES + FINAL_RULING_ROLES
    )


def _can_submit_committee_report(user, grievance) -> bool:
    """Only the committee chairperson may submit the final report."""
    try:
        return grievance.committee.chairperson_id == user.pk
    except Exception:
        return user.is_superuser


def _can_cast_vote(user) -> bool:
    return user.role in BOARD_VOTING_ROLES or user.is_superuser


def _can_finalize_ruling(user) -> bool:
    return user.role in FINAL_RULING_ROLES or user.is_superuser


def _tenant_owns_grievance(user, grievance) -> bool:
    """Verifies that an institution-rep's grievance belongs to their institution."""
    if user.role in (
        LEGAL_REVIEW_ROLES
        + COMMITTEE_FORMATION_ROLES
        + COMMITTEE_MEMBER_ROLES
        + BOARD_VOTING_ROLES
        + SECRETARIAT_OVERSIGHT_ROLES
        + ADMIN_ROLES
    ) or user.is_superuser:
        return True  # Cross-institution access for oversight roles
    return getattr(user, 'institution_id', None) == grievance.institution_id


# ──────────────────────────────────────────────────────────────────────────────
# VIEW DECORATORS
# ──────────────────────────────────────────────────────────────────────────────

def grievance_access_required(view_func):
    """Blocks users who have no business accessing the grievances module."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_view_any_grievance(request.user):
            return HttpResponseForbidden(
                "<h2>غير مصرح</h2><p>ليس لحسابكم صلاحية الوصول إلى سجل التظلمات والطعون.</p>"
            )
        return view_func(request, *args, **kwargs)
    return _wrapped


def grievance_submit_required(view_func):
    """Restricts grievance submission to UNIVERSITY_PRESIDENT only."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_submit_grievance(request.user):
            messages.error(
                request,
                "يقتصر حق تقديم عرائض التظلمات حصراً على رئيس الجامعة. "
                "لا يجوز لعميد مركز الجودة أو أي موظف آخر تقديم الطعن نيابةً عن المؤسسة."
            )
            return redirect('core_dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def legal_review_required(view_func):
    """Restricts legal admissibility review to LEGAL_DIRECTOR."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_conduct_legal_review(request.user):
            return HttpResponseForbidden(
                "<h2>غير مصرح</h2><p>الفحص القانوني مقتصر على مدير الشؤون القانونية والطعون.</p>"
            )
        return view_func(request, *args, **kwargs)
    return _wrapped


def committee_formation_required(view_func):
    """Restricts committee formation to COUNCIL_CHAIRMAN / VICE_CHAIRMAN."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_form_committee(request.user):
            return HttpResponseForbidden(
                "<h2>غير مصرح</h2><p>تشكيل لجنة التظلمات مقتصر على رئيس المجلس أو نائبه.</p>"
            )
        return view_func(request, *args, **kwargs)
    return _wrapped


def coi_gate_required(view_func):
    """
    Level-5 COI Gate: Committee members must sign COI before accessing case workspace.
    pk keyword argument is the GrievanceAppeal PK.
    """
    @wraps(view_func)
    def _wrapped(request, pk, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        from apps.grievances.models import GrievanceAppeal
        grievance = get_object_or_404(GrievanceAppeal, pk=pk)
        if not _has_coi_clearance(request.user, grievance):
            messages.warning(
                request,
                "⛔ بوابة النزاهة والحياد: يجب توقيع إقرار عدم تعارض المصالح (COI) "
                "قبل الاطلاع على ملف التظلم ووثائق المؤسسة وتقارير التقييم السابقة."
            )
            return redirect('grievances:coi_declaration', pk=pk)
        return view_func(request, pk, *args, **kwargs)
    return _wrapped


def board_vote_required(view_func):
    """Restricts board voting to BOARD_MEMBER / COUNCIL_CHAIRMAN / VICE_CHAIRMAN."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_cast_vote(request.user):
            return HttpResponseForbidden(
                "<h2>غير مصرح</h2><p>التصويت مقتصر على أعضاء مجلس الإدارة.</p>"
            )
        return view_func(request, *args, **kwargs)
    return _wrapped


def final_ruling_required(view_func):
    """Restricts final ruling issuance to COUNCIL_CHAIRMAN / VICE_CHAIRMAN."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('accounts:login')
        if not _can_finalize_ruling(request.user):
            return HttpResponseForbidden(
                "<h2>غير مصرح</h2><p>إصدار الحكم النهائي مقتصر على رئيس المجلس أو نائبه.</p>"
            )
        return view_func(request, *args, **kwargs)
    return _wrapped
