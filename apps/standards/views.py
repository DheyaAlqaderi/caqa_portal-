from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import User, record_audit_log, send_notification
from apps.decisions.models import CouncilPolicy
from apps.institutions.models import OpeningReadinessIndicator, OpeningReadinessStandard
from apps.institutions.opening_seed import ensure_opening_standards_seeded
from .models import (
    AcademicSector,
    AccreditationTrackType,
    StandardCategory,
    StandardIndicator,
    StandardVersion,
)

# ==============================================================================
# STRICT GOVERNANCE RBAC FOR STANDARDS & INDICATORS (Phase 2)
# ==============================================================================
STANDARDS_VIEW_ROLES = {
    User.Roles.ADMIN,
    User.Roles.MINISTER,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.BOARD_MEMBER,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
    User.Roles.DG_QUALITY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.DG_EVALUATION,
    User.Roles.LEGAL_DIRECTOR,
}

# Technical authoring (creating/editing drafts, categories, indicators, opening indicators)
STANDARDS_AUTHOR_ROLES = {
    User.Roles.ADMIN,
    User.Roles.DG_QUALITY,
    User.Roles.DG_ACCREDITATION,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_SECRETARY,
}

# Legal/Secretariat review return to draft
STANDARDS_REVIEW_RETURN_ROLES = {
    User.Roles.ADMIN,
    User.Roles.LEGAL_DIRECTOR,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
}

# Council Board approval (UNDER_REVIEW -> APPROVED)
STANDARDS_COUNCIL_APPROVE_ROLES = {
    User.Roles.ADMIN,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
}

# Ministerial Exclusive Activation / Ratification (APPROVED -> ACTIVE)
STANDARDS_MINISTERIAL_ACTIVATE_ROLES = {
    User.Roles.ADMIN,
    User.Roles.MINISTER,
}

# Sovereign / Council Retirement & Lock Management (RETIRED / LOCK)
STANDARDS_ACTIVATE_ROLES = {
    User.Roles.ADMIN,
    User.Roles.MINISTER,
    User.Roles.COUNCIL_CHAIRMAN,
}

ALLOWED_GUIDE_PDF_EXTENSIONS = {'pdf'}
MAX_GUIDE_PDF_BYTES = 20 * 1024 * 1024  # 20 MB


def _can_view_standards_management(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_VIEW_ROLES))


def _can_author_standards(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_AUTHOR_ROLES))


def _can_return_to_draft(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_REVIEW_RETURN_ROLES))


def _can_council_approve_standards(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_COUNCIL_APPROVE_ROLES))


def _can_minister_activate_standards(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_MINISTERIAL_ACTIVATE_ROLES))


def _can_activate_standards(user):
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in STANDARDS_ACTIVATE_ROLES))


def _parse_decimal(val, default=Decimal('10.00')):
    try:
        return Decimal(str(val).strip())
    except (InvalidOperation, ValueError, TypeError):
        return default


def _parse_int(val, default=1):
    try:
        return int(str(val).strip())
    except (ValueError, TypeError):
        return default


def _validate_pdf_upload(uploaded_file):
    if not uploaded_file:
        return True, None
    ext = uploaded_file.name.rsplit('.', 1)[-1].lower() if '.' in uploaded_file.name else ''
    if ext not in ALLOWED_GUIDE_PDF_EXTENSIONS:
        return False, "يُسمح برفع ملفات PDF فقط للوثيقة المرجعية الرسمية للدليل."
    if uploaded_file.size > MAX_GUIDE_PDF_BYTES:
        return False, "حجم ملف الدليل المرجعي يتجاوز الحد الأقصى المسموح (20 ميجابايت)."
    return True, None


# ==============================================================================
# PUBLIC NATIONAL STANDARDS & OPENING READINESS GUIDE (/standards/) — Phase 4
# ==============================================================================

def standards_guide_view(request):
    """
    Public National Standards Guide covering ALL active official frameworks:
      1. INSTITUTIONAL (الاعتماد المؤسسي)
      2. PROGRAMMATIC (الاعتماد البرامجي العام + الهندسي + الإنساني + العلوم الصحية + الدراسات العليا)
      3. MEDICAL_PROGRAMMATIC (الطب البشري WFME-Y)
      4. OPENING (معايير ومؤشرات جاهزية الافتتاح والترخيص الأولي والنهائي — حسب الكيان والقطاع)
    STRICT PUBLIC SECURITY:
      - NEVER leaks DRAFT, UNDER_REVIEW, APPROVED, or RETIRED StandardVersions.
      - NEVER displays inactive StandardCategories or inactive OpeningReadinessStandards/Indicators.
    """
    selected_track = request.GET.get('track', AccreditationTrackType.INSTITUTIONAL).strip()
    valid_tracks = {c[0] for c in AccreditationTrackType.choices} | {'OPENING'}
    if selected_track not in valid_tracks:
        selected_track = AccreditationTrackType.INSTITUTIONAL

    selected_sector = request.GET.get('sector', '').strip()
    opening_scope = request.GET.get('opening_scope', '').strip()
    search_q = request.GET.get('q', '').strip()
    q_lower = search_q.lower()

    selected_version = None
    active_versions = []
    categories_data = []
    total_categories = 0
    total_indicators = 0
    core_indicators = 0
    opening_data = []
    governing_policies = []

    if selected_track == 'OPENING':
        ensure_opening_standards_seeded()
        ostds = OpeningReadinessStandard.objects.filter(
            is_active=True
        ).select_related('governing_policy').prefetch_related('indicators').order_by('order', 'code')

        for ostd in ostds:
            inds = [
                ind for ind in ostd.indicators.all().order_by('order', 'code')
                if ind.is_active
            ]
            if selected_sector:
                inds = [i for i in inds if i.academic_sector == selected_sector]
            if opening_scope:
                inds = [i for i in inds if i.entity_scope == opening_scope]
            if q_lower:
                inds = [
                    i for i in inds
                    if q_lower in f"{i.code} {i.title} {i.suggested_evidences} {ostd.title}".lower()
                ]
            if inds or not (selected_sector or opening_scope or q_lower):
                opening_data.append({'standard': ostd, 'indicators': inds})
                total_categories += 1
                total_indicators += len(inds)
                core_indicators += sum(1 for i in inds if i.is_mandatory)
    else:
        active_versions_qs = StandardVersion.objects.filter(
            track=selected_track,
            status=StandardVersion.VersionStatus.ACTIVE,
        ).prefetch_related('governing_policies').order_by('academic_sector', '-effective_date', '-id')
        active_versions = list(active_versions_qs)

        if selected_sector:
            selected_version = active_versions_qs.filter(academic_sector=selected_sector).first()
        if not selected_version:
            selected_version = (
                active_versions_qs.filter(academic_sector=AcademicSector.GENERAL).first()
                or active_versions_qs.first()
            )
            if selected_version and not selected_sector:
                selected_sector = selected_version.academic_sector

        if selected_version:
            governing_policies = list(
                selected_version.governing_policies.filter(
                    status__in=[CouncilPolicy.RatificationStatus.RATIFIED, CouncilPolicy.RatificationStatus.EFFECTIVE]
                )
            )
            cats_qs = StandardCategory.objects.filter(
                version=selected_version,
                is_active=True,
            ).prefetch_related('indicators').order_by('order', 'code')
        else:
            cats_qs = StandardCategory.objects.none()

        for cat in cats_qs:
            inds = list(cat.indicators.all().order_by('order', 'code'))
            if q_lower:
                cat_match = q_lower in f"{cat.code} {cat.title} {cat.description}".lower()
                if not cat_match:
                    inds = [
                        i for i in inds
                        if q_lower in f"{i.code} {i.title} {i.explanation} {i.suggested_evidences}".lower()
                    ]
                    if not inds:
                        continue
            categories_data.append({'category': cat, 'indicators': inds})
            total_categories += 1
            total_indicators += len(inds)
            core_indicators += sum(1 for i in inds if i.is_core_standard)

    context = {
        'selected_track': selected_track,
        'selected_sector': selected_sector,
        'opening_scope': opening_scope,
        'search_q': search_q,
        'selected_version': selected_version,
        'active_versions': active_versions,
        'governing_policies': governing_policies,
        'categories': [c['category'] for c in categories_data],  # backward compatibility
        'categories_data': categories_data,
        'opening_data': opening_data,
        'total_categories': total_categories,
        'total_indicators': total_indicators,
        'core_indicators': core_indicators,
        'track_choices': AccreditationTrackType.choices,
        'sector_choices': AcademicSector.choices,
        'opening_scope_choices': OpeningReadinessIndicator.EntityScope.choices,
        'can_manage_standards': _can_view_standards_management(request.user),
    }
    return render(request, 'standards/guide.html', context)


