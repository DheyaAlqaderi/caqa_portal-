"""
Views for Personal Electronic Signature & Official Stamp management inside User Profile
(Phase 2), plus helpers reused by Phase 3 Sovereign & Institutional Logo Management.
"""
import base64

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.accounts.branding_service import (
    BrandingValidationError,
    LOGO_PRESETS,
    OFFICIAL_INK_COLORS,
    SIGNATURE_PRESETS,
    STAMP_PRESETS,
    compute_signature_stamp_hash,
    decode_canvas_signature_data_url,
    download_logo_from_url,
    generate_logo_svg_file,
    generate_logo_svg_markup,
    generate_signature_svg_file,
    generate_signature_svg_markup,
    generate_stamp_svg_file,
    generate_stamp_svg_markup,
    validate_and_prepare_image_upload,
)
from apps.accounts.models import SystemConfiguration, User, record_audit_log
from apps.institutions.models import College, Institution


def _svg_to_data_uri(svg_markup: str) -> str:
    b64 = base64.b64encode(svg_markup.encode('utf-8')).decode('ascii')
    return f"data:image/svg+xml;base64,{b64}"


def _read_field_bytes(file_field) -> bytes:
    if not file_field or not getattr(file_field, 'name', ''):
        return b''
    try:
        file_field.open('rb')
        data = file_field.read()
        file_field.close()
        return data
    except Exception:
        return b''


def _recompute_user_hash(user: User):
    sig_b = _read_field_bytes(user.signature_image)
    stamp_b = _read_field_bytes(user.stamp_image)
    if sig_b or stamp_b:
        user.signature_hash = compute_signature_stamp_hash(user, sig_b, stamp_b)
        user.signature_updated_at = timezone.now()
    else:
        user.signature_hash = ''
        user.signature_updated_at = None


def _default_user_org_label(user: User) -> str:
    if user.college:
        return f"{user.college.name} - {user.institution.name}" if user.institution else user.college.name
    if user.institution:
        return user.institution.name
    if user.role in [
        User.Roles.MINISTER,
        User.Roles.MOHE_EDUCATIONAL_SECTOR,
        User.Roles.SUPREME_COUNCIL_HE,
        User.Roles.MOHE_ADMISSIONS_DIRECTOR,
    ]:
        return 'وزارة التعليم العالي والبحث العلمي'
    if user.role == User.Roles.PRIME_MINISTER:
        return 'رئاسة مجلس الوزراء - الجمهورية اليمنية'
    return 'مجلس الاعتماد الأكاديمي وضمان الجودة'


def build_profile_branding_context(user: User) -> dict:
    full_name = user.get_full_name().strip() or user.username
    default_sig_name = f"{user.academic_title} {full_name}".strip() if user.academic_title else full_name
    default_role_title = user.get_role_display()
    default_org_name = _default_user_org_label(user)

    sig_previews = []
    for code, label in SIGNATURE_PRESETS:
        svg = generate_signature_svg_markup(code, default_sig_name, default_role_title, '#0a2e6e')
        sig_previews.append({
            'code': code,
            'label': label,
            'preview_uri': _svg_to_data_uri(svg),
        })

    stamp_previews = []
    for code, label in STAMP_PRESETS:
        svg = generate_stamp_svg_markup(code, default_org_name, default_role_title, default_sig_name, '#0a2e6e')
        stamp_previews.append({
            'code': code,
            'label': label,
            'preview_uri': _svg_to_data_uri(svg),
        })

    return {
        'user': user,
        'default_sig_name': default_sig_name,
        'default_role_title': default_role_title,
        'default_org_name': default_org_name,
        'signature_presets': sig_previews,
        'stamp_presets': stamp_previews,
        'ink_colors': OFFICIAL_INK_COLORS,
    }


@login_required
def profile_view(request):
    """User Profile with interactive Electronic Signature & Official Stamp studio."""
    ctx = build_profile_branding_context(request.user)
    return render(request, 'accounts/profile.html', ctx)


