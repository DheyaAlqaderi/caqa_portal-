def user_role_context(request):
    if not request.user.is_authenticated:
        return {
            'is_council': False,
            'is_board': False,
            'is_minister': False,
            'is_ministry_stakeholder': False,
            'is_mohe_educational_sector': False,
            'is_supreme_council_he': False,
            'is_mohe_admissions': False,
            'is_chairman': False,
            'is_sec_general': False,
            'is_institution': False,
            'is_reviewer': False,
            'is_sysadmin': False,
            'user_role_label': '',
            'user_role_code': '',
            'unread_notifications_count': 0,
            'recent_notifications': [],
            'is_approved_user': False,
        }
    user = request.user
    unread_count = user.notifications.filter(is_read=False).count() if hasattr(user, 'notifications') else 0
    recent_notifs = user.notifications.all()[:5] if hasattr(user, 'notifications') else []
    return {
        'is_council': user.is_council,
        'is_board': user.is_board,
        'is_minister': user.is_minister,
        'is_ministry_stakeholder': getattr(user, 'is_ministry_stakeholder', False),
        'is_mohe_educational_sector': getattr(user, 'is_mohe_educational_sector', False),
        'is_supreme_council_he': getattr(user, 'is_supreme_council_he', False),
        'is_mohe_admissions': getattr(user, 'is_mohe_admissions', False),
        'is_chairman': getattr(user, 'is_chairman', False),
        'is_sec_general': getattr(user, 'is_sec_general', False),
        'is_institution': user.is_institution_rep,
        'is_reviewer': user.is_reviewer,
        'is_sysadmin': getattr(user, 'is_sysadmin', False),
        'user_role_label': user.get_role_display(),
        'user_role_code': user.role,
        'unread_notifications_count': unread_count,
        'recent_notifications': recent_notifs,
        'is_approved_user': user.is_approved,
    }


def branding_context(request):
    """
    Exposes sovereign official logos (CAQA Council & Ministry of Higher Education) globally
    to all templates and printable reports so any update reflects immediately everywhere.
    """
    can_manage_logos = False
    if request.user.is_authenticated:
        from apps.accounts.branding_views import LOGO_HUB_ALLOWED_ROLES
        can_manage_logos = bool(request.user.is_superuser or request.user.role in LOGO_HUB_ALLOWED_ROLES)
    try:
        from apps.accounts.models import SystemConfiguration
        cfg = SystemConfiguration.objects.only('council_logo', 'mohe_logo', 'portal_name_ar').first()
        if cfg:
            return {
                'council_logo_url': cfg.council_logo_url,
                'mohe_logo_url': cfg.mohe_logo_url,
                'portal_branding_config': cfg,
                'can_manage_branding_logos': can_manage_logos,
            }
    except Exception:
        pass
    return {
        'council_logo_url': '',
        'mohe_logo_url': '',
        'portal_branding_config': None,
        'can_manage_branding_logos': can_manage_logos,
    }