# ==============================================================================
# UNIFIED STANDARDS & OPENING READINESS MANAGEMENT DASHBOARD
# ==============================================================================

@login_required
def standards_manage_dashboard(request):
    if not _can_view_standards_management(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إدارة المعايير والمؤشرات الوطنية مخصصة لمسؤولي الجودة والاعتماد والأمانة ومجلس الإدارة والوزارة."
        )

    section = request.GET.get('section', 'accreditation').strip()
    if section not in ('accreditation', 'opening'):
        section = 'accreditation'

    selected_track = request.GET.get('track', '').strip()
    selected_sector = request.GET.get('sector', '').strip()
    selected_version_id = request.GET.get('version_id', '').strip()
    selected_status = request.GET.get('status', '').strip()

    versions_qs = StandardVersion.objects.annotate(
        categories_count=Count('categories', distinct=True),
        indicators_count=Count('categories__indicators', distinct=True),
        apps_count=Count('applications', distinct=True),
    ).prefetch_related('categories', 'governing_policies').order_by('track', 'academic_sector', '-id')

    if selected_track:
        versions_qs = versions_qs.filter(track=selected_track)
    if selected_sector:
        versions_qs = versions_qs.filter(academic_sector=selected_sector)
    if selected_status:
        versions_qs = versions_qs.filter(status=selected_status)

    versions_list = list(versions_qs)
    selected_version = None
    if selected_version_id.isdigit():
        selected_version = StandardVersion.objects.filter(pk=int(selected_version_id)).first()
    if not selected_version and versions_list:
        selected_version = versions_list[0]

    categories_qs = StandardCategory.objects.select_related('version').prefetch_related('indicators').order_by('order', 'code')
    if selected_version:
        categories_qs = categories_qs.filter(version=selected_version)
    else:
        if selected_track:
            categories_qs = categories_qs.filter(track=selected_track)
        if selected_sector:
            categories_qs = categories_qs.filter(version__academic_sector=selected_sector)

    # Opening Readiness Standards & Indicators (Section 2)
    ensure_opening_standards_seeded()
    opening_sector_filter = request.GET.get('opening_sector', '').strip()
    opening_scope_filter = request.GET.get('opening_scope', '').strip()

    opening_standards = OpeningReadinessStandard.objects.select_related('governing_policy').prefetch_related('indicators').order_by('order', 'code')
    opening_data = []
    opening_total_indicators = 0
    for ostd in opening_standards:
        inds = list(ostd.indicators.all().order_by('order', 'code'))
        if opening_sector_filter:
            inds = [i for i in inds if i.academic_sector == opening_sector_filter]
        if opening_scope_filter:
            inds = [i for i in inds if i.entity_scope == opening_scope_filter]
        opening_total_indicators += len(inds)
        opening_data.append({
            'standard': ostd,
            'indicators': inds,
        })

    context = {
        'section': section,
        'versions': versions_list,
        'selected_version': selected_version,
        'categories': categories_qs,
        'selected_track': selected_track,
        'selected_sector': selected_sector,
        'selected_status': selected_status,
        'track_choices': AccreditationTrackType.choices,
        'sector_choices': AcademicSector.choices,
        'status_choices': StandardVersion.VersionStatus.choices,
        'total_versions': StandardVersion.objects.count(),
        'active_versions_count': StandardVersion.objects.filter(status=StandardVersion.VersionStatus.ACTIVE).count(),
        'total_categories': StandardCategory.objects.count(),
        'total_indicators': StandardIndicator.objects.count(),
        'core_indicators': StandardIndicator.objects.filter(is_core_standard=True).count(),
        # Opening tab context
        'opening_data': opening_data,
        'opening_total_standards': OpeningReadinessStandard.objects.count(),
        'opening_total_indicators': OpeningReadinessIndicator.objects.count(),
        'opening_filtered_indicators_count': opening_total_indicators,
        'opening_sector_filter': opening_sector_filter,
        'opening_scope_filter': opening_scope_filter,
        'opening_scope_choices': OpeningReadinessIndicator.EntityScope.choices,
        # Permissions flags for UI
        'can_author': _can_author_standards(request.user),
        'can_return_draft': _can_return_to_draft(request.user),
        'can_council_approve': _can_council_approve_standards(request.user),
        'can_activate': _can_activate_standards(request.user),
        'can_minister_activate': _can_minister_activate_standards(request.user),
    }
    return render(request, 'standards/manage_dashboard.html', context)


# ==============================================================================
# STANDARD VERSION CRUD, CLONING, LOCKING & GOVERNANCE LIFECYCLE
# ==============================================================================