@login_required
@require_POST
def profile_save_signature(request):
    """
    Saves & immediately accredits the user's personal electronic signature from:
      - mode == 'PRESET' (one of 6 artistic Arabic/Executive presets)
      - mode == 'DRAW' (HTML5 Canvas PNG drawing)
      - mode == 'UPLOAD' (uploaded PNG/JPG/WEBP/SVG image)
    """
    user = request.user
    mode = request.POST.get('sig_mode', 'PRESET').strip().upper()

    try:
        if mode == 'DRAW':
            data_url = request.POST.get('canvas_data_url', '')
            content_file = decode_canvas_signature_data_url(data_url, prefix=f"sig_u{user.pk}")
            style_code = 'DRAWN_CANVAS'
        elif mode == 'UPLOAD':
            uploaded = request.FILES.get('signature_file')
            content_file = validate_and_prepare_image_upload(uploaded, prefix=f"sig_u{user.pk}")
            style_code = 'UPLOADED'
        else:
            preset_code = request.POST.get('preset_code', 'CALLIGRAPHY_FLOURISH').strip()
            valid_codes = {c for c, _ in SIGNATURE_PRESETS}
            if preset_code not in valid_codes:
                preset_code = 'CALLIGRAPHY_FLOURISH'
            display_name = (
                request.POST.get('sig_display_name', '').strip()
                or user.get_full_name().strip()
                or user.username
            )
            subtitle = request.POST.get('sig_subtitle', '').strip() or user.get_role_display()
            ink_color = request.POST.get('sig_ink_color', '#0a2e6e').strip()
            content_file = generate_signature_svg_file(
                preset_code=preset_code,
                display_name=display_name,
                subtitle=subtitle,
                ink_color=ink_color,
                prefix=f"sig_u{user.pk}",
            )
            style_code = preset_code
    except BrandingValidationError as exc:
        messages.error(request, str(exc))
        return redirect('accounts:profile')

    # Cleanly replace old file if any
    if user.signature_image and user.signature_image.name:
        try:
            user.signature_image.delete(save=False)
        except Exception:
            pass

    user.signature_image.save(content_file.name, content_file, save=False)
    user.signature_style = style_code
    _recompute_user_hash(user)
    user.save(update_fields=['signature_image', 'signature_style', 'signature_hash', 'signature_updated_at'])

    record_audit_log(
        user=user,
        action='USER_SIGNATURE_UPDATED',
        target_model='User',
        target_id=user.pk,
        details=f"اعتماد/تحديث التوقيع الإلكتروني الشخصي للمستخدم (@{user.username}) بنمط ({style_code}) — بصمة SHA-256: {user.signature_hash[:16]}...",
        request=request,
    )
    messages.success(
        request,
        "تم حفظ واعتماد توقيعك الإلكتروني بنجاح! سيظهر توقيعك تلقائياً أسفل التقارير والوثائق التي تنشئها أو توقعها حسب دورك."
    )
    return redirect('accounts:profile')


@login_required
@require_POST
def profile_delete_signature(request):
    user = request.user
    if user.signature_image and user.signature_image.name:
        try:
            user.signature_image.delete(save=False)
        except Exception:
            pass
    user.signature_image = None
    user.signature_style = ''
    _recompute_user_hash(user)
    user.save(update_fields=['signature_image', 'signature_style', 'signature_hash', 'signature_updated_at'])

    record_audit_log(
        user=user,
        action='USER_SIGNATURE_DELETED',
        target_model='User',
        target_id=user.pk,
        details=f"إزالة التوقيع الإلكتروني الشخصي للمستخدم (@{user.username}).",
        request=request,
    )
    messages.info(request, "تمت إزالة التوقيع الإلكتروني من ملفك الشخصي. يمكنك إنشاء أو اختيار توقيع جديد في أي وقت.")
    return redirect('accounts:profile')


