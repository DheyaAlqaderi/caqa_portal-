"""
Public National Landing Portal (البوابة الوطنية العامة قبل تسجيل الدخول)
========================================================================
Represents BOTH:
  - Council for Accreditation and Quality Assurance of Higher Education (CAQA Yemen)
  - Ministry of Higher Education and Scientific Research (MoHESR Yemen)

Routing policy:
  - `/` (`core_dashboard`):
      * Anonymous visitors -> Renders the Public National Landing Page (HTTP 200) directly before Login.
      * Authenticated users -> Delegates immediately to `dashboard_view` (100% preserving all role hubs & tests).
  - `/home/` (`public_home`):
      * Always renders the Public National Landing Page (accessible to both guests and logged-in users).

Strict Public Security Guarantees:
  - NEVER exposes unpublished AccreditationCertificates (`is_published_in_registry=False`).
  - NEVER exposes DRAFT AccreditationPressReleases or unpublished MediaNewsPosts.
  - NEVER exposes internal applications, grievances, reviews, or user PII.
"""
from django.shortcuts import render
from django.utils import timezone

from apps.accounts.views import dashboard_view
from apps.decisions.models import (
    AccreditationCertificate,
    AccreditationPressRelease,
    AccreditationTier,
    MediaNewsPost,
    NewsTickerItem,
    NewsTickerSettings,
)
from apps.decisions.public_transparency_helpers import compute_certificate_validity
from apps.decisions.tier_utils import get_tier_meta
from apps.institutions.models import (
    AcademicProgram,
    College,
    HigherEducationLicense,
    Institution,
)


def _build_public_landing_context(request):
    today = timezone.localdate()

    # 1. Live Public National Counters
    total_institutions = Institution.objects.count()
    public_universities = Institution.objects.filter(
        institution_type=Institution.InstitutionType.PUBLIC_UNIVERSITY
    ).count()
    private_universities = Institution.objects.filter(
        institution_type=Institution.InstitutionType.PRIVATE_UNIVERSITY
    ).count()
    total_colleges = College.objects.count()
    total_programs = AcademicProgram.objects.count()

    published_active_certs_qs = AccreditationCertificate.objects.select_related(
        'decision__application__institution',
        'decision__application__college',
        'decision__application__program__college',
    ).filter(
        status=AccreditationCertificate.CertificateStatus.ACTIVE,
        is_published_in_registry=True,
        is_revoked=False,
    ).order_by('-published_in_registry_at', '-issue_date', '-id')

    active_certs_count = published_active_certs_qs.count()
    tier_counts = {
        'GOLD': published_active_certs_qs.filter(decision__accreditation_tier=AccreditationTier.GOLD).count(),
        'SILVER': published_active_certs_qs.filter(decision__accreditation_tier=AccreditationTier.SILVER).count(),
        'BRONZE': published_active_certs_qs.filter(decision__accreditation_tier=AccreditationTier.BRONZE).count(),
        'GOOD': published_active_certs_qs.filter(decision__accreditation_tier=AccreditationTier.GOOD).count(),
    }

    active_final_licenses_count = HigherEducationLicense.objects.filter(
        license_type=HigherEducationLicense.LicenseType.FINAL,
        status=HigherEducationLicense.LicenseStatus.ACTIVE,
    ).count()

    published_pr_qs = AccreditationPressRelease.objects.select_related(
        'certificate__decision__application__institution',
        'certificate__decision__application__program',
        'decision',
    ).filter(
        status=AccreditationPressRelease.ReleaseStatus.PUBLISHED
    ).order_by('-published_at', '-id')
    published_press_releases_count = published_pr_qs.count()

    # 2. Featured Honor Roll Certificates (ONLY published & active!)
    featured_certificates = []
    for cert in published_active_certs_qs[:12]:
        dec = cert.decision
        app = dec.application
        tier_code = dec.accreditation_tier or ''
        featured_certificates.append({
            'cert': cert,
            'decision': dec,
            'institution': app.institution,
            'program': app.program,
            'is_programmatic': bool(app.program_id),
            'tier_code': tier_code or 'STANDARD',
            'tier_meta': get_tier_meta(tier_code) if tier_code else None,
            'validity': compute_certificate_validity(cert, today=today),
        })

    # 3. Latest Published Media Center Posts & Press Releases
    latest_news_posts = list(
        MediaNewsPost.objects.filter(is_published=True)
        .order_by('-is_pinned', '-published_at', '-id')[:6]
    )
    latest_press_releases = list(published_pr_qs[:4])

    # 4. Public Institutions List for Hero Equivalency Quick-Check
    public_institutions = list(Institution.objects.only('id', 'name').order_by('name')[:200])

    # 5. Public News Ticker (Managed by Media Director)
    ticker_settings = NewsTickerSettings.get_solo()
    ticker_items = (
        list(NewsTickerItem.objects.filter(is_active=True).order_by('display_order', '-updated_at')[:15])
        if ticker_settings.is_enabled
        else []
    )

    return {
        'landing_stats': {
            'total_institutions': total_institutions,
            'public_universities': public_universities,
            'private_universities': private_universities,
            'total_colleges': total_colleges,
            'total_programs': total_programs,
            'active_certs_count': active_certs_count,
            'active_final_licenses_count': active_final_licenses_count,
            'published_press_releases_count': published_press_releases_count,
            'tier_counts': tier_counts,
        },
        'featured_certificates': featured_certificates,
        'latest_news_posts': latest_news_posts,
        'latest_press_releases': latest_press_releases,
        'public_institutions': public_institutions,
        'ticker_settings': ticker_settings,
        'ticker_items': ticker_items,
        'current_year': today.year,
        'today_date': today,
    }


def public_landing_view(request):
    """Always renders the public national landing page (/home/ and anonymous /)."""
    context = _build_public_landing_context(request)
    return render(request, 'public/landing.html', context)


def root_entry_view(request):
    """
    Root `/` entry point:
      - Unauthenticated guests see the Public National Landing Page before Login.
      - Authenticated users route straight to their role dashboard (`dashboard_view`).
    """
    if request.user.is_authenticated:
        return dashboard_view(request)
    return public_landing_view(request)