@login_required
def version_create(request):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden(
            "غير مصرح لك: إنشاء مسودات إصدارات المعايير الوطنية مخصص لإدارة الجودة والاعتماد والأمانة العامة."
        )

    if request.method == 'POST':
        track = request.POST.get('track', '').strip()
        academic_sector = request.POST.get('academic_sector', AcademicSector.GENERAL).strip()
        title = request.POST.get('title', '').strip()
        version_number = request.POST.get('version_number', '1.0').strip() or '1.0'
        spec = request.POST.get('specialization_or_field', '').strip()
        decree = request.POST.get('adoption_decree', '').strip()
        gov_ref = request.POST.get('governing_regulation_ref', '').strip()
        passing_score = _parse_decimal(request.POST.get('passing_score_threshold'), Decimal('70.00'))
        conditional_score = _parse_decimal(request.POST.get('conditional_score_threshold'), Decimal('55.00'))
        require_core = 'require_all_core_standards' in request.POST
        changelog = request.POST.get('changelog', '').strip()
        ref_doc = request.FILES.get('reference_document')

        if track not in dict(AccreditationTrackType.choices) or not title:
            messages.error(request, "يرجى تحديد مسار الاعتماد وإدخال عنوان الإصدار.")
            return render(request, 'standards/version_form.html', {
                'track_choices': AccreditationTrackType.choices,
                'sector_choices': AcademicSector.choices,
            })

        if academic_sector not in dict(AcademicSector.choices):
            academic_sector = AcademicSector.GENERAL

        ok_pdf, pdf_err = _validate_pdf_upload(ref_doc)
        if not ok_pdf:
            messages.error(request, pdf_err)
            return render(request, 'standards/version_form.html', {
                'track_choices': AccreditationTrackType.choices,
                'sector_choices': AcademicSector.choices,
            })

        # STRICT GOVERNANCE: Every new version ALWAYS starts as DRAFT (never instant ACTIVE!)
        ver = StandardVersion.objects.create(
            track=track,
            academic_sector=academic_sector,
            title=title,
            version_number=version_number,
            specialization_or_field=spec,
            adoption_decree=decree,
            governing_regulation_ref=gov_ref,
            passing_score_threshold=passing_score,
            conditional_score_threshold=conditional_score,
            require_all_core_standards=require_core,
            changelog=changelog,
            reference_document=ref_doc,
            status=StandardVersion.VersionStatus.DRAFT,
        )

        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_DRAFT_CREATED',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"إنشاء مسودة إصدار معايير جديد ({ver.title}) v{ver.version_number} [{ver.get_academic_sector_display()}]",
            request=request,
        )

        messages.success(
            request,
            f"تم إنشاء مسودة الإصدار ({ver.title} v{ver.version_number}) بنجاح. "
            "يرجى إضافة المعايير والمؤشرات بحيث يبلغ مجموع الأوزان 100% قبل رفعه للمراجعة والاعتماد."
        )
        return redirect(f"/standards/manage/?version_id={ver.pk}")

    return render(request, 'standards/version_form.html', {
        'track_choices': AccreditationTrackType.choices,
        'sector_choices': AcademicSector.choices,
    })


@login_required
def version_edit(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل بيانات إصدارات المعايير الوطنية.")

    ver = get_object_or_404(StandardVersion, pk=pk)
    if ver.is_effectively_locked and not (request.user.is_superuser or request.user.role == User.Roles.ADMIN):
        return HttpResponseForbidden(
            "هذا الإصدار مقفول/مجمّد أو مرتبط بطلبات قائمة ولا يمكن تعديله مباشرة؛ "
            "يرجى استخدام زر «استنساخ إلى إصدار جديد (مسودة)» لإجراء التعديلات."
        )

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        version_number = request.POST.get('version_number', ver.version_number).strip() or ver.version_number
        academic_sector = request.POST.get('academic_sector', ver.academic_sector).strip()
        spec = request.POST.get('specialization_or_field', '').strip()
        decree = request.POST.get('adoption_decree', '').strip()
        gov_ref = request.POST.get('governing_regulation_ref', '').strip()
        passing_score = _parse_decimal(request.POST.get('passing_score_threshold'), ver.passing_score_threshold)
        conditional_score = _parse_decimal(request.POST.get('conditional_score_threshold'), ver.conditional_score_threshold)
        require_core = 'require_all_core_standards' in request.POST
        changelog = request.POST.get('changelog', '').strip()
        effective_date = request.POST.get('effective_date', '').strip() or None
        ref_doc = request.FILES.get('reference_document')

        if not title:
            messages.error(request, "عنوان الإصدار مطلوب.")
            return redirect('standards:version_edit', pk=ver.pk)

        ok_pdf, pdf_err = _validate_pdf_upload(ref_doc)
        if not ok_pdf:
            messages.error(request, pdf_err)
            return redirect('standards:version_edit', pk=ver.pk)

        ver.title = title
        ver.version_number = version_number
        if academic_sector in dict(AcademicSector.choices):
            ver.academic_sector = academic_sector
        ver.specialization_or_field = spec
        ver.adoption_decree = decree
        ver.governing_regulation_ref = gov_ref
        ver.passing_score_threshold = passing_score
        ver.conditional_score_threshold = conditional_score
        ver.require_all_core_standards = require_core
        ver.changelog = changelog
        if effective_date:
            ver.effective_date = effective_date
        if ref_doc:
            ver.reference_document = ref_doc
        ver.save()

        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_UPDATED',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"تحديث بيانات إصدار المعايير ({ver.title} v{ver.version_number}).",
            request=request,
        )
        messages.success(request, f"تم تحديث بيانات الإصدار ({ver.title}) بنجاح.")
        return redirect(f"/standards/manage/?version_id={ver.pk}")

    return render(request, 'standards/version_form.html', {
        'version': ver,
        'track_choices': AccreditationTrackType.choices,
        'sector_choices': AcademicSector.choices,
    })