@login_required
@require_POST
def profile_save_stamp(request):
    """
    Saves & immediately accredits the user's official personal/role stamp from:
      - mode == 'PRESET' (one of 4 official circular/oval/rectangular rubber stamps)
      - mode == 'UPLOAD' (uploaded PNG/JPG/WEBP/SVG image)
    """
    user = request.user
    mode = request.POST.get('stamp_mode', 'PRESET').strip().upper()

    try:
        if mode == 'UPLOAD':
            uploaded = request.FILES.get('stamp_file')
            content_file = validate_and_prepare_image_upload(uploaded, prefix=f"stamp_u{user.pk}")
            style_code = 'UPLOADED'
        else:
            preset_code = request.POST.get('stamp_preset_code', 'CIRCULAR_DOUBLE').strip()
            valid_codes = {c for c, _ in STAMP_PRESETS}
            if preset_code not in valid_codes:
                preset_code = 'CIRCULAR_DOUBLE'
            org_name = request.POST.get('stamp_org_name', '').strip() or _default_user_org_label(user)
            role_title = request.POST.get('stamp_role_title', '').strip() or user.get_role_display()
            person_name = (
                request.POST.get('stamp_person_name', '').strip()
                or user.get_full_name().strip()
                or user.username
            )
            ink_color = request.POST.get('stamp_ink_color', '#0a2e6e').strip()
            content_file = generate_stamp_svg_file(
                preset_code=preset_code,
                org_name=org_name,
                role_title=role_title,
                person_name=person_name,
                ink_color=ink_color,
                prefix=f"stamp_u{user.pk}",
            )
            style_code = preset_code
    except BrandingValidationError as exc:
        messages.error(request, str(exc))
        return redirect('accounts:profile')

    if user.stamp_image and user.stamp_image.name:
        try:
            user.stamp_image.delete(save=False)
        except Exception:
            pass

    user.stamp_image.save(content_file.name, content_file, save=False)
    user.stamp_style = style_code
    _recompute_user_hash(user)
    user.save(update_fields=['stamp_image', 'stamp_style', 'signature_hash', 'signature_updated_at'])

    record_audit_log(
        user=user,
        action='USER_STAMP_UPDATED',
        target_model='User',
        target_id=user.pk,
        details=f"اعتماد/تحديث الختم الرسمي للمستخدم (@{user.username}) بنمط ({style_code}) — بصمة SHA-256: {user.signature_hash[:16]}...",
        request=request,
    )
    messages.success(
        request,
        "تم حفظ واعتماد ختمك الرسمي بنجاح! سيظهر ختمك تلقائياً بجانب توقيعك في التقارير المعتمدة."
    )
    return redirect('accounts:profile')


@login_required
@require_POST
def profile_delete_stamp(request):
    user = request.user
    if user.stamp_image and user.stamp_image.name:
        try:
            user.stamp_image.delete(save=False)
        except Exception:
            pass
    user.stamp_image = None
    user.stamp_style = ''
    _recompute_user_hash(user)
    user.save(update_fields=['stamp_image', 'stamp_style', 'signature_hash', 'signature_updated_at'])

    record_audit_log(
        user=user,
        action='USER_STAMP_DELETED',
        target_model='User',
        target_id=user.pk,
        details=f"إزالة الختم الرسمي للمستخدم (@{user.username}).",
        request=request,
    )
    messages.info(request, "تمت إزالة الختم الرسمي من ملفك الشخصي. يمكنك اختيار أو رفع ختم جديد في أي وقت.")
    return redirect('accounts:profile')


# ==============================================================================
# PHASE 3: OFFICIAL LOGOS MANAGEMENT (COLLEGE / UNIVERSITY / CAQA / MOHE)
# ==============================================================================

COUNCIL_LOGO_ROLES = {
    User.Roles.ADMIN,
    User.Roles.COUNCIL_CHAIRMAN,
    User.Roles.COUNCIL_VICE_CHAIRMAN,
    User.Roles.COUNCIL_SECRETARY_GENERAL,
    User.Roles.MEDIA_DIRECTOR,
    User.Roles.IT_DIRECTOR,
}

MOHE_LOGO_ROLES = {
    User.Roles.ADMIN,
    User.Roles.MINISTER,
    User.Roles.MOHE_EDUCATIONAL_SECTOR,
    User.Roles.SUPREME_COUNCIL_HE,
    User.Roles.MOHE_ADMISSIONS_DIRECTOR,
}

LOGO_HUB_ALLOWED_ROLES = COUNCIL_LOGO_ROLES | MOHE_LOGO_ROLES | {
    User.Roles.UNIVERSITY_PRESIDENT,
    User.Roles.COLLEGE_DEAN,
}


