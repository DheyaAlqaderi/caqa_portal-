"""
Dedicated Independent University & Staff Management Hub (إدارة الجامعة والموظفين والكليات والبرامج)
+ College Dean Empowered Management Views (إدارة الكلية وتعيين مسؤول جودة الكلية)
================================================================================================
Strict Multi-Tenant & Role-Based Access Control:
  1. University President (UNIVERSITY_PRESIDENT — own institution ONLY):
     - Dedicated 4-tab section (/institutions/university-management/):
       * Tab 1 (profile): Update University profile & organizational structure type.
       * Tab 2 (colleges): Create colleges (gated by Final License), edit colleges, appoint/replace
         College Dean & College Quality Officer (at creation OR afterwards) from UNASSIGNED users,
         registered COLLEGE_DEAN/COLLEGE_QUALITY_OFFICER users, OR create & activate new accounts.
       * Tab 3 (academics): Create & edit Departments and Academic Programs across own colleges.
       * Tab 4 (staff): View all university staff + assignable pool (UNASSIGNED / unassigned Dean & QO),
         appoint/reassign/detach roles within university scope ONLY, or create new university staff accounts.
  2. College Dean (COLLEGE_DEAN — own college ONLY):
     - Edit own college details (email, phone, establishment_year, name).
     - Add & edit Departments and Academic Programs of own college.
     - Appoint / replace own college's Quality Officer (COLLEGE_QUALITY_OFFICER) from UNASSIGNED or
       registered COLLEGE_QUALITY_OFFICER users OR create & activate a new account.
     - Strictly blocked (403) from touching other colleges, appointing Deans, or touching sovereign users.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User, record_audit_log, send_notification
from .license_vault_views import get_scoped_licenses_queryset
from .models import AcademicProgram, College, Department, Institution
from .views import (
    SOVEREIGN_NON_ASSIGNABLE_ROLES,
    _detach_previous_college_slot_occupant,
    _get_assignable_users_for_institution,
    _resolve_or_create_college_leader,
    is_licensing_authorized,
)


UNIVERSITY_MANAGEABLE_STAFF_ROLES = {
    User.Roles.INSTITUTION_OFFICER,
    User.Roles.COLLEGE_DEAN,
    User.Roles.COLLEGE_QUALITY_OFFICER,
    User.Roles.UNASSIGNED,
}


def _safe_redirect_back(request, default_url):
    nxt = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if nxt.startswith('/') and not nxt.startswith('//'):
        return redirect(nxt)
    return redirect(default_url)


def _is_president_of_inst(user, institution):
    if not (user and user.is_authenticated):
        return False
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True
    return user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id == institution.id


def _is_dean_of_college(user, college):
    if not (user and user.is_authenticated):
        return False
    return (
        user.role == User.Roles.COLLEGE_DEAN
        and user.institution_id == college.institution_id
        and (user.college_id == college.id or college.dean_user_id == user.id)
    )


def _is_qo_of_college(user, college):
    if not (user and user.is_authenticated):
        return False
    return (
        user.role == User.Roles.COLLEGE_QUALITY_OFFICER
        and user.institution_id == college.institution_id
        and (user.college_id == college.id or college.quality_officer_user_id == user.id)
    )


# ==============================================================================
# 1. INDEPENDENT UNIVERSITY & STAFF MANAGEMENT HUB (UNIVERSITY_PRESIDENT)
# ==============================================================================

@login_required
def university_management_hub(request):
    """
    Independent dedicated portal section for University President (and Admin/Superuser) to manage:
      1. University Profile & Structure
      2. Colleges & Leadership (Dean / Quality Officer appointment at creation or anytime)
      3. Departments & Academic Programs
      4. University Staff & Users (including UNASSIGNED & registered Dean/QO pool)
    """
    user = request.user
    if not (user.is_superuser or user.role in [User.Roles.UNIVERSITY_PRESIDENT, User.Roles.ADMIN]):
        return HttpResponseForbidden(
            "غير مصرح لك: القسم المستقل لإدارة الجامعة والموظفين والكليات مخصص حصراً لرئيس الجامعة."
        )

    all_institutions = Institution.objects.all().order_by('name')
    if user.is_superuser or user.role == User.Roles.ADMIN:
        inst_id = request.GET.get('institution_id', '').strip()
        if inst_id.isdigit():
            institution = get_object_or_404(Institution, pk=int(inst_id))
        elif user.institution_id:
            institution = user.institution
        else:
            institution = all_institutions.first()
    else:
        if not user.institution_id:
            return HttpResponseForbidden("حساب رئيس الجامعة غير مرتبط بمؤسسة تعليمية حتى الآن.")
        institution = user.institution

    if not institution:
        messages.warning(request, "لا توجد مؤسسة تعليمية مسجلة في النظام.")
        return redirect('core_dashboard')

    active_tab = request.GET.get('tab', 'colleges').strip()
    if active_tab not in ('profile', 'colleges', 'academics', 'staff'):
        active_tab = 'colleges'

    colleges = College.objects.filter(institution=institution).select_related(
        'dean_user', 'quality_officer_user', 'linked_license'
    ).prefetch_related('departments', 'programs__department').order_by('name')

    departments = Department.objects.filter(college__institution=institution).select_related('college').order_by('college__name', 'name')
    programs = AcademicProgram.objects.filter(college__institution=institution).select_related('college', 'department').order_by('college__name', 'name')

    # Current staff linked to THIS institution
    university_staff = User.objects.filter(
        institution=institution,
        is_superuser=False,
    ).exclude(
        role__in=(SOVEREIGN_NON_ASSIGNABLE_ROLES - {User.Roles.UNIVERSITY_PRESIDENT})
    ).select_related('college').order_by('role', 'first_name', 'username')

    # Assignable candidate pool: UNASSIGNED (no institution or this inst) + registered DEAN/QO (no inst or this inst)
    assignable_candidates = _get_assignable_users_for_institution(
        institution, exclude_user_id=user.pk
    )

    # Also separate pool of users who are NOT yet assigned to a college (for quick highlighting)
    unassigned_pool = assignable_candidates.filter(
        Q(role=User.Roles.UNASSIGNED) | Q(college__isnull=True)
    )

    usable_final_licenses = get_scoped_licenses_queryset(user, institution=institution, only_usable_final=True)

    stats = {
        'colleges_count': colleges.count(),
        'departments_count': departments.count(),
        'programs_count': programs.count(),
        'staff_count': university_staff.count(),
        'unassigned_candidates_count': unassigned_pool.count(),
        'colleges_missing_dean': colleges.filter(dean_user__isnull=True).count(),
        'colleges_missing_qo': colleges.filter(quality_officer_user__isnull=True).count(),
    }

    return render(request, 'institutions/university_management.html', {
        'institution': institution,
        'all_institutions': all_institutions if (user.is_superuser or user.role == User.Roles.ADMIN) else [],
        'active_tab': active_tab,
        'colleges': colleges,
        'departments': departments,
        'programs': programs,
        'university_staff': university_staff,
        'assignable_candidates': assignable_candidates,
        'unassigned_pool': unassigned_pool,
        'usable_final_licenses': usable_final_licenses,
        'stats': stats,
        'structure_types': Institution.StructureType.choices,
        'degree_levels': AcademicProgram.DegreeLevel.choices,
        'study_systems': AcademicProgram.StudySystem.choices,
        'staff_role_choices': [
            (User.Roles.COLLEGE_DEAN, 'عميد كلية'),
            (User.Roles.COLLEGE_QUALITY_OFFICER, 'مسؤول وحدة ضمان الجودة بالكلية'),
            (User.Roles.INSTITUTION_OFFICER, 'عميد / مسؤول مركز الجودة بالجامعة'),
            (User.Roles.UNASSIGNED, 'مستخدم قيد التوصيف والتعيين (فك التعيين)'),
        ],
    })


@login_required
def university_update_info(request, inst_pk):
    """Allows University President (own institution) to update University profile details & structure."""
    institution = get_object_or_404(Institution, pk=inst_pk)
    if not _is_president_of_inst(request.user, institution):
        return HttpResponseForbidden("غير مصرح لك: تعديل بيانات الجامعة مخصص حصراً لرئيس الجامعة.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, "اسم المؤسسة التعليمية حقل إلزامي.")
            return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=profile')

        institution.name = name
        institution.name_en = request.POST.get('name_en', institution.name_en).strip()
        institution.decree_number = request.POST.get('decree_number', institution.decree_number).strip()
        year_str = request.POST.get('establishment_year', '').strip()
        if year_str.isdigit():
            institution.establishment_year = int(year_str)
        institution.governorate = request.POST.get('governorate', institution.governorate).strip() or institution.governorate
        institution.city = request.POST.get('city', institution.city).strip()
        institution.address = request.POST.get('address', institution.address).strip()
        institution.website = request.POST.get('website', institution.website).strip()
        official_email = request.POST.get('official_email', '').strip()
        if official_email:
            institution.official_email = official_email
        official_phone = request.POST.get('official_phone', '').strip()
        if official_phone:
            institution.official_phone = official_phone
        institution.president_name = request.POST.get('president_name', institution.president_name).strip() or institution.president_name
        institution.quality_center_dean = request.POST.get('quality_center_dean', institution.quality_center_dean).strip()

        new_struct = request.POST.get('structure_type', '').strip()
        if new_struct in dict(Institution.StructureType.choices):
            institution.structure_type = new_struct

        institution.save()
        record_audit_log(
            user=request.user,
            action='INSTITUTION_PROFILE_UPDATED_BY_PRESIDENT',
            target_model='Institution',
            target_id=institution.pk,
            details=f"تحديث بيانات المؤسسة التعليمية ({institution.name}) بواسطة رئيس الجامعة.",
            request=request,
        )
        messages.success(request, f"تم تحديث بيانات جامعة ({institution.name}) بنجاح.")

    return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=profile')


@login_required
def university_staff_assign(request, inst_pk):
    """
    Allows University President (own institution ONLY) to appoint, reassign, or detach a system user
    within university scope (COLLEGE_DEAN, COLLEGE_QUALITY_OFFICER, INSTITUTION_OFFICER, or UNASSIGNED).
    Strictly blocks touching sovereign roles, reviewers, other universities' users, or self!
    """
    institution = get_object_or_404(Institution, pk=inst_pk)
    if not _is_president_of_inst(request.user, institution):
        return HttpResponseForbidden("غير مصرح لك: إدارة وتعيين موظفي الجامعة مخصصة حصراً لرئيس الجامعة.")

    if request.method == 'POST':
        target_uid = request.POST.get('user_id', '').strip()
        new_role = request.POST.get('new_role', '').strip()
        college_id = request.POST.get('college_id', '').strip()

        if not target_uid.isdigit() or new_role not in UNIVERSITY_MANAGEABLE_STAFF_ROLES:
            messages.error(request, "بيانات التعيين أو الدور المختار غير صالحة ضمن نطاق الجامعة.")
            return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')

        target_user = get_object_or_404(User, pk=int(target_uid))

        # Ironclad multi-tenant & sovereign protection
        if target_user.pk == request.user.pk:
            return HttpResponseForbidden("لا يمكنك تعديل دور حسابك الشخصي كرئيس للجامعة.")
        if target_user.is_superuser or target_user.role in SOVEREIGN_NON_ASSIGNABLE_ROLES:
            return HttpResponseForbidden("حظر أمني: لا يمكن لرئيس الجامعة تعيين أو تعديل حساب يحمل دوراً سيادياً أو إشرافياً أو محكّماً.")
        if target_user.institution_id and target_user.institution_id != institution.id:
            return HttpResponseForbidden("حظر عزل مؤسسي: لا يمكنك تعيين أو تعديل مستخدم يتبع جامعة أخرى.")

        target_col = None
        if new_role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            if not college_id.isdigit():
                messages.error(request, "يجب اختيار الكلية عند تعيين عميد كلية أو مسؤول جودة كلية.")
                return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')
            target_col = College.objects.filter(pk=int(college_id), institution=institution).first()
            if not target_col:
                return HttpResponseForbidden("الكلية المختارة لا تتبع هذه الجامعة.")

        with transaction.atomic():
            # Cleanly detach target_user from any old college pointers
            College.objects.filter(dean_user=target_user).update(dean_user=None)
            College.objects.filter(quality_officer_user=target_user).update(quality_officer_user=None)

            if target_col:
                _detach_previous_college_slot_occupant(target_col, new_role, target_user.pk)

            target_user.role = new_role
            target_user.institution = institution
            target_user.college = target_col
            if target_user.approval_status != User.ApprovalStatus.APPROVED:
                target_user.approval_status = User.ApprovalStatus.APPROVED
                target_user.approved_by = request.user
                target_user.approved_at = timezone.now()
            target_user.is_active = True
            target_user.save()

            if target_col and new_role == User.Roles.COLLEGE_DEAN:
                target_col.dean_user = target_user
                target_col.dean_name = target_user.get_full_name() or target_user.username
                target_col.save(update_fields=['dean_user', 'dean_name'])
            elif target_col and new_role == User.Roles.COLLEGE_QUALITY_OFFICER:
                target_col.quality_officer_user = target_user
                target_col.save(update_fields=['quality_officer_user'])
            elif new_role == User.Roles.INSTITUTION_OFFICER:
                institution.quality_center_dean = target_user.get_full_name() or target_user.username
                institution.save(update_fields=['quality_center_dean'])

            record_audit_log(
                user=request.user,
                action='UNIVERSITY_STAFF_ROLE_ASSIGNED_BY_PRESIDENT',
                target_model='User',
                target_id=target_user.pk,
                details=(
                    f"تعيين المستخدم (@{target_user.username}) بدور ({target_user.get_role_display()}) "
                    f"في جامعة ({institution.name})" + (f" — كلية ({target_col.name})" if target_col else "")
                ),
                request=request,
            )
            send_notification(
                user=target_user,
                title=f"تحديث تعيينك الوظيفي في جامعة ({institution.name})",
                message=(
                    f"تم تعيينك بصفة ({target_user.get_role_display()}) في جامعة ({institution.name})"
                    + (f" — كلية ({target_col.name})." if target_col else ".")
                ),
                url="/",
            )
            admins = User.objects.filter(Q(is_superuser=True) | Q(role=User.Roles.ADMIN), is_active=True).distinct()
            for adm in admins:
                send_notification(
                    user=adm,
                    title=f"إشعار تدقيق: تعيين موظف جامعي بواسطة رئيس جامعة ({institution.name})",
                    message=(
                        f"عيّن رئيس جامعة ({institution.name}) المستخدم (@{target_user.username}) "
                        f"بدور ({target_user.get_role_display()})" + (f" لكلية ({target_col.name})." if target_col else ".")
                    ),
                    url="/accounts/admin/users/",
                )

        messages.success(
            request,
            f"تم بنجاح تعيين ({target_user.get_full_name() or target_user.username}) بدور ({target_user.get_role_display()})."
        )

    return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')


@login_required
def university_staff_create(request, inst_pk):
    """
    Allows University President (own institution ONLY) to create & immediately activate a new
    university staff account (strictly limited to UNIVERSITY_MANAGEABLE_STAFF_ROLES), notifying System Admins.
    """
    institution = get_object_or_404(Institution, pk=inst_pk)
    if not _is_president_of_inst(request.user, institution):
        return HttpResponseForbidden("غير مصرح لك: إنشاء حسابات موظفي الجامعة مخصص حصراً لرئيس الجامعة.")

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        full_name = request.POST.get('full_name', '').strip()
        email = request.POST.get('email', '').strip()
        password = request.POST.get('password', '').strip()
        phone = request.POST.get('phone', '').strip()
        academic_title = request.POST.get('academic_title', '').strip()
        role = request.POST.get('role', User.Roles.UNASSIGNED).strip()
        college_id = request.POST.get('college_id', '').strip()

        if role not in UNIVERSITY_MANAGEABLE_STAFF_ROLES:
            return HttpResponseForbidden("غير مصرح لك بإنشاء حساب بهذا الدور خارج نطاق موظفي الجامعة.")
        if not username or not full_name or not email or len(password) < 8:
            messages.error(request, "يرجى إدخال اسم المستخدم والاسم الكامل والبريد وكلمة مرور (8 خانات على الأقل).")
            return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')
        if User.objects.filter(username=username).exists():
            messages.error(request, f"اسم المستخدم ({username}) مسجل مسبقاً.")
            return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')
        if User.objects.filter(email__iexact=email).exists():
            messages.error(request, f"البريد الإلكتروني ({email}) مسجل مسبقاً.")
            return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')

        target_col = None
        if role in [User.Roles.COLLEGE_DEAN, User.Roles.COLLEGE_QUALITY_OFFICER]:
            if college_id.isdigit():
                target_col = College.objects.filter(pk=int(college_id), institution=institution).first()
                if not target_col:
                    return HttpResponseForbidden("الكلية المختارة لا تتبع هذه الجامعة.")

        parts = full_name.split(' ', 1)
        with transaction.atomic():
            new_user = User.objects.create_user(
                username=username,
                email=email,
                password=password,
                first_name=parts[0],
                last_name=parts[1] if len(parts) > 1 else '',
                phone=phone,
                academic_title=academic_title,
                role=role,
                institution=institution,
                college=target_col,
                approval_status=User.ApprovalStatus.APPROVED,
                approved_by=request.user,
                approved_at=timezone.now(),
                is_active=True,
            )
            if target_col:
                _detach_previous_college_slot_occupant(target_col, role, new_user.pk)
                if role == User.Roles.COLLEGE_DEAN:
                    target_col.dean_user = new_user
                    target_col.dean_name = new_user.get_full_name() or new_user.username
                    target_col.save(update_fields=['dean_user', 'dean_name'])
                elif role == User.Roles.COLLEGE_QUALITY_OFFICER:
                    target_col.quality_officer_user = new_user
                    target_col.save(update_fields=['quality_officer_user'])

            record_audit_log(
                user=request.user,
                action='UNIVERSITY_STAFF_CREATED_BY_PRESIDENT',
                target_model='User',
                target_id=new_user.pk,
                details=f"إنشاء حساب موظف جامعي (@{new_user.username}) بدور ({new_user.get_role_display()}) بجامعة ({institution.name}).",
                request=request,
            )
            admins = User.objects.filter(Q(is_superuser=True) | Q(role=User.Roles.ADMIN), is_active=True).distinct()
            for adm in admins:
                send_notification(
                    user=adm,
                    title=f"إشعار تدقيق: إنشاء حساب موظف جديد بجامعة ({institution.name})",
                    message=f"أنشأ رئيس جامعة ({institution.name}) حساب (@{new_user.username}) بدور ({new_user.get_role_display()}).",
                    url="/accounts/admin/users/",
                )

        messages.success(request, f"تم إنشاء وتفعيل حساب (@{new_user.username}) بدور ({new_user.get_role_display()}) بنجاح.")

    return _safe_redirect_back(request, reverse('institutions:university_management') + '?tab=staff')


# ==============================================================================
# 2. COLLEGE, DEPARTMENT & PROGRAM UPDATE + DEAN QUALITY OFFICER APPOINTMENT
# ==============================================================================

@login_required
def college_update(request, college_pk):
    """
    Allows University President (own institution), College Dean (OWN college ONLY),
    or Licensing Authorized Admin to update College details.
    """
    college = get_object_or_404(College.objects.select_related('institution'), pk=college_pk)
    institution = college.institution

    authorized = (
        is_licensing_authorized(request.user)
        or _is_president_of_inst(request.user, institution)
        or _is_dean_of_college(request.user, college)
    )
    if not authorized:
        return HttpResponseForbidden(
            "غير مصرح لك: تعديل بيانات الكلية مخصص لرئيس الجامعة أو عميد هذه الكلية فقط."
        )

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, "اسم الكلية حقل إلزامي.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')
        if College.objects.filter(institution=institution, name=name).exclude(pk=college.pk).exists():
            messages.error(request, f"يوجد كلية أخرى بنفس الاسم ({name}) في هذه الجامعة.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')

        college.name = name
        college.email = request.POST.get('email', college.email).strip()
        college.phone = request.POST.get('phone', college.phone).strip()
        year_str = request.POST.get('establishment_year', '').strip()
        if year_str.isdigit():
            college.establishment_year = int(year_str)
        college.save()

        record_audit_log(
            user=request.user,
            action='COLLEGE_UPDATED',
            target_model='College',
            target_id=college.pk,
            details=f"تحديث بيانات كلية ({college.name}) بجامعة ({institution.name}) بواسطة ({request.user.get_role_display()}).",
            request=request,
        )
        messages.success(request, f"تم تحديث بيانات كلية ({college.name}) بنجاح.")

    return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')


@login_required
def college_dean_assign_quality_officer(request, college_pk):
    """
    Empowers College Dean (STRICTLY for their OWN college) — or University President —
    to appoint or replace the College Quality Officer (COLLEGE_QUALITY_OFFICER) from:
      - Unassigned system users (UNASSIGNED) belonging to no other university, OR
      - Registered COLLEGE_QUALITY_OFFICER users in this institution / unassigned, OR
      - Creating & immediately activating a new COLLEGE_QUALITY_OFFICER account.
    Strictly blocks College Quality Officers, other colleges' Deans, or appointing any role other than QO!
    """
    college = get_object_or_404(College.objects.select_related('institution'), pk=college_pk)
    institution = college.institution

    authorized = (
        _is_dean_of_college(request.user, college)
        or _is_president_of_inst(request.user, institution)
        or is_licensing_authorized(request.user)
    )
    if not authorized:
        return HttpResponseForbidden(
            "غير مصرح لك: تعيين مسؤول وحدة ضمان الجودة بالكلية مخصص حصراً لعميد هذه الكلية أو رئيس الجامعة."
        )

    if request.method == 'POST':
        with transaction.atomic():
            qo_user, qo_err = _resolve_or_create_college_leader(
                request, institution, college, 'qo', User.Roles.COLLEGE_QUALITY_OFFICER, 'مسؤول جودة الكلية'
            )
            if qo_err:
                transaction.set_rollback(True)
                messages.error(request, qo_err)
                return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')
            if not qo_user:
                messages.error(request, "يرجى اختيار مستخدم من القائمة أو إدخال بيانات حساب جديد لمسؤول الجودة.")
                return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')

            college.quality_officer_user = qo_user
            college.save(update_fields=['quality_officer_user'])

            record_audit_log(
                user=request.user,
                action='COLLEGE_QO_ASSIGNED_BY_DEAN',
                target_model='College',
                target_id=college.pk,
                details=(
                    f"تعيين مسؤول وحدة الجودة (@{qo_user.username}) لكلية ({college.name}) "
                    f"بواسطة ({request.user.get_full_name() or request.user.username} — {request.user.get_role_display()})."
                ),
                request=request,
            )
        messages.success(
            request,
            f"تم بنجاح تعيين ({qo_user.get_full_name() or qo_user.username}) بصفة «مسؤول وحدة ضمان الجودة» لكلية ({college.name})."
        )

    return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}')


@login_required
def department_update(request, dept_pk):
    """Allows University President, University Quality Officer, College Dean (own college), or College QO (own college) to edit Department."""
    dept = get_object_or_404(Department.objects.select_related('college__institution'), pk=dept_pk)
    college = dept.college
    institution = college.institution

    authorized = (
        is_licensing_authorized(request.user)
        or _is_president_of_inst(request.user, institution)
        or (request.user.role == User.Roles.INSTITUTION_OFFICER and request.user.institution_id == institution.id)
        or _is_dean_of_college(request.user, college)
        or _is_qo_of_college(request.user, college)
    )
    if not authorized:
        return HttpResponseForbidden("غير مصرح لك بتعديل بيانات هذا القسم الأكاديمي.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, "اسم القسم الأكاديمي إلزامي.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=departments')
        if Department.objects.filter(college=college, name=name).exclude(pk=dept.pk).exists():
            messages.error(request, f"يوجد قسم آخر بنفس الاسم ({name}) في هذه الكلية.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=departments')

        dept.name = name
        dept.head_name = request.POST.get('head_name', dept.head_name).strip()
        year_str = request.POST.get('establishment_year', '').strip()
        if year_str.isdigit():
            dept.establishment_year = int(year_str)
        dept.save()

        record_audit_log(
            user=request.user,
            action='DEPARTMENT_UPDATED',
            target_model='Department',
            target_id=dept.pk,
            details=f"تحديث بيانات قسم ({dept.name}) بكلية ({college.name}).",
            request=request,
        )
        messages.success(request, f"تم تحديث بيانات القسم الأكاديمي ({dept.name}) بنجاح.")

    return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=departments')


@login_required
def program_update(request, prog_pk):
    """Allows University President, University Quality Officer, College Dean (own college), or College QO (own college) to edit Program."""
    prog = get_object_or_404(AcademicProgram.objects.select_related('college__institution', 'department'), pk=prog_pk)
    college = prog.college
    institution = college.institution

    authorized = (
        is_licensing_authorized(request.user)
        or _is_president_of_inst(request.user, institution)
        or (request.user.role == User.Roles.INSTITUTION_OFFICER and request.user.institution_id == institution.id)
        or _is_dean_of_college(request.user, college)
        or _is_qo_of_college(request.user, college)
    )
    if not authorized:
        return HttpResponseForbidden("غير مصرح لك بتعديل بيانات هذا البرنامج الأكاديمي.")

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        if not name:
            messages.error(request, "اسم البرنامج الأكاديمي إلزامي.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=programs')
        if AcademicProgram.objects.filter(college=college, name=name).exclude(pk=prog.pk).exists():
            messages.error(request, f"يوجد برنامج آخر بنفس الاسم ({name}) في هذه الكلية.")
            return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=programs')

        prog.name = name
        prog.code = request.POST.get('code', prog.code).strip()
        deg = request.POST.get('degree_level', prog.degree_level).strip()
        if deg in dict(AcademicProgram.DegreeLevel.choices):
            prog.degree_level = deg
        sys_type = request.POST.get('study_system', prog.study_system).strip()
        if sys_type in dict(AcademicProgram.StudySystem.choices):
            prog.study_system = sys_type
        dept_id = request.POST.get('department_id', '').strip()
        if dept_id.isdigit():
            prog.department = Department.objects.filter(pk=int(dept_id), college=college).first()
        elif 'department_id' in request.POST:
            prog.department = None
        prog.department_head = request.POST.get('department_head', prog.department_head).strip()

        dur_str = request.POST.get('study_duration_years', '').strip()
        if dur_str:
            try:
                prog.study_duration_years = float(dur_str)
            except ValueError:
                pass
        hrs_str = request.POST.get('total_credit_hours', '').strip()
        if hrs_str.isdigit():
            prog.total_credit_hours = int(hrs_str)
        stu_str = request.POST.get('active_students_count', '').strip()
        if stu_str.isdigit():
            prog.active_students_count = int(stu_str)
        grad_str = request.POST.get('graduates_count_last_year', '').strip()
        if grad_str.isdigit():
            prog.graduates_count_last_year = int(grad_str)

        prog.save()
        record_audit_log(
            user=request.user,
            action='PROGRAM_UPDATED',
            target_model='AcademicProgram',
            target_id=prog.pk,
            details=f"تحديث بيانات البرنامج الأكاديمي ({prog.name}) بكلية ({college.name}).",
            request=request,
        )
        messages.success(request, f"تم تحديث بيانات البرنامج الأكاديمي ({prog.name}) بنجاح.")

    return _safe_redirect_back(request, reverse('portal:college_dashboard') + f'?college_id={college.pk}&tab=programs')