@login_required
@require_POST
def version_clone(request, pk):
    """
    Deep-clones an existing StandardVersion (including all its StandardCategories and StandardIndicators)
    into a fresh editable DRAFT version, preserving complete integrity of the locked/active original!
    """
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك باستنساخ إصدارات المعايير.")

    source = get_object_or_404(StandardVersion.objects.prefetch_related('categories__indicators'), pk=pk)
    new_ver_num = request.POST.get('new_version_number', '').strip()
    if not new_ver_num:
        try:
            major = int(source.version_number.split('.')[0])
            new_ver_num = f"{major + 1}.0"
        except Exception:
            new_ver_num = f"{source.version_number}-new"

    with transaction.atomic():
        cloned = StandardVersion.objects.create(
            track=source.track,
            academic_sector=source.academic_sector,
            specialization_or_field=source.specialization_or_field,
            title=source.title,
            version_number=new_ver_num,
            governing_regulation_ref=source.governing_regulation_ref,
            passing_score_threshold=source.passing_score_threshold,
            conditional_score_threshold=source.conditional_score_threshold,
            require_all_core_standards=source.require_all_core_standards,
            changelog=f"مستنسخ من الإصدار ({source.version_number}) للتحديث والمراجعة.",
            status=StandardVersion.VersionStatus.DRAFT,
            is_locked=False,
        )
        for cat in source.categories.all().order_by('order', 'code'):
            new_cat = StandardCategory.objects.create(
                version=cloned,
                track=cloned.track,
                code=cat.code,
                title=cat.title,
                description=cat.description,
                weight_percentage=cat.weight_percentage,
                order=cat.order,
                is_active=cat.is_active,
            )
            for ind in cat.indicators.all().order_by('order', 'code'):
                StandardIndicator.objects.create(
                    category=new_cat,
                    code=ind.code,
                    title=ind.title,
                    explanation=ind.explanation,
                    suggested_evidences=ind.suggested_evidences,
                    is_core_standard=ind.is_core_standard,
                    order=ind.order,
                )

        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_CLONED',
            target_model='StandardVersion',
            target_id=cloned.pk,
            details=f"استنساخ إصدار المعايير ({source.title} v{source.version_number}) إلى مسودة جديدة v{cloned.version_number}.",
            request=request,
        )

    messages.success(
        request,
        f"تم استنساخ الدليل إلى مسودة جديدة قابلة للتعديل (إصدار {cloned.version_number}) مع كافة معاييره ومؤشراته بنجاح."
    )
    return redirect(f"/standards/manage/?version_id={cloned.pk}")