def can_manage_council_logo(user: User) -> bool:
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in COUNCIL_LOGO_ROLES))


def can_manage_mohe_logo(user: User) -> bool:
    return bool(user and user.is_authenticated and (user.is_superuser or user.role in MOHE_LOGO_ROLES))


def can_manage_institution_logo(user: User, institution: Institution) -> bool:
    if not (user and user.is_authenticated and institution):
        return False
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True
    return user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id == institution.id


def can_manage_college_logo(user: User, college: College) -> bool:
    if not (user and user.is_authenticated and college):
        return False
    if user.is_superuser or user.role == User.Roles.ADMIN:
        return True
    if user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id == college.institution_id:
        return True
    if user.role == User.Roles.COLLEGE_DEAN:
        if user.institution_id and user.institution_id != college.institution_id:
            return False
        return college.dean_user_id == user.id or user.college_id == college.id
    return False


def _safe_logo_redirect(request, default_url: str):
    nxt = request.POST.get('next', '').strip() or request.GET.get('next', '').strip()
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(nxt)
    return redirect(default_url)


def _build_logo_presets_for(title: str, subtitle: str, primary_color: str = '#0b6848', accent_color: str = '#c59d30'):
    items = []
    for code, label, desc in LOGO_PRESETS:
        svg = generate_logo_svg_markup(code, title, subtitle, primary_color, accent_color)
        items.append({
            'code': code,
            'label': label,
            'description': desc,
            'preview_uri': _svg_to_data_uri(svg),
        })
    return items


