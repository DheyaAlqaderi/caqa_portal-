"""
Protected media serving.

Every uploaded file (evidence, reports, grievance petitions, receipts, council
attachments...) is served through this view instead of Django's open static
handler, so the same access rules that guard the pages also guard the files:

- anonymous visitors only reach explicitly public files (certificate QR codes,
  published standards documents);
- institution users only reach files belonging to their own institution;
- external reviewers only reach files of applications they are assigned to,
  after signing a clean conflict-of-interest declaration;
- grievance committee members only reach grievance files after signing COI;
- confidential council attachments are limited to the board and secretariat;
- petition drafts stay visible to the institution only.
"""
import mimetypes
import os

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.utils._os import safe_join

PUBLIC_PREFIXES = (
    'certificates/qr/',
    'standards/versions/',
)

# (path prefix, model label, file field). Order matters: first match wins.
FILE_OWNERS = (
    ('evidences/', 'accreditation.EvidenceDocument', 'document_file'),
    ('applications/licenses/', 'accreditation.AccreditationApplication', 'initial_license_document'),
    ('reports/drafts/', 'accreditation.ExternalReviewReport', 'draft_report_file'),
    ('reports/replies/', 'accreditation.ExternalReviewReport', 'institution_reply_file'),
    ('reports/final/', 'accreditation.ExternalReviewReport', 'final_report_file'),
    ('appeals/reports/', 'accreditation.GrievanceAppeal', 'committee_chair_report'),
    ('appeals/', 'accreditation.GrievanceAppeal', 'supporting_document'),
    ('grievances/petitions/', 'grievances.GrievanceAppeal', 'petition_document'),
    ('grievances/evidence/', 'grievances.GrievanceAppeal', 'supporting_evidence_zip'),
    ('grievances/fees/', 'grievances.GrievanceAppeal', 'fee_receipt_document'),
    ('grievances/reports/', 'grievances.GrievanceCommittee', 'committee_report_document'),
    ('invoices/receipts/', 'operations.Invoice', 'proof_of_payment'),
    ('meetings/attachments/', 'decisions.CouncilMeetingAttachment', 'file'),
    ('meetings/agenda/', 'decisions.CouncilAgendaItem', 'attachment'),
    ('meetings/resolutions/', 'decisions.CouncilResolution', 'attachment'),
    ('nominations/', 'decisions.BoardNomination', 'nomination_document'),
    ('decrees/', 'decisions.BoardNomination', 'decree_document'),
    ('policies/', 'decisions.CouncilPolicy', 'document_file'),
    ('transactions/', 'decisions.SovereignTransaction', 'official_document'),
    ('surveillance/reports/', 'surveillance.AnnualMonitoringReport', 'report_file'),
    ('surveillance/corrective_evidence/', 'surveillance.CorrectiveActionItem', 'evidence_document'),
    ('surveillance/evidences/', 'surveillance.ImprovementPlanEvidence', 'evidence_file'),
    ('uploads/library/', 'accounts.UserDocument', 'file'),
)

INSTITUTION_ROLES = ('INSTITUTION_OFFICER', 'UNIVERSITY_PRESIDENT')

# Files an institution may see when they concern its own application.
INSTITUTION_VISIBLE = {
    'accreditation.EvidenceDocument',
    'accreditation.AccreditationApplication',
    'accreditation.ExternalReviewReport',
    'accreditation.GrievanceAppeal',
    'grievances.GrievanceAppeal',
    'grievances.GrievanceCommittee',
    'operations.Invoice',
    'decisions.SovereignTransaction',
    'surveillance.AnnualMonitoringReport',
    'surveillance.CorrectiveActionItem',
    'surveillance.ImprovementPlanEvidence',
    'accounts.UserDocument',
}

# Files an assigned external reviewer may see (application dossier only).
REVIEWER_VISIBLE = {
    'accreditation.EvidenceDocument',
    'accreditation.AccreditationApplication',
    'accreditation.ExternalReviewReport',
}


def _resolve_owner(path):
    from django.apps import apps
    for prefix, label, field in FILE_OWNERS:
        if path.startswith(prefix):
            model = apps.get_model(label)
            obj = model.objects.filter(**{field: path}).first()
            return label, obj
    return None, None


