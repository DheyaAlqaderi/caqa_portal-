import csv
import uuid

from django.core.paginator import Paginator
from django.db import models
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.accounts.models import record_audit_log
from apps.accreditation.models import AccreditationApplication, AccreditationTrackType
from apps.decisions.models import AccreditationCertificate, AccreditationDecision, AccreditationPressRelease
from apps.decisions.public_transparency_helpers import (
    compute_certificate_validity,
    compute_license_validity,
    resolve_application_college,
)
from apps.institutions.models import AcademicProgram, College, HigherEducationLicense, Institution


def public_registry_view(request):
    """
    Public National Accreditation Registry, Ministerial Final Licenses Directory,
    and Unified Instant Verification Engine (/registry/).
    Open to the general public, students, parents, employers, and embassies without authentication.
    STRICT PUBLIC SECURITY:
      - NEVER leaks unpublished AccreditationCertificates (is_published_in_registry=False).
      - NEVER leaks DRAFT press releases.
    """
    today = timezone.localdate()
    active_tab = request.GET.get('tab', 'institutions').strip()
    if active_tab not in ('institutions', 'programs', 'verify', 'licenses'):
        active_tab = 'institutions'

    search_q = request.GET.get('q', '').strip()
    inst_type = request.GET.get('inst_type', '').strip()
    governorate = request.GET.get('governorate', '').strip()
    degree_level = request.GET.get('degree_level', '').strip()
    status_filter = request.GET.get('status', '').strip()

    # --- Live National Counters (ONLY Published Registry Certificates & Active Final Licenses) ---
    total_institutions = Institution.objects.count()
    accredited_inst_count = Institution.objects.filter(
        accreditation_applications__council_decision__certificate__status=AccreditationCertificate.CertificateStatus.ACTIVE,
        accreditation_applications__council_decision__certificate__is_published_in_registry=True,
        accreditation_applications__track=AccreditationTrackType.INSTITUTIONAL,
    ).distinct().count()

    accredited_prog_count = AcademicProgram.objects.filter(
        program_applications__council_decision__certificate__status=AccreditationCertificate.CertificateStatus.ACTIVE,
        program_applications__council_decision__certificate__is_published_in_registry=True,
    ).distinct().count()

    active_certs_count = AccreditationCertificate.objects.filter(
        status=AccreditationCertificate.CertificateStatus.ACTIVE,
        is_published_in_registry=True,
    ).count()

    active_final_licenses_count = HigherEducationLicense.objects.filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()

    # Available Governorates for Filter Dropdown
    governorates_list = list(
        Institution.objects.exclude(governorate='')
        .values_list('governorate', flat=True)
        .distinct()
        .order_by('governorate')
    )

    # --------------------------------------------------------------------------
    # Tab 1: Institutions Directory
    # --------------------------------------------------------------------------
    institutions_qs = Institution.objects.prefetch_related(
        'colleges__programs__program_applications__council_decision__certificate',
        'accreditation_applications__council_decision__certificate',
        'higher_ed_licenses',
    ).order_by('name')

    if search_q:
        institutions_qs = institutions_qs.filter(
            models.Q(name__icontains=search_q)
            | models.Q(code__icontains=search_q)
            | models.Q(decree_number__icontains=search_q)
            | models.Q(governorate__icontains=search_q)
        )

    if inst_type:
        institutions_qs = institutions_qs.filter(institution_type=inst_type)

    if governorate:
        institutions_qs = institutions_qs.filter(governorate=governorate)

    # Attach Institutional Accreditation Certificate & Live Validity to each institution
    institutions_list = []
    for inst in institutions_qs:
        inst_cert = None
        for app in inst.accreditation_applications.all():
            if app.track == AccreditationTrackType.INSTITUTIONAL and hasattr(app, 'council_decision'):
                if hasattr(app.council_decision, 'certificate'):
                    c = app.council_decision.certificate
                    if not c.is_published_in_registry:
                        continue
                    if c.status == AccreditationCertificate.CertificateStatus.ACTIVE:
                        inst_cert = c
                        break
                    elif not inst_cert:
                        inst_cert = c

        inst_validity = compute_certificate_validity(inst_cert, today=today) if inst_cert else None
        if status_filter == 'accredited' and (not inst_validity or not inst_validity['is_valid']):
            continue

        colleges_all = list(inst.colleges.all())
        programs_count = 0
        accredited_progs = 0
        for col in colleges_all:
            for prog in col.programs.all():
                programs_count += 1
                for p_app in prog.program_applications.all():
                    if hasattr(p_app, 'council_decision') and hasattr(p_app.council_decision, 'certificate'):
                        pc = p_app.council_decision.certificate
                        if pc.is_published_in_registry and pc.status == AccreditationCertificate.CertificateStatus.ACTIVE and not pc.is_revoked:
                            accredited_progs += 1
                            break

        active_lic_count = sum(
            1 for lic in inst.higher_ed_licenses.all()
            if lic.license_type == HigherEducationLicense.LicenseType.FINAL
            and lic.status == HigherEducationLicense.LicenseStatus.ACTIVE
        )

        institutions_list.append({
            'obj': inst,
            'certificate': inst_cert,
            'validity': inst_validity,
            'colleges_count': len(colleges_all),
            'programs_count': programs_count,
            'accredited_programs_count': accredited_progs,
            'active_licenses_count': active_lic_count,
        })

    inst_paginator = Paginator(institutions_list, 12)
    inst_page = inst_paginator.get_page(request.GET.get('page_inst', 1))

    # --------------------------------------------------------------------------
    # Tab 2: Accredited Academic Programs Directory
    # --------------------------------------------------------------------------
    programs_qs = AcademicProgram.objects.select_related(
        'college__institution',
    ).prefetch_related(
        'program_applications__council_decision__certificate',
    ).order_by('college__institution__name', 'name')

    if search_q:
        programs_qs = programs_qs.filter(
            models.Q(name__icontains=search_q)
            | models.Q(code__icontains=search_q)
            | models.Q(college__name__icontains=search_q)
            | models.Q(college__institution__name__icontains=search_q)
            | models.Q(ministry_approval_decree__icontains=search_q)
        )

    if degree_level:
        programs_qs = programs_qs.filter(degree_level=degree_level)

    if governorate:
        programs_qs = programs_qs.filter(college__institution__governorate=governorate)

    programs_list = []
    for prog in programs_qs:
        prog_cert = None
        for app in prog.program_applications.all():
            if hasattr(app, 'council_decision') and hasattr(app.council_decision, 'certificate'):
                c = app.council_decision.certificate
                if not c.is_published_in_registry:
                    continue
                if c.status == AccreditationCertificate.CertificateStatus.ACTIVE:
                    prog_cert = c
                    break
                elif not prog_cert:
                    prog_cert = c

        prog_validity = compute_certificate_validity(prog_cert, today=today) if prog_cert else None
        if status_filter == 'accredited' and (not prog_validity or not prog_validity['is_valid']):
            continue

        programs_list.append({
            'obj': prog,
            'institution': prog.college.institution,
            'college': prog.college,
            'certificate': prog_cert,
            'validity': prog_validity,
        })

    prog_paginator = Paginator(programs_list, 15)
    prog_page = prog_paginator.get_page(request.GET.get('page_prog', 1))

    # --------------------------------------------------------------------------
    # Tab 4: Ministerial Final Licenses & Regulatory Warnings
    # --------------------------------------------------------------------------
    final_licenses_qs = HigherEducationLicense.objects.select_related(
        'institution', 'college', 'department', 'program'
    ).filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).order_by('-issue_date', '-created_at')

    if search_q:
        final_licenses_qs = final_licenses_qs.filter(
            models.Q(license_number__icontains=search_q)
            | models.Q(entity_name__icontains=search_q)
            | models.Q(institution__name__icontains=search_q)
            | models.Q(admissions_portal_code__icontains=search_q)
        )
    if governorate:
        final_licenses_qs = final_licenses_qs.filter(institution__governorate=governorate)
    if inst_type:
        final_licenses_qs = final_licenses_qs.filter(institution__institution_type=inst_type)

    final_licenses_items = [
        {'license': lic, 'validity': compute_license_validity(lic, today=today)}
        for lic in final_licenses_qs
    ]
    lic_paginator = Paginator(final_licenses_items, 15)
    lic_page = lic_paginator.get_page(request.GET.get('page_lic', 1))

    warning_licenses_qs = HigherEducationLicense.objects.select_related(
        'institution', 'college'
    ).filter(
        status__in=[
            HigherEducationLicense.LicenseStatus.ADMISSIONS_SUSPENDED,
            HigherEducationLicense.LicenseStatus.REVOKED,
            HigherEducationLicense.LicenseStatus.EXPIRED,
        ]
    ).order_by('-updated_at')[:20]
    warning_licenses_items = [
        {'license': lic, 'validity': compute_license_validity(lic, today=today)}
        for lic in warning_licenses_qs
    ]
    active_initial_licenses_count = HigherEducationLicense.objects.filter(
        license_type=HigherEducationLicense.LicenseType.INITIAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()

    # --------------------------------------------------------------------------
    # Tab 3: Unified Instant Verification Engine (Certificates + Licenses)
    # --------------------------------------------------------------------------
    verify_query = request.GET.get('verify_code', '').strip()
    verify_cert = None
    verify_cert_validity = None
    verify_cert_college = None
    verify_license = None
    verify_license_validity = None
    verify_searched = False

    if verify_query:
        verify_searched = True
        active_tab = 'verify'

        # (A) Search Published Accreditation Certificates ONLY
        lookup_qs = AccreditationCertificate.objects.select_related(
            'decision__application__institution',
            'decision__application__college',
            'decision__application__program',
            'decision__application__program__college',
            'decision__meeting',
        ).filter(is_published_in_registry=True)

        val_uuid = None
        try:
            val_uuid = uuid.UUID(verify_query)
            verify_cert = lookup_qs.filter(certificate_uuid=val_uuid).first()
        except ValueError:
            pass

        if not verify_cert:
            verify_cert = lookup_qs.filter(
                models.Q(national_registry_code__iexact=verify_query)
                | models.Q(national_registry_code__icontains=verify_query)
                | models.Q(decision__decree_number__icontains=verify_query)
            ).first()

        if verify_cert:
            verify_cert_validity = compute_certificate_validity(verify_cert, today=today)
            verify_cert_college = resolve_application_college(verify_cert.decision.application)
            record_audit_log(
                user=request.user if request.user.is_authenticated else None,
                action='PUBLIC_REGISTRY_VERIFY_LOOKUP',
                target_model='AccreditationCertificate',
                target_id=verify_cert.pk,
                details=f"استعلام تحقق وطني مباشر من الشهادة ({verify_cert.national_registry_code})",
                request=request,
            )
        else:
            # (B) Search Higher Education Licenses (FINAL & INITIAL — clearly flagging INITIAL as prohibited admission!)
            lic_qs = HigherEducationLicense.objects.select_related(
                'institution', 'college', 'department', 'program'
            )
            if val_uuid is not None:
                verify_license = lic_qs.filter(verification_uuid=val_uuid).first()
            if not verify_license:
                verify_license = lic_qs.filter(
                    models.Q(license_number__iexact=verify_query)
                    | models.Q(license_number__icontains=verify_query)
                    | models.Q(admissions_portal_code__iexact=verify_query)
                ).first()

            if verify_license:
                verify_license_validity = compute_license_validity(verify_license, today=today)
                record_audit_log(
                    user=request.user if request.user.is_authenticated else None,
                    action='PUBLIC_REGISTRY_LICENSE_VERIFY_LOOKUP',
                    target_model='HigherEducationLicense',
                    target_id=verify_license.pk,
                    details=f"استعلام تحقق موحد من ترخيص التعليم العالي ({verify_license.license_number})",
                    request=request,
                )

    # Latest Official Press Releases (strictly PUBLISHED + published cert in registry)
    published_press_releases_qs = AccreditationPressRelease.objects.select_related(
        'certificate',
        'decision__application__institution',
        'decision__application__program',
    ).filter(
        status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
        certificate__is_published_in_registry=True,
    ).order_by('-published_at')[:6]

    published_press_releases = list(published_press_releases_qs)
    latest_ticker_releases = [
        {'pr': pr, 'validity': compute_certificate_validity(pr.certificate, today=today)}
        for pr in published_press_releases[:3]
    ]

    context = {
        'active_tab': active_tab,
        'search_q': search_q,
        'inst_type': inst_type,
        'governorate': governorate,
        'degree_level': degree_level,
        'status_filter': status_filter,
        'verify_query': verify_query,
        'verify_cert': verify_cert,
        'verify_cert_validity': verify_cert_validity,
        'verify_cert_college': verify_cert_college,
        'verify_license': verify_license,
        'verify_license_validity': verify_license_validity,
        'verify_searched': verify_searched,

        # Counters
        'total_institutions': total_institutions,
        'accredited_inst_count': accredited_inst_count,
        'accredited_prog_count': accredited_prog_count,
        'active_certs_count': active_certs_count,
        'active_final_licenses_count': active_final_licenses_count,
        'active_initial_licenses_count': active_initial_licenses_count,

        # Data Pages & Published Press Releases
        'inst_page': inst_page,
        'prog_page': prog_page,
        'lic_page': lic_page,
        'warning_licenses_items': warning_licenses_items,
        'governorates_list': governorates_list,
        'institution_types': Institution.InstitutionType.choices,
        'degree_levels': AcademicProgram.DegreeLevel.choices,
        'published_press_releases': published_press_releases,
        'latest_ticker_releases': latest_ticker_releases,
    }
    return render(request, 'public/registry.html', context)


def public_registry_export_csv(request):
    """
    Public Excel-compatible UTF-8 BOM CSV export of the National Registry
    (Published Accreditation Certificates & Active Final Higher Education Licenses)
    for employers, ministries, embassies, and quality researchers.
    STRICT SECURITY: NEVER exports unpublished certificates (is_published_in_registry=False).
    """
    today = timezone.localdate()
    scope = request.GET.get('scope', 'all').strip()
    governorate = request.GET.get('governorate', '').strip()

    filename = f"caqa_national_registry_{today.strftime('%Y%m%d')}.csv"
    response = HttpResponse(content_type='text/csv; charset=utf-8-sig')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow([
        'الفئة',
        'الجامعة / المؤسسة',
        'المحافظة',
        'الكلية / الكيان',
        'البرنامج / التخصص',
        'نوع الوثيقة / المسار',
        'الرقم الوطني / رقم الترخيص',
        'رقم القرار',
        'تاريخ البدء / الإصدار',
        'تاريخ الانتهاء',
        'الحالة اللحظية',
        'الطاقة الاستيعابية / رمز التنسيق',
    ])

    if scope in ('all', 'certificates'):
        certs_qs = AccreditationCertificate.objects.select_related(
            'decision',
            'decision__application',
            'decision__application__institution',
            'decision__application__college',
            'decision__application__program',
            'decision__application__program__college',
        ).filter(
            is_published_in_registry=True,
        ).order_by('-issue_date')
        if governorate:
            certs_qs = certs_qs.filter(decision__application__institution__governorate=governorate)

        for cert in certs_qs:
            app = cert.decision.application
            col = resolve_application_college(app)
            val = compute_certificate_validity(cert, today=today)
            tier_lbl = cert.tier_meta['label'] if cert.accreditation_tier else ''
            status_full = f"{val['status_label']} ({tier_lbl})" if tier_lbl else val['status_label']
            writer.writerow([
                'شهادة اعتماد أكاديمي',
                app.institution.name,
                app.institution.governorate or '',
                col.name if col else 'على مستوى المؤسسة',
                app.program.name if app.program else 'اعتماد مؤسسي شامل',
                app.get_track_display(),
                cert.national_registry_code,
                cert.decision.decree_number,
                str(cert.decision.start_date or cert.issue_date or ''),
                str(cert.decision.expiry_date or ''),
                status_full,
                val['remaining_label'],
            ])

    if scope in ('all', 'licenses'):
        lics_qs = HigherEducationLicense.objects.select_related(
            'institution', 'college', 'program'
        ).filter(
            license_type=HigherEducationLicense.LicenseType.FINAL,
            status=HigherEducationLicense.LicenseStatus.ACTIVE,
        ).order_by('-issue_date')
        if governorate:
            lics_qs = lics_qs.filter(institution__governorate=governorate)

        for lic in lics_qs:
            val = compute_license_validity(lic, today=today)
            cap_str = f"{lic.approved_seat_capacity} مقعد" if lic.approved_seat_capacity else ""
            portal_str = f"رمز التنسيق: {lic.admissions_portal_code}" if lic.admissions_portal_code else ""
            meta = " | ".join([x for x in (cap_str, portal_str) if x])
            writer.writerow([
                'ترخيص نهائي للتعليم العالي',
                lic.institution.name,
                lic.institution.governorate or '',
                lic.college.name if lic.college else lic.entity_name,
                lic.program.name if lic.program else lic.entity_name,
                lic.get_entity_type_display(),
                lic.license_number,
                lic.board_decree_ref or lic.license_number,
                str(lic.issue_date or ''),
                str(lic.expiry_date or ''),
                val['status_label'],
                meta,
            ])

    return response


def public_institution_detail(request, pk):
    """
    Detailed public profile of a higher education institution (/registry/institutions/<pk>/):
      - University logo, legal decree, contact info, & printable official card
      - Live Institutional Accreditation Certificate validity (ONLY published in registry)
      - Colleges with College logos, departments, & programs with live accreditation validity
      - Active Final Higher Education Licenses (opening new colleges/departments/programs)
      - Published Official Press Releases for this institution
    """
    today = timezone.localdate()
    institution = get_object_or_404(
        Institution.objects.prefetch_related(
            'colleges__departments',
            'colleges__programs__program_applications__council_decision__certificate',
            'accreditation_applications__council_decision__certificate',
            'higher_ed_licenses__college',
            'higher_ed_licenses__program',
        ),
        pk=pk,
    )

    # Check for Institutional Certificate (prioritizing active & published in registry)
    inst_cert = None
    for app in institution.accreditation_applications.all():
        if app.track == AccreditationTrackType.INSTITUTIONAL and hasattr(app, 'council_decision'):
            if hasattr(app.council_decision, 'certificate'):
                c = app.council_decision.certificate
                if not c.is_published_in_registry:
                    continue
                if c.status == AccreditationCertificate.CertificateStatus.ACTIVE and not c.is_revoked:
                    inst_cert = c
                    break
                elif not inst_cert:
                    inst_cert = c

    inst_cert_validity = compute_certificate_validity(inst_cert, today=today) if inst_cert else None

    # Organize colleges, departments, and programs
    colleges_data = []
    total_departments = 0
    total_programs = 0
    accredited_programs = 0

    for col in institution.colleges.all():
        depts = list(col.departments.all())
        total_departments += len(depts)
        programs_in_col = []
        for prog in col.programs.all():
            prog_cert = None
            for app in prog.program_applications.all():
                if hasattr(app, 'council_decision') and hasattr(app.council_decision, 'certificate'):
                    c = app.council_decision.certificate
                    if not c.is_published_in_registry:
                        continue
                    if c.status == AccreditationCertificate.CertificateStatus.ACTIVE and not c.is_revoked:
                        prog_cert = c
                        break
                    elif not prog_cert:
                        prog_cert = c

            prog_validity = compute_certificate_validity(prog_cert, today=today) if prog_cert else None
            if prog_validity and prog_validity['is_valid']:
                accredited_programs += 1
            total_programs += 1

            programs_in_col.append({
                'prog': prog,
                'certificate': prog_cert,
                'validity': prog_validity,
            })

        colleges_data.append({
            'college': col,
            'departments': depts,
            'programs': programs_in_col,
        })

    # Active Final Higher Education Licenses for this institution
    active_final_licenses = [
        {'license': lic, 'validity': compute_license_validity(lic, today=today)}
        for lic in institution.higher_ed_licenses.all()
        if lic.license_type == HigherEducationLicense.LicenseType.FINAL
        and lic.status == HigherEducationLicense.LicenseStatus.ACTIVE
    ]

    # Published Official Press Releases for this institution (STRICTLY PUBLISHED + published cert)
    inst_press_releases_qs = AccreditationPressRelease.objects.select_related(
        'certificate',
        'decision',
        'decision__application__program',
    ).filter(
        status=AccreditationPressRelease.ReleaseStatus.PUBLISHED,
        certificate__is_published_in_registry=True,
        decision__application__institution=institution,
    ).order_by('-published_at')
    inst_press_releases = [
        {'pr': pr, 'validity': compute_certificate_validity(pr.certificate, today=today)}
        for pr in inst_press_releases_qs
    ]

    record_audit_log(
        user=request.user if request.user.is_authenticated else None,
        action='PUBLIC_INSTITUTION_PROFILE_VIEW',
        target_model='Institution',
        target_id=institution.pk,
        details=f"استعراض الملف العام للمؤسسة التعليمية ({institution.name})",
        request=request,
    )

    context = {
        'institution': institution,
        'inst_cert': inst_cert,
        'inst_cert_validity': inst_cert_validity,
        'colleges_data': colleges_data,
        'total_departments': total_departments,
        'total_programs': total_programs,
        'accredited_programs': accredited_programs,
        'active_final_licenses': active_final_licenses,
        'inst_press_releases': inst_press_releases,
    }
    return render(request, 'public/institution_detail.html', context)


def public_program_detail(request, pk):
    """
    Detailed public profile of an academic program,
    its license decree, degree details, and accreditation certificate.
    """
    program = get_object_or_404(
        AcademicProgram.objects.select_related('college__institution', 'department').prefetch_related(
            'program_applications__council_decision__certificate',
            'program_applications__council_decision__meeting'
        ),
        pk=pk
    )

    prog_cert = None
    app_obj = None
    for app in program.program_applications.all():
        if hasattr(app, 'council_decision') and hasattr(app.council_decision, 'certificate'):
            c = app.council_decision.certificate
            if c.is_published_in_registry:
                prog_cert = c
                app_obj = app
                break

    record_audit_log(
        user=request.user if request.user.is_authenticated else None,
        action='PUBLIC_PROGRAM_PROFILE_VIEW',
        target_model='AcademicProgram',
        target_id=program.pk,
        details=f"استعراض الملف العام للبرنامج الأكاديمي ({program.name}) - {program.college.institution.name}",
        request=request
    )

    context = {
        'program': program,
        'institution': program.college.institution,
        'college': program.college,
        'prog_cert': prog_cert,
        'application': app_obj,
    }
    return render(request, 'public/program_detail.html', context)