@login_required
@require_POST
def version_transition(request, pk):
    """
    Enforces the 4-stage Sovereign Governance Lifecycle for StandardVersion:
      1. submit_review:   DRAFT -> UNDER_REVIEW   (requires 100.00% balanced weights; author roles)
      2. return_draft:    UNDER_REVIEW -> DRAFT   (legal/secgen/chairman/admin)
      3. council_approve: UNDER_REVIEW -> APPROVED (chairman/vice-chairman/admin; requires 100.00%)
      4. activate:        APPROVED -> ACTIVE      (minister/chairman/admin; requires 100.00% + decree; retires previous active in same track+sector)
      5. retire:          ACTIVE -> RETIRED       (minister/chairman/admin)
      6. toggle_lock:     Locks/unlocks version   (chairman/minister/admin)
    """
    ver = get_object_or_404(StandardVersion, pk=pk)
    action = request.POST.get('action', '').strip()
    note = request.POST.get('note', '').strip()

    if action == 'submit_review':
        if not _can_author_standards(request.user):
            return HttpResponseForbidden("غير مصرح لك برفع مسودة المعايير للمراجعة الفنية والقانونية.")
        if ver.status != StandardVersion.VersionStatus.DRAFT:
            messages.error(request, "لا يمكن رفع هذا الإصدار للمراجعة لأنه ليس في حالة «مسودة».")
            return redirect(f"/standards/manage/?version_id={ver.pk}")
        if not ver.categories.filter(is_active=True).exists() or not ver.is_weight_balanced:
            messages.error(
                request,
                f"حظر فني: لا يجوز رفع الإصدار للمراجعة قبل أن يساوي مجموع أوزان معاييره المفعّلة 100.00% بالتمام "
                f"(المجموع الحالي: {ver.total_weight}%)."
            )
            return redirect(f"/standards/manage/?version_id={ver.pk}")

        ver.status = StandardVersion.VersionStatus.UNDER_REVIEW
        ver.save(update_fields=['status', 'updated_at'])
        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_SUBMITTED_REVIEW',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"رفع إصدار المعايير ({ver.title} v{ver.version_number}) للمراجعة الفنية والقانونية وإدراج المجلس.",
            request=request,
        )
        for u in User.objects.filter(
            role__in=[User.Roles.LEGAL_DIRECTOR, User.Roles.COUNCIL_SECRETARY_GENERAL, User.Roles.COUNCIL_CHAIRMAN],
            is_active=True,
            approval_status=User.ApprovalStatus.APPROVED,
        ):
            send_notification(
                user=u,
                title=f"إصدار معايير جاهز للمراجعة والإقرار: {ver.title} (v{ver.version_number})",
                message=f"رُفع إصدار المعايير ({ver.title} — {ver.get_academic_sector_display()}) بمجموع أوزان متزن 100% للمراجعة والإقرار.",
                url=f"/standards/manage/?version_id={ver.pk}",
            )
        messages.success(request, "تم رفع إصدار المعايير للمراجعة الفنية والقانونية وإدراج مجلس الإدارة بنجاح.")

    elif action == 'return_draft':
        if not _can_return_to_draft(request.user):
            return HttpResponseForbidden("غير مصرح لك بإعادة إصدار المعايير إلى حالة المسودة.")
        if ver.status not in (StandardVersion.VersionStatus.UNDER_REVIEW, StandardVersion.VersionStatus.APPROVED):
            messages.error(request, "لا يمكن إعادة هذا الإصدار إلى المسودة من حالته الحالية.")
            return redirect(f"/standards/manage/?version_id={ver.pk}")
        ver.status = StandardVersion.VersionStatus.DRAFT
        if note:
            ver.changelog = (ver.changelog + f"\n[إعادة للمسودة بواسطة {request.user.get_full_name() or request.user.username}]: {note}").strip()
        ver.save(update_fields=['status', 'changelog', 'updated_at'])
        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_RETURNED_DRAFT',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"إعادة إصدار المعايير ({ver.title} v{ver.version_number}) إلى حالة المسودة للتعديل. {note}",
            request=request,
        )
        messages.info(request, "تمت إعادة الإصدار إلى حالة «مسودة قيد الإعداد» لاستكمال التعديلات.")

    elif action == 'council_approve':
        if not _can_council_approve_standards(request.user):
            return HttpResponseForbidden("غير مصرح لك: إقرار إصدار المعايير الوطنية مخصص لرئيس أو نائب رئيس مجلس الإدارة.")
        if ver.status != StandardVersion.VersionStatus.UNDER_REVIEW:
            messages.error(request, "يجب أن يكون الإصدار في حالة «قيد المراجعة الفنية والقانونية» قبل إقراره من المجلس.")
            return redirect(f"/standards/manage/?version_id={ver.pk}")
        if not ver.is_weight_balanced:
            messages.error(request, f"لا يمكن إقرار الإصدار؛ مجموع الأوزان النسبية ({ver.total_weight}%) لا يساوي 100.00%.")
            return redirect(f"/standards/manage/?version_id={ver.pk}")

        ver.status = StandardVersion.VersionStatus.APPROVED
        ver.issue_date = ver.issue_date or timezone.localdate()
        ver.save(update_fields=['status', 'issue_date', 'updated_at'])
        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_COUNCIL_APPROVED',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"إقرار مجلس الإدارة لإصدار المعايير ({ver.title} v{ver.version_number}) ورفعه للمصادقة الوزارية.",
            request=request,
        )
        for u in User.objects.filter(role=User.Roles.MINISTER, is_active=True, approval_status=User.ApprovalStatus.APPROVED):
            send_notification(
                user=u,
                title=f"للمصادقة الوزارية والتفعيل: دليل المعايير ({ver.title} v{ver.version_number})",
                message=f"أقرّ مجلس الاعتماد الأكاديمي دليل المعايير ({ver.title} — {ver.get_academic_sector_display()}) وهو جاهز للمصادقة الوزارية وتفعيل النفاذ.",
                url=f"/standards/manage/?version_id={ver.pk}",
            )
        messages.success(request, "تم إقرار الإصدار من مجلس الإدارة بنجاح، وهو جاهز الآن للمصادقة الوزارية وتفعيل النفاذ الرسمي.")

    elif action == 'activate':
        if not _can_minister_activate_standards(request.user):
            return HttpResponseForbidden(
                "غير مصرح لك (حوكمة وزارة التعليم العالي والمجلس): المصادقة الوزارية وتفعيل نفاذ إصدار المعايير الوطنية "
                "مخصص حصراً لمعالي وزير التعليم العالي والبحث العلمي بعد إقرار المجلس الفني."
            )
        if ver.status != StandardVersion.VersionStatus.APPROVED:
            messages.error(request, "حظر حوكمة: لا يجوز تفعيل إصدار المعايير إلا بعد إقراره رسمياً من مجلس الإدارة (APPROVED).")
            return redirect('/decisions/minister-hub/?section=1' if request.POST.get('from_hub') == 'minister' else f"/standards/manage/?version_id={ver.pk}")
        if not ver.is_weight_balanced:
            messages.error(request, f"حظر فني: مجموع أوزان الإصدار ({ver.total_weight}%) يجب أن يساوي 100.00% قبل التفعيل.")
            return redirect('/decisions/minister-hub/?section=1' if request.POST.get('from_hub') == 'minister' else f"/standards/manage/?version_id={ver.pk}")

        decree = request.POST.get('adoption_decree', '').strip() or ver.adoption_decree
        if not decree:
            messages.error(request, "يجب إدخال رقم وتاريخ القرار الوزاري / قرار الاعتماد الرسمي قبل تفعيل النفاذ.")
            return redirect('/decisions/minister-hub/?section=1' if request.POST.get('from_hub') == 'minister' else f"/standards/manage/?version_id={ver.pk}")

        retire_previous = request.POST.get('retire_previous', '1') == '1'
        with transaction.atomic():
            if retire_previous:
                StandardVersion.objects.filter(
                    track=ver.track,
                    academic_sector=ver.academic_sector,
                    status=StandardVersion.VersionStatus.ACTIVE,
                ).exclude(pk=ver.pk).update(
                    status=StandardVersion.VersionStatus.RETIRED,
                    is_locked=True,
                )
            ver.adoption_decree = decree
            ver.effective_date = ver.effective_date or timezone.localdate()
            ver.status = StandardVersion.VersionStatus.ACTIVE
            ver.save(update_fields=['adoption_decree', 'effective_date', 'status', 'updated_at'])

            from apps.decisions.models import SovereignTransaction
            SovereignTransaction.objects.get_or_create(
                reference_number=f"SOV-STD-{ver.pk:04d}-{timezone.now().strftime('%Y%m%d%H%M')}",
                defaults={
                    'transaction_type': SovereignTransaction.TransactionType.POLICY_RATIFICATION,
                    'sender': request.user,
                    'sending_authority': 'معالي وزير التعليم العالي والبحث العلمي',
                    'receiving_authority': 'مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
                    'subject': f"المصادقة الوزارية وتفعيل نفاذ دليل المعايير الوطنية: {ver.title} (v{ver.version_number})",
                    'description': f"القرار الوزاري المعتمد: {decree} | تاريخ النفاذ: {ver.effective_date}",
                    'status': SovereignTransaction.TransactionStatus.APPROVED,
                },
            )

            record_audit_log(
                user=request.user,
                action='STANDARD_VERSION_ACTIVATED',
                target_model='StandardVersion',
                target_id=ver.pk,
                details=f"المصادقة الوزارية وتفعيل نفاذ إصدار المعايير ({ver.title} v{ver.version_number}) بالقرار ({decree}).",
                request=request,
            )
            for u in User.objects.filter(
                role__in=[
                    User.Roles.COUNCIL_CHAIRMAN,
                    User.Roles.COUNCIL_SECRETARY_GENERAL,
                    User.Roles.DG_QUALITY,
                    User.Roles.DG_ACCREDITATION,
                    User.Roles.DG_EVALUATION,
                ],
                is_active=True,
                approval_status=User.ApprovalStatus.APPROVED,
            ):
                send_notification(
                    user=u,
                    title=f"مصادقة وزارية وتفعيل دليل معايير وطني جديد: {ver.title} (v{ver.version_number})",
                    message=f"صادق معالي وزير التعليم العالي وفعّل نفاذ ({ver.title}) بموجب القرار الوزاري ({decree}) ليصبح الدليل المعتمد للطلبات الجديدة.",
                    url=f"/standards/manage/?version_id={ver.pk}",
                )
        messages.success(request, f"تمت المصادقة الوزارية وتفعيل الإصدار ({ver.title} v{ver.version_number}) رسمياً بنجاح.")
        if request.POST.get('from_hub') == 'minister':
            return redirect('/decisions/minister-hub/?section=1')

    elif action == 'retire':
        if not _can_activate_standards(request.user):
            return HttpResponseForbidden("غير مصرح لك بأرشفة/تقاعد إصدارات المعايير الوطنية.")
        ver.status = StandardVersion.VersionStatus.RETIRED
        ver.is_locked = True
        ver.save(update_fields=['status', 'is_locked', 'updated_at'])
        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_RETIRED',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"تقاعد وأرشفة إصدار المعايير ({ver.title} v{ver.version_number}).",
            request=request,
        )
        messages.warning(request, f"تمت أرشفة وتقاعد الإصدار ({ver.title} v{ver.version_number}) وقفل تعديله.")

    elif action == 'toggle_lock':
        if not _can_activate_standards(request.user):
            return HttpResponseForbidden("غير مصرح لك بقفل أو فك قفل إصدارات المعايير.")
        if ver.has_linked_applications and ver.is_locked:
            messages.error(request, "لا يمكن فك قفل هذا الإصدار لوجود طلبات اعتماد قائمة ومرتبطة به؛ استخدم الاستنساخ لإنشاء إصدار أحدث.")
            return redirect(f"/standards/manage/?version_id={ver.pk}")
        ver.is_locked = not ver.is_locked
        ver.save(update_fields=['is_locked', 'updated_at'])
        record_audit_log(
            user=request.user,
            action='STANDARD_VERSION_LOCK_TOGGLED',
            target_model='StandardVersion',
            target_id=ver.pk,
            details=f"{'قفل وتجميد' if ver.is_locked else 'فك قفل'} إصدار المعايير ({ver.title} v{ver.version_number}).",
            request=request,
        )
        messages.success(request, "تم تحديث حالة قفل الإصدار بنجاح.")
    else:
        messages.error(request, "إجراء غير معروف.")

    return redirect(f"/standards/manage/?version_id={ver.pk}")