@login_required
def branding_logos_hub(request):
    """
    Unified Official Logo Management Hub (Phase 3) strictly scoped by role:
      - College Dean: manages ONLY their own College's official logo.
      - University President: manages their own University's logo + their University's Colleges' logos.
      - CAQA Council Leadership (Chairman / Vice / SecGen / Media / Admin): manages CAQA Council logo.
      - MOHE Leadership (Minister / Edu Sector / Supreme Council / Admissions / Admin): manages MOHE logo.
    """
    user = request.user
    if not (user.is_superuser or user.role in LOGO_HUB_ALLOWED_ROLES):
        return HttpResponseForbidden(
            "غير مصرح لك بإدارة الشعارات الرسمية. هذه الصلاحية مخصصة لعمداء الكليات ورؤساء الجامعات وقيادات المجلس والوزارة."
        )

    cfg = SystemConfiguration.get_solo()
    manageable_targets = []

    if can_manage_council_logo(user):
        manageable_targets.append({
            'scope': 'COUNCIL',
            'entity_id': 0,
            'key': 'COUNCIL_0',
            'badge': 'مجلس الاعتماد الأكاديمي',
            'badge_cls': 'bg-success',
            'title': 'مجلس الاعتماد الأكاديمي وضمان جودة التعليم العالي',
            'subtitle': 'الجمهورية اليمنية — الشعار الوطني للمجلس',
            'current_logo_url': cfg.council_logo_url,
            'updated_at': cfg.council_logo_updated_at,
            'default_primary': '#0b6848',
            'default_accent': '#c59d30',
            'presets': _build_logo_presets_for('مجلس الاعتماد الأكاديمي', 'الجمهورية اليمنية', '#0b6848', '#c59d30'),
        })

    if can_manage_mohe_logo(user):
        manageable_targets.append({
            'scope': 'MOHE',
            'entity_id': 0,
            'key': 'MOHE_0',
            'badge': 'وزارة التعليم العالي',
            'badge_cls': 'bg-warning text-dark',
            'title': 'وزارة التعليم العالي والبحث العلمي',
            'subtitle': 'الجمهورية اليمنية — شعار الوزارة الرسمي',
            'current_logo_url': cfg.mohe_logo_url,
            'updated_at': cfg.mohe_logo_updated_at,
            'default_primary': '#1e3a5f',
            'default_accent': '#c59d30',
            'presets': _build_logo_presets_for('وزارة التعليم العالي', 'الجمهورية اليمنية', '#1e3a5f', '#c59d30'),
        })

    # Universities
    if user.is_superuser or user.role == User.Roles.ADMIN:
        insts_qs = Institution.objects.all().prefetch_related('colleges').order_by('name')
    elif user.role == User.Roles.UNIVERSITY_PRESIDENT and user.institution_id:
        insts_qs = Institution.objects.filter(pk=user.institution_id).prefetch_related('colleges')
    else:
        insts_qs = Institution.objects.none()

    for inst in insts_qs:
        manageable_targets.append({
            'scope': 'INSTITUTION',
            'entity_id': inst.pk,
            'key': f'INSTITUTION_{inst.pk}',
            'badge': 'شعار الجامعة',
            'badge_cls': 'bg-primary',
            'title': inst.name,
            'subtitle': inst.get_institution_type_display(),
            'current_logo_url': inst.logo_url,
            'updated_at': inst.logo_updated_at,
            'default_primary': '#0f4c81',
            'default_accent': '#c59d30',
            'presets': _build_logo_presets_for(inst.name, inst.governorate or 'اليمن', '#0f4c81', '#c59d30'),
        })
        for col in inst.colleges.all().order_by('name'):
            manageable_targets.append({
                'scope': 'COLLEGE',
                'entity_id': col.pk,
                'key': f'COLLEGE_{col.pk}',
                'badge': f'كلية — {inst.name}',
                'badge_cls': 'bg-dark',
                'title': col.name,
                'subtitle': inst.name,
                'current_logo_url': col.logo_url,
                'updated_at': col.logo_updated_at,
                'default_primary': '#0b6848',
                'default_accent': '#d97706',
                'presets': _build_logo_presets_for(col.name, inst.name, '#0b6848', '#d97706'),
            })

    # College Dean own college ONLY
    if user.role == User.Roles.COLLEGE_DEAN:
        col = None
        if user.college_id:
            col = College.objects.select_related('institution').filter(pk=user.college_id).first()
        if not col:
            col_qs = College.objects.select_related('institution').filter(dean_user=user)
            if user.institution_id:
                col_qs = col_qs.filter(institution_id=user.institution_id)
            col = col_qs.first()
        if col and can_manage_college_logo(user, col):
            manageable_targets.append({
                'scope': 'COLLEGE',
                'entity_id': col.pk,
                'key': f'COLLEGE_{col.pk}',
                'badge': f'شعار الكلية — {col.institution.name}',
                'badge_cls': 'bg-dark',
                'title': col.name,
                'subtitle': col.institution.name,
                'current_logo_url': col.logo_url,
                'updated_at': col.logo_updated_at,
                'default_primary': '#0b6848',
                'default_accent': '#c59d30',
                'presets': _build_logo_presets_for(col.name, col.institution.name, '#0b6848', '#c59d30'),
            })

    # Active selected target via query params (?scope=COLLEGE&id=5)
    req_scope = request.GET.get('scope', '').strip().upper()
    req_id = request.GET.get('id', '0').strip()
    active_key = f"{req_scope}_{req_id}" if req_scope else ''
    active_target = None
    for t in manageable_targets:
        if t['key'] == active_key:
            active_target = t
            break
    if not active_target and manageable_targets:
        active_target = manageable_targets[0]

    return render(request, 'accounts/branding_logos_hub.html', {
        'manageable_targets': manageable_targets,
        'active_target': active_target,
        'logo_presets_meta': LOGO_PRESETS,
    })