def _application_of(label, obj):
    try:
        if label == 'accreditation.AccreditationApplication':
            return obj
        if label in ('accreditation.EvidenceDocument', 'accreditation.ExternalReviewReport',
                     'accreditation.GrievanceAppeal', 'operations.Invoice',
                     'decisions.SovereignTransaction', 'decisions.CouncilAgendaItem',
                     'accounts.UserDocument'):
            return obj.application
        if label == 'surveillance.AnnualMonitoringReport':
            return obj.decision.application
        if label in ('surveillance.CorrectiveActionItem', 'surveillance.ImprovementPlanEvidence'):
            return obj.plan.decision.application
        if label == 'grievances.GrievanceAppeal':
            return obj.decision.application
        if label == 'grievances.GrievanceCommittee':
            return obj.grievance.decision.application
    except Exception:
        return None
    return None


def _grievance_of(label, obj):
    if label == 'grievances.GrievanceAppeal':
        return obj
    if label == 'grievances.GrievanceCommittee':
        return obj.grievance
    return None


def _reviewer_cleared(user, application):
    """Assigned to the panel and signed a COI declaration without conflict."""
    from apps.accreditation.models import ConflictOfInterestDeclaration
    team = getattr(application, 'review_team', None)
    if not team:
        return False
    assigned = team.chairperson_id == user.pk or team.members.filter(user=user).exists()
    if not assigned:
        return False
    coi = ConflictOfInterestDeclaration.objects.filter(application=application, reviewer=user).first()
    return bool(coi and not coi.is_conflict_acknowledged)


def _grievance_committee_cleared(user, grievance):
    try:
        member = grievance.committee.members.filter(user=user).first()
    except Exception:
        return False
    return bool(member and member.coi_signed)


def can_access_media(user, label, obj):
    if user.is_superuser or user.role == 'ADMIN':
        return True

    # Owner of a personal library upload
    if label == 'accounts.UserDocument' and obj.owner_id == user.pk:
        return True

    application = _application_of(label, obj)
    grievance = _grievance_of(label, obj)

    # Grievance drafts have no legal existence outside the institution
    if grievance is not None and grievance.status == 'DRAFT' and user.role not in INSTITUTION_ROLES:
        return False

    if user.role in INSTITUTION_ROLES:
        if label not in INSTITUTION_VISIBLE or not user.institution_id:
            return False
        if grievance is not None:
            return grievance.institution_id == user.institution_id
        return application is not None and application.institution_id == user.institution_id

    if user.role == 'EXTERNAL_REVIEWER' and not user.is_staff:
        if grievance is not None:
            return _grievance_committee_cleared(user, grievance)
        return label in REVIEWER_VISIBLE and application is not None and _reviewer_cleared(user, application)

    if user.role == 'GRIEVANCE_COMMITTEE_MEMBER':
        return grievance is not None and _grievance_committee_cleared(user, grievance)

    if label == 'decisions.CouncilMeetingAttachment' and obj.is_confidential:
        return bool(getattr(user, 'is_board', False) or getattr(user, 'is_council', False))

    # Remaining internal roles (council, board, directorates, ministry)
    return True


def protected_media(request, path):
    path = path.lstrip('/')
    try:
        full_path = safe_join(str(settings.MEDIA_ROOT), path)
    except Exception:
        raise Http404
    if not os.path.isfile(full_path):
        raise Http404

    if not path.startswith(PUBLIC_PREFIXES):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())

        label, obj = _resolve_owner(path)
        if obj is None:
            # Orphan or unmapped file: internal staff only
            allowed = request.user.is_superuser or (
                request.user.is_staff
                and request.user.role not in INSTITUTION_ROLES + ('EXTERNAL_REVIEWER', 'GRIEVANCE_COMMITTEE_MEMBER')
            )
        else:
            allowed = can_access_media(request.user, label, obj)
        if not allowed:
            from apps.accounts.models import record_audit_log
            record_audit_log(
                user=request.user,
                action='MEDIA_ACCESS_DENIED',
                target_model=label or 'media',
                target_id=getattr(obj, 'pk', ''),
                details=f"رفض الوصول إلى الملف ({path}).",
                request=request,
            )
            return HttpResponseForbidden("غير مصرح لك بالاطلاع على هذا الملف.")

    content_type, _ = mimetypes.guess_type(full_path)
    response = FileResponse(open(full_path, 'rb'), content_type=content_type or 'application/octet-stream')
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, no-store' if not path.startswith(PUBLIC_PREFIXES) else 'public, max-age=3600'
    return response