# ==============================================================================
# STANDARD CATEGORY & INDICATOR CRUD (WITH VERSION-LOCK & WEIGHT GUARD)
# ==============================================================================

@login_required
def category_create(request):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بإضافة معايير جديدة.")

    versions = StandardVersion.objects.exclude(status=StandardVersion.VersionStatus.RETIRED).order_by('track', 'academic_sector', '-id')
    preselected_version_id = request.GET.get('version_id', '').strip()

    if request.method == 'POST':
        version_id = request.POST.get('version_id', '').strip()
        version = StandardVersion.objects.filter(pk=version_id).first() if version_id.isdigit() else None
        track = version.track if version else request.POST.get('track', '').strip()
        code = request.POST.get('code', '').strip().upper()
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        weight = _parse_decimal(request.POST.get('weight_percentage'), Decimal('10.00'))
        order = _parse_int(request.POST.get('order'), 1)

        if not version:
            messages.error(request, "يجب ربط المعيار الرئيسي بإصدار معايير محدد.")
            return render(request, 'standards/category_form.html', {
                'versions': versions,
                'track_choices': AccreditationTrackType.choices,
                'preselected_version_id': preselected_version_id,
            })

        if version.is_effectively_locked:
            return HttpResponseForbidden(
                "حظر حماية النزاهة: هذا الإصدار مقفول أو مرتبط بطلبات قائمة؛ يرجى استنساخه إلى إصدار مسودة جديد لإضافة معايير."
            )

        if not code or not title:
            messages.error(request, "رمز المعيار وعنوانه حقول مطلوبة.")
            return render(request, 'standards/category_form.html', {
                'versions': versions,
                'track_choices': AccreditationTrackType.choices,
                'preselected_version_id': str(version.pk),
            })

        if weight <= Decimal('0.00') or weight > Decimal('100.00'):
            messages.error(request, "الوزن النسبي يجب أن يكون أكبر من 0 وأقل من أو يساوي 100%.")
            return render(request, 'standards/category_form.html', {
                'versions': versions,
                'track_choices': AccreditationTrackType.choices,
                'preselected_version_id': str(version.pk),
            })

        if StandardCategory.objects.filter(version=version, code=code).exists():
            messages.error(request, f"المعيار برمز ({code}) مسجل مسبقاً في هذا الإصدار.")
            return render(request, 'standards/category_form.html', {
                'versions': versions,
                'track_choices': AccreditationTrackType.choices,
                'preselected_version_id': str(version.pk),
            })

        if version.total_weight + weight > Decimal('100.00'):
            messages.error(
                request,
                f"تجاوز الحد الأقصى للأوزان: المجموع الحالي للإصدار ({version.total_weight}%) + الوزن الجديد ({weight}%) "
                f"= ({version.total_weight + weight}%) ويتجاوز 100.00%!"
            )
            return render(request, 'standards/category_form.html', {
                'versions': versions,
                'track_choices': AccreditationTrackType.choices,
                'preselected_version_id': str(version.pk),
            })

        category = StandardCategory.objects.create(
            track=track,
            version=version,
            code=code,
            title=title,
            description=description,
            weight_percentage=weight,
            order=order,
        )

        record_audit_log(
            user=request.user,
            action='STANDARD_CATEGORY_CREATED',
            target_model='StandardCategory',
            target_id=category.pk,
            details=f"إنشاء معيار رئيسي جديد ({category.code}: {category.title}) في الإصدار ({version.title} v{version.version_number})",
            request=request,
        )

        messages.success(request, f"تم إنشاء المعيار ({category.code}: {category.title}) بنجاح. مجموع أوزان الإصدار الآن: {version.total_weight}%.")
        return redirect(f"/standards/manage/?version_id={version.pk}")

    return render(request, 'standards/category_form.html', {
        'versions': versions,
        'track_choices': AccreditationTrackType.choices,
        'preselected_version_id': preselected_version_id,
    })