@login_required
@require_POST
def save_entity_logo(request):
    """
    Saves an official logo for COLLEGE, INSTITUTION, COUNCIL, or MOHE via:
      - logo_mode == 'PRESET' (built-in SVG emblem builder)
      - logo_mode == 'UPLOAD' (uploaded PNG/JPG/WEBP/SVG)
      - logo_mode == 'URL'    (SSRF-protected download from internet, saved locally!)
    """
    user = request.user
    scope = request.POST.get('entity_scope', '').strip().upper()
    entity_id_raw = request.POST.get('entity_id', '0').strip()
    mode = request.POST.get('logo_mode', 'PRESET').strip().upper()
    default_back = reverse('accounts:branding_logos_hub') + f"?scope={scope}&id={entity_id_raw}"

    target_obj = None
    target_label = ''
    file_prefix = 'logo'

    if scope == 'COUNCIL':
        if not can_manage_council_logo(user):
            return HttpResponseForbidden("غير مصرح لك بتعديل شعار مجلس الاعتماد الأكاديمي.")
        target_obj = SystemConfiguration.get_solo()
        target_label = 'مجلس الاعتماد الأكاديمي'
        file_prefix = 'council_logo'
    elif scope == 'MOHE':
        if not can_manage_mohe_logo(user):
            return HttpResponseForbidden("غير مصرح لك بتعديل شعار وزارة التعليم العالي.")
        target_obj = SystemConfiguration.get_solo()
        target_label = 'وزارة التعليم العالي والبحث العلمي'
        file_prefix = 'mohe_logo'
    elif scope == 'INSTITUTION':
        if not entity_id_raw.isdigit():
            return HttpResponseForbidden("معرّف الجامعة غير صالح.")
        target_obj = get_object_or_404(Institution, pk=int(entity_id_raw))
        if not can_manage_institution_logo(user, target_obj):
            return HttpResponseForbidden("غير مصرح لك بتعديل شعار هذه الجامعة.")
        target_label = target_obj.name
        file_prefix = f'inst_{target_obj.pk}_logo'
    elif scope == 'COLLEGE':
        if not entity_id_raw.isdigit():
            return HttpResponseForbidden("معرّف الكلية غير صالح.")
        target_obj = get_object_or_404(College.objects.select_related('institution'), pk=int(entity_id_raw))
        if not can_manage_college_logo(user, target_obj):
            return HttpResponseForbidden("غير مصرح لك بتعديل شعار هذه الكلية.")
        target_label = f"{target_obj.name} ({target_obj.institution.name})"
        file_prefix = f'col_{target_obj.pk}_logo'
    else:
        return HttpResponseForbidden("نطاق الشعار المطلوب غير صالح.")

    try:
        if mode == 'UPLOAD':
            content_file = validate_and_prepare_image_upload(request.FILES.get('logo_file'), prefix=file_prefix)
        elif mode == 'URL':
            content_file = download_logo_from_url(request.POST.get('logo_url', ''), prefix=file_prefix)
        else:
            preset_code = request.POST.get('logo_preset_code', 'SHIELD_ACADEMIC').strip()
            title = request.POST.get('logo_title', '').strip() or target_label
            subtitle = request.POST.get('logo_subtitle', '').strip() or 'الجمهورية اليمنية'
            primary_color = request.POST.get('logo_primary_color', '#0b6848').strip()
            accent_color = request.POST.get('logo_accent_color', '#c59d30').strip()
            content_file = generate_logo_svg_file(
                preset_code=preset_code,
                title=title,
                subtitle=subtitle,
                primary_color=primary_color,
                accent_color=accent_color,
                prefix=file_prefix,
            )
    except BrandingValidationError as exc:
        messages.error(request, str(exc))
        return _safe_logo_redirect(request, default_back)

    now = timezone.now()
    if scope == 'COUNCIL':
        if target_obj.council_logo and target_obj.council_logo.name:
            try:
                target_obj.council_logo.delete(save=False)
            except Exception:
                pass
        target_obj.council_logo.save(content_file.name, content_file, save=False)
        target_obj.council_logo_updated_by = user
        target_obj.council_logo_updated_at = now
        target_obj.save(update_fields=['council_logo', 'council_logo_updated_by', 'council_logo_updated_at'])
    elif scope == 'MOHE':
        if target_obj.mohe_logo and target_obj.mohe_logo.name:
            try:
                target_obj.mohe_logo.delete(save=False)
            except Exception:
                pass
        target_obj.mohe_logo.save(content_file.name, content_file, save=False)
        target_obj.mohe_logo_updated_by = user
        target_obj.mohe_logo_updated_at = now
        target_obj.save(update_fields=['mohe_logo', 'mohe_logo_updated_by', 'mohe_logo_updated_at'])
    else:
        if target_obj.logo and target_obj.logo.name:
            try:
                target_obj.logo.delete(save=False)
            except Exception:
                pass
        target_obj.logo.save(content_file.name, content_file, save=False)
        target_obj.logo_updated_at = now
        target_obj.save(update_fields=['logo', 'logo_updated_at'])

    record_audit_log(
        user=user,
        action='ENTITY_LOGO_UPDATED',
        target_model=scope,
        target_id=getattr(target_obj, 'pk', 0),
        details=f"اعتماد/تحديث الشعار الرسمي لـ ({target_label}) عبر الطريقة ({mode}) بواسطة (@{user.username}).",
        request=request,
    )
    messages.success(
        request,
        f"تم حفظ واعتماد الشعار الرسمي لـ «{target_label}» بنجاح! سيظهر الشعار تلقائياً في ترويسة جميع التقارير والشهادات المرتبطة به."
    )
    return _safe_logo_redirect(request, default_back)