@login_required
def category_edit(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل المعايير.")

    category = get_object_or_404(StandardCategory.objects.select_related('version'), pk=pk)
    if category.version and category.version.is_effectively_locked:
        return HttpResponseForbidden(
            "حظر حماية النزاهة: لا يمكن تعديل معيار داخل إصدار مقفول أو مرتبط بطلبات قائمة؛ يرجى استنساخ الإصدار إلى مسودة جديدة."
        )

    versions = StandardVersion.objects.all()

    if request.method == 'POST':
        new_title = request.POST.get('title', '').strip()
        new_weight = _parse_decimal(request.POST.get('weight_percentage'), category.weight_percentage)
        new_order = _parse_int(request.POST.get('order'), category.order)
        new_active = 'is_active' in request.POST

        if not new_title or new_weight <= Decimal('0.00') or new_weight > Decimal('100.00'):
            messages.error(request, "يرجى التحقق من عنوان المعيار وأن الوزن النسبي بين 0.5 و100%.")
            return redirect('standards:category_edit', pk=category.pk)

        if category.version and new_active:
            other_weight = sum(
                (c.weight_percentage for c in category.version.categories.filter(is_active=True).exclude(pk=category.pk)),
                Decimal('0.00'),
            )
            if other_weight + new_weight > Decimal('100.00'):
                messages.error(
                    request,
                    f"تجاوز الحد الأقصى للأوزان: مجموع بقية المعايير ({other_weight}%) + الوزن الجديد ({new_weight}%) "
                    f"= ({other_weight + new_weight}%) ويتجاوز 100.00%!"
                )
                return redirect('standards:category_edit', pk=category.pk)

        category.title = new_title
        category.description = request.POST.get('description', '').strip()
        category.weight_percentage = new_weight
        category.order = new_order
        category.is_active = new_active
        category.save()

        record_audit_log(
            user=request.user,
            action='STANDARD_CATEGORY_UPDATED',
            target_model='StandardCategory',
            target_id=category.pk,
            details=f"تحديث بيانات المعيار ({category.code}: {category.title}) بوزن ({category.weight_percentage}%)",
            request=request,
        )

        messages.success(request, f"تم تحديث بيانات المعيار ({category.code}) بنجاح.")
        return redirect(f"/standards/manage/?version_id={category.version_id or ''}")

    return render(request, 'standards/category_form.html', {
        'category': category,
        'versions': versions,
        'track_choices': AccreditationTrackType.choices,
    })


@login_required
@require_POST
def category_delete(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بحذف المعايير.")

    category = get_object_or_404(StandardCategory.objects.select_related('version'), pk=pk)
    if category.version and category.version.is_effectively_locked:
        return HttpResponseForbidden("لا يمكن حذف معيار داخل إصدار مقفول أو مرتبط بطلبات قائمة.")

    # Refuse deletion if any indicator is linked to submitted evidences or assessments
    for ind in category.indicators.all():
        if ind.evidences.exists() or ind.criterion_assessments.exists():
            return HttpResponseForbidden(
                f"لا يمكن حذف المعيار ({category.code}) لأن المؤشر ({ind.code}) مرتبط بشواهد أو تقييمات قائمة؛ يمكنك تعطيله فقط."
            )

    ver_id = category.version_id or ''
    code_label = f"{category.code}: {category.title}"
    category.delete()
    record_audit_log(
        user=request.user,
        action='STANDARD_CATEGORY_DELETED',
        target_model='StandardCategory',
        target_id=pk,
        details=f"حذف المعيار الرئيسي ({code_label}) من مسودة الإصدار.",
        request=request,
    )
    messages.success(request, f"تم حذف المعيار ({code_label}) بنجاح.")
    return redirect(f"/standards/manage/?version_id={ver_id}")


@login_required
def indicator_create(request, category_pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بإضافة مؤشرات.")

    category = get_object_or_404(StandardCategory.objects.select_related('version'), pk=category_pk)
    if category.version and category.version.is_effectively_locked:
        return HttpResponseForbidden("حظر حماية النزاهة: لا يمكن إضافة مؤشرات داخل إصدار مقفول أو مرتبط بطلبات قائمة.")

    if request.method == 'POST':
        code = request.POST.get('code', '').strip().upper()
        title = request.POST.get('title', '').strip()
        explanation = request.POST.get('explanation', '').strip()
        suggested_evidences = request.POST.get('suggested_evidences', '').strip()
        is_core = 'is_core_standard' in request.POST
        order = _parse_int(request.POST.get('order'), category.indicators.count() + 1)

        if not code or not title:
            messages.error(request, "رمز المؤشر وعنوانه حقول مطلوبة.")
            return render(request, 'standards/indicator_form.html', {'category': category})

        if StandardIndicator.objects.filter(category=category, code=code).exists():
            messages.error(request, f"المؤشر برمز ({code}) مسجل مسبقاً في هذا المعيار.")
            return render(request, 'standards/indicator_form.html', {'category': category})

        indicator = StandardIndicator.objects.create(
            category=category,
            code=code,
            title=title,
            explanation=explanation,
            suggested_evidences=suggested_evidences,
            is_core_standard=is_core,
            order=order,
        )

        record_audit_log(
            user=request.user,
            action='STANDARD_INDICATOR_CREATED',
            target_model='StandardIndicator',
            target_id=indicator.pk,
            details=f"إضافة مؤشر فرعي جديد ({indicator.code}: {indicator.title}) للمعيار ({category.code})",
            request=request,
        )

        messages.success(request, f"تمت إضافة المؤشر ({indicator.code}) بنجاح.")
        return redirect(f"/standards/manage/?version_id={category.version_id or ''}")

    next_order = category.indicators.count() + 1
    default_code = f"{category.code.replace('STD', 'IND')}.{next_order}"
    return render(request, 'standards/indicator_form.html', {
        'category': category,
        'default_code': default_code,
        'next_order': next_order,
    })


@login_required
def indicator_edit(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل المؤشرات.")

    indicator = get_object_or_404(StandardIndicator.objects.select_related('category__version'), pk=pk)
    if indicator.category.version and indicator.category.version.is_effectively_locked:
        return HttpResponseForbidden("حظر حماية النزاهة: لا يمكن تعديل مؤشر داخل إصدار مقفول أو مرتبط بطلبات قائمة.")

    if request.method == 'POST':
        indicator.title = request.POST.get('title', '').strip()
        indicator.explanation = request.POST.get('explanation', '').strip()
        indicator.suggested_evidences = request.POST.get('suggested_evidences', '').strip()
        indicator.is_core_standard = 'is_core_standard' in request.POST
        indicator.order = _parse_int(request.POST.get('order'), indicator.order)
        indicator.save()

        record_audit_log(
            user=request.user,
            action='STANDARD_INDICATOR_UPDATED',
            target_model='StandardIndicator',
            target_id=indicator.pk,
            details=f"تحديث بيانات المؤشر ({indicator.code})",
            request=request,
        )

        messages.success(request, f"تم تحديث بيانات المؤشر ({indicator.code}) بنجاح.")
        return redirect(f"/standards/manage/?version_id={indicator.category.version_id or ''}")

    return render(request, 'standards/indicator_form.html', {
        'indicator': indicator,
        'category': indicator.category,
    })


@login_required
@require_POST
def indicator_delete(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بحذف المؤشرات.")

    indicator = get_object_or_404(StandardIndicator.objects.select_related('category__version'), pk=pk)
    if indicator.category.version and indicator.category.version.is_effectively_locked:
        return HttpResponseForbidden("لا يمكن حذف مؤشر داخل إصدار مقفول أو مرتبط بطلبات قائمة.")
    if indicator.evidences.exists() or indicator.criterion_assessments.exists():
        return HttpResponseForbidden("لا يمكن حذف هذا المؤشر لوجود شواهد أو تقييمات مرتبطة به.")

    ver_id = indicator.category.version_id or ''
    code_label = indicator.code
    indicator.delete()
    record_audit_log(
        user=request.user,
        action='STANDARD_INDICATOR_DELETED',
        target_model='StandardIndicator',
        target_id=pk,
        details=f"حذف المؤشر الفرعي ({code_label}).",
        request=request,
    )
    messages.success(request, f"تم حذف المؤشر ({code_label}) بنجاح.")
    return redirect(f"/standards/manage/?version_id={ver_id}")


# ==============================================================================
# OPENING READINESS STANDARDS & INDICATORS MANAGEMENT (UNIFIED IN /standards/manage/)
# ==============================================================================

@login_required
def opening_standard_edit(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل معايير جاهزية الافتتاح.")

    ostd = get_object_or_404(OpeningReadinessStandard, pk=pk)
    policies = CouncilPolicy.objects.order_by('-id')[:40]

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        if not title:
            messages.error(request, "عنوان معيار الافتتاح مطلوب.")
            return redirect('standards:opening_standard_edit', pk=ostd.pk)

        ostd.title = title
        ostd.description = request.POST.get('description', '').strip()
        ostd.order = _parse_int(request.POST.get('order'), ostd.order)
        ostd.is_active = 'is_active' in request.POST
        pol_id = request.POST.get('governing_policy_id', '').strip()
        ostd.governing_policy = CouncilPolicy.objects.filter(pk=pol_id).first() if pol_id.isdigit() else None
        ostd.save()

        record_audit_log(
            user=request.user,
            action='OPENING_STANDARD_UPDATED',
            target_model='OpeningReadinessStandard',
            target_id=ostd.pk,
            details=f"تحديث معيار جاهزية الافتتاح ({ostd.code}: {ostd.title})",
            request=request,
        )
        messages.success(request, f"تم تحديث معيار جاهزية الافتتاح ({ostd.code}) بنجاح.")
        return redirect('/standards/manage/?section=opening')

    return render(request, 'standards/opening_standard_form.html', {
        'ostd': ostd,
        'policies': policies,
    })


@login_required
def opening_indicator_create(request):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بإضافة مؤشرات جاهزية الافتتاح.")

    ensure_opening_standards_seeded()
    standards = OpeningReadinessStandard.objects.order_by('order', 'code')
    pre_std_id = request.GET.get('standard_id', '').strip()

    if request.method == 'POST':
        std_id = request.POST.get('standard_id', '').strip()
        ostd = get_object_or_404(OpeningReadinessStandard, pk=std_id)
        code = request.POST.get('code', '').strip().upper()
        title = request.POST.get('title', '').strip()
        entity_scope = request.POST.get('entity_scope', OpeningReadinessIndicator.EntityScope.ALL_CORE).strip()
        academic_sector = request.POST.get('academic_sector', AcademicSector.GENERAL).strip()
        suggested_evidences = request.POST.get('suggested_evidences', '').strip()
        is_mandatory = 'is_mandatory' in request.POST
        order = _parse_int(request.POST.get('order'), ostd.indicators.count() + 1)

        if not code or not title:
            messages.error(request, "رمز المؤشر ونصه حقول مطلوبة.")
            return redirect('standards:opening_indicator_create')

        if OpeningReadinessIndicator.objects.filter(code=code).exists():
            messages.error(request, f"يوجد مؤشر افتتاح مسجل مسبقاً بنفس الرمز ({code}).")
            return redirect('standards:opening_indicator_create')

        if entity_scope not in dict(OpeningReadinessIndicator.EntityScope.choices):
            entity_scope = OpeningReadinessIndicator.EntityScope.ALL_CORE
        if academic_sector not in dict(AcademicSector.choices):
            academic_sector = AcademicSector.GENERAL

        ind = OpeningReadinessIndicator.objects.create(
            standard=ostd,
            code=code,
            title=title,
            entity_scope=entity_scope,
            academic_sector=academic_sector,
            suggested_evidences=suggested_evidences,
            is_mandatory=is_mandatory,
            is_active=True,
            order=order,
        )
        record_audit_log(
            user=request.user,
            action='OPENING_INDICATOR_CREATED',
            target_model='OpeningReadinessIndicator',
            target_id=ind.pk,
            details=f"إضافة مؤشر جاهزية افتتاح جديد ({ind.code}) في معيار ({ostd.code}) لقطاع ({ind.get_academic_sector_display()}).",
            request=request,
        )
        messages.success(request, f"تمت إضافة مؤشر جاهزية الافتتاح ({ind.code}) بنجاح.")
        return redirect('/standards/manage/?section=opening')

    return render(request, 'standards/opening_indicator_form.html', {
        'standards': standards,
        'pre_std_id': pre_std_id,
        'scope_choices': OpeningReadinessIndicator.EntityScope.choices,
        'sector_choices': AcademicSector.choices,
    })


@login_required
def opening_indicator_edit(request, pk):
    if not _can_author_standards(request.user):
        return HttpResponseForbidden("غير مصرح لك بتعديل مؤشرات جاهزية الافتتاح.")

    ind = get_object_or_404(OpeningReadinessIndicator.objects.select_related('standard'), pk=pk)
    standards = OpeningReadinessStandard.objects.order_by('order', 'code')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        if not title:
            messages.error(request, "نص المؤشر مطلوب.")
            return redirect('standards:opening_indicator_edit', pk=ind.pk)

        std_id = request.POST.get('standard_id', '').strip()
        if std_id.isdigit():
            ostd = OpeningReadinessStandard.objects.filter(pk=int(std_id)).first()
            if ostd:
                ind.standard = ostd

        entity_scope = request.POST.get('entity_scope', ind.entity_scope).strip()
        academic_sector = request.POST.get('academic_sector', ind.academic_sector).strip()
        if entity_scope in dict(OpeningReadinessIndicator.EntityScope.choices):
            ind.entity_scope = entity_scope
        if academic_sector in dict(AcademicSector.choices):
            ind.academic_sector = academic_sector

        ind.title = title
        ind.suggested_evidences = request.POST.get('suggested_evidences', '').strip()
        ind.is_mandatory = 'is_mandatory' in request.POST
        ind.is_active = 'is_active' in request.POST
        ind.order = _parse_int(request.POST.get('order'), ind.order)
        ind.save()

        record_audit_log(
            user=request.user,
            action='OPENING_INDICATOR_UPDATED',
            target_model='OpeningReadinessIndicator',
            target_id=ind.pk,
            details=f"تحديث مؤشر جاهزية الافتتاح ({ind.code}).",
            request=request,
        )
        messages.success(request, f"تم تحديث مؤشر جاهزية الافتتاح ({ind.code}) بنجاح.")
        return redirect('/standards/manage/?section=opening')

    return render(request, 'standards/opening_indicator_form.html', {
        'ind': ind,
        'standards': standards,
        'scope_choices': OpeningReadinessIndicator.EntityScope.choices,
        'sector_choices': AcademicSector.choices,
    })