@login_required
@require_POST
def delete_entity_logo(request):
    """Deletes an entity's official logo with strict RBAC validation."""
    user = request.user
    scope = request.POST.get('entity_scope', '').strip().upper()
    entity_id_raw = request.POST.get('entity_id', '0').strip()
    default_back = reverse('accounts:branding_logos_hub') + f"?scope={scope}&id={entity_id_raw}"

    if scope == 'COUNCIL':
        if not can_manage_council_logo(user):
            return HttpResponseForbidden("غير مصرح لك بحذف شعار مجلس الاعتماد.")
        cfg = SystemConfiguration.get_solo()
        if cfg.council_logo and cfg.council_logo.name:
            cfg.council_logo.delete(save=False)
        cfg.council_logo = None
        cfg.council_logo_updated_by = user
        cfg.council_logo_updated_at = timezone.now()
        cfg.save(update_fields=['council_logo', 'council_logo_updated_by', 'council_logo_updated_at'])
        label = 'مجلس الاعتماد الأكاديمي'
        tid = cfg.pk
    elif scope == 'MOHE':
        if not can_manage_mohe_logo(user):
            return HttpResponseForbidden("غير مصرح لك بحذف شعار وزارة التعليم العالي.")
        cfg = SystemConfiguration.get_solo()
        if cfg.mohe_logo and cfg.mohe_logo.name:
            cfg.mohe_logo.delete(save=False)
        cfg.mohe_logo = None
        cfg.mohe_logo_updated_by = user
        cfg.mohe_logo_updated_at = timezone.now()
        cfg.save(update_fields=['mohe_logo', 'mohe_logo_updated_by', 'mohe_logo_updated_at'])
        label = 'وزارة التعليم العالي'
        tid = cfg.pk
    elif scope == 'INSTITUTION' and entity_id_raw.isdigit():
        inst = get_object_or_404(Institution, pk=int(entity_id_raw))
        if not can_manage_institution_logo(user, inst):
            return HttpResponseForbidden("غير مصرح لك بحذف شعار هذه الجامعة.")
        if inst.logo and inst.logo.name:
            inst.logo.delete(save=False)
        inst.logo = None
        inst.logo_updated_at = timezone.now()
        inst.save(update_fields=['logo', 'logo_updated_at'])
        label = inst.name
        tid = inst.pk
    elif scope == 'COLLEGE' and entity_id_raw.isdigit():
        col = get_object_or_404(College.objects.select_related('institution'), pk=int(entity_id_raw))
        if not can_manage_college_logo(user, col):
            return HttpResponseForbidden("غير مصرح لك بحذف شعار هذه الكلية.")
        if col.logo and col.logo.name:
            col.logo.delete(save=False)
        col.logo = None
        col.logo_updated_at = timezone.now()
        col.save(update_fields=['logo', 'logo_updated_at'])
        label = col.name
        tid = col.pk
    else:
        return HttpResponseForbidden("نطاق الشعار غير صالح.")

    record_audit_log(
        user=user,
        action='ENTITY_LOGO_DELETED',
        target_model=scope,
        target_id=tid,
        details=f"حذف الشعار الرسمي لـ ({label}) بواسطة (@{user.username}).",
        request=request,
    )
    messages.info(request, f"تمت إزالة الشعار الرسمي لـ «{label}». يمكنك اختيار أو رفع شعار جديد في أي وقت.")
    return _safe_logo_redirect(request, default_back)

