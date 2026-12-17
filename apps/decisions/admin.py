from django.contrib import admin
from .models import (
    CouncilMeeting,
    CouncilMeetingAttendance,
    CouncilAgendaItem,
    CouncilMeetingAttachment,
    CouncilAgendaDiscussion,
    CouncilBallot,
    CouncilMeetingMinutes,
    CouncilMeetingMinutesVersion,
    CouncilResolution,
    AccreditationDecision,
    AccreditationCertificate,
    CertificateRevocationRecord,
    BoardNomination,
    CouncilPolicy,
    PolicyAcknowledgment,
    OfficialCircular,
    CircularAcknowledgment,
    SovereignTransaction,
    AccreditationExternalNotice,
    AccreditationPressRelease,
    MediaNewsPost,
    MediaPostReaction,
    MediaPostComment,
    NewsTickerItem,
    NewsTickerSettings,
    JointEnforcementOrder,
    NationalQualityStatusReport,
)

class AccreditationDecisionInline(admin.StackedInline):
    model = AccreditationDecision
    extra = 0

class CouncilAgendaItemInline(admin.TabularInline):
    model = CouncilAgendaItem
    extra = 0

class CertificateRevocationRecordInline(admin.TabularInline):
    model = CertificateRevocationRecord
    extra = 0
    readonly_fields = ('action_type', 'decree_reference', 'justification', 'executed_by', 'action_date')

@admin.register(CouncilMeeting)
class CouncilMeetingAdmin(admin.ModelAdmin):
    list_display = ('meeting_number', 'meeting_type', 'meeting_date', 'status', 'chairperson_name', 'location')
    list_filter = ('meeting_type', 'status', 'meeting_date')
    search_fields = ('meeting_number', 'chairperson_name', 'minutes_summary')
    inlines = [CouncilAgendaItemInline, AccreditationDecisionInline]

@admin.register(CouncilAgendaItem)
class CouncilAgendaItemAdmin(admin.ModelAdmin):
    list_display = ('item_number', 'title', 'meeting', 'item_category', 'required_action', 'status', 'position')
    list_filter = ('item_category', 'required_action', 'status')
    search_fields = ('title', 'description', 'referring_entity')

@admin.register(CouncilMeetingAttendance)
class CouncilMeetingAttendanceAdmin(admin.ModelAdmin):
    list_display = ('member', 'meeting', 'attendee_category', 'status', 'participation_mode', 'is_currently_present')
    list_filter = ('attendee_category', 'status', 'participation_mode', 'is_currently_present')

@admin.register(CouncilAgendaDiscussion)
class CouncilAgendaDiscussionAdmin(admin.ModelAdmin):
    list_display = ('agenda_item', 'speaker_name', 'intervention_type', 'created_at')
    list_filter = ('intervention_type',)

@admin.register(CouncilBallot)
class CouncilBallotAdmin(admin.ModelAdmin):
    list_display = ('title', 'meeting', 'agenda_item', 'voting_mode', 'ballot_scheme', 'status', 'winning_tier', 'final_result', 'majority_achieved')
    list_filter = ('voting_mode', 'ballot_scheme', 'status', 'winning_tier', 'majority_achieved', 'tie_broken_by_chairperson')
    readonly_fields = (
        'votes_approve_count', 'votes_reject_count', 'votes_full_count',
        'votes_conditional_count', 'votes_denied_count', 'votes_abstain_count',
        'votes_gold_count', 'votes_silver_count', 'votes_bronze_count', 'votes_good_count',
        'winning_tier', 'majority_achieved', 'tie_occurred', 'tie_broken_by_chairperson', 'final_result'
    )

@admin.register(CouncilMeetingMinutes)
class CouncilMeetingMinutesAdmin(admin.ModelAdmin):
    list_display = ('minutes_number', 'meeting', 'version_number', 'status', 'prepared_by', 'approved_by', 'approved_at')
    list_filter = ('status',)

@admin.register(CouncilResolution)
class CouncilResolutionAdmin(admin.ModelAdmin):
    list_display = ('resolution_number', 'title', 'meeting', 'resolution_type', 'responsible_entity', 'implementation_status', 'deadline_date')
    list_filter = ('resolution_type', 'implementation_status')
    search_fields = ('resolution_number', 'title', 'decision_text')

@admin.register(AccreditationDecision)
class AccreditationDecisionAdmin(admin.ModelAdmin):
    list_display = ('decree_number', 'application', 'decision_type', 'accreditation_tier', 'decision_date', 'validity_years', 'start_date', 'expiry_date')
    list_filter = ('decision_type', 'accreditation_tier', 'validity_years')
    search_fields = ('decree_number', 'application__application_number', 'legal_justifications')

@admin.register(AccreditationCertificate)
class AccreditationCertificateAdmin(admin.ModelAdmin):
    list_display = ('national_registry_code', 'decision', 'status', 'is_published_in_registry', 'issue_date', 'is_revoked', 'printed_at')
    list_filter = ('status', 'is_published_in_registry', 'is_revoked')
    search_fields = ('national_registry_code', 'certificate_uuid')
    inlines = [CertificateRevocationRecordInline]


@admin.register(AccreditationExternalNotice)
class AccreditationExternalNoticeAdmin(admin.ModelAdmin):
    list_display = ('notice_number', 'target_authority_type', 'target_authority_name', 'decision', 'status', 'dispatched_at', 'acknowledged_at')
    list_filter = ('target_authority_type', 'status')
    search_fields = ('notice_number', 'target_authority_name', 'memo_subject')


@admin.register(AccreditationPressRelease)
class AccreditationPressReleaseAdmin(admin.ModelAdmin):
    list_display = ('release_number', 'headline', 'certificate', 'status', 'published_by', 'published_at')
    list_filter = ('status',)
    search_fields = ('release_number', 'headline', 'summary')

@admin.register(CertificateRevocationRecord)
class CertificateRevocationRecordAdmin(admin.ModelAdmin):
    list_display = ('certificate', 'action_type', 'decree_reference', 'executed_by', 'action_date')
    list_filter = ('action_type', 'action_date')
    search_fields = ('certificate__national_registry_code', 'decree_reference', 'justification')

@admin.register(BoardNomination)
class BoardNominationAdmin(admin.ModelAdmin):
    list_display = ('nominee_name', 'proposed_position', 'status', 'nomination_date', 'nomination_letter_ref', 'republican_decree_number')
    list_filter = ('status', 'proposed_position', 'nomination_date')
    search_fields = ('nominee_name', 'specialization', 'current_institution', 'republican_decree_number', 'nomination_letter_ref')

@admin.register(CouncilPolicy)
class CouncilPolicyAdmin(admin.ModelAdmin):
    list_display = ('reference_code', 'title', 'policy_type', 'version_number', 'status', 'target_audience', 'ratification_date', 'ministerial_decree_number')
    list_filter = ('status', 'policy_type', 'target_audience', 'submission_date')
    search_fields = ('reference_code', 'title', 'summary', 'ministerial_decree_number', 'council_session_ref')

@admin.register(PolicyAcknowledgment)
class PolicyAcknowledgmentAdmin(admin.ModelAdmin):
    list_display = ('policy', 'user', 'institution', 'implementation_status', 'acknowledged_at')
    list_filter = ('implementation_status', 'acknowledged_at')
    search_fields = ('policy__title', 'user__username', 'institution__name')

@admin.register(OfficialCircular)
class OfficialCircularAdmin(admin.ModelAdmin):
    list_display = ('circular_number', 'title', 'circular_type', 'target_audience', 'is_published', 'issue_date')
    list_filter = ('circular_type', 'target_audience', 'is_published', 'is_active')
    search_fields = ('circular_number', 'title', 'body')

@admin.register(CircularAcknowledgment)
class CircularAcknowledgmentAdmin(admin.ModelAdmin):
    list_display = ('circular', 'user', 'institution', 'acknowledged_at')
    list_filter = ('acknowledged_at',)
    search_fields = ('circular__circular_number', 'user__username', 'institution__name')


@admin.register(MediaNewsPost)
class MediaNewsPostAdmin(admin.ModelAdmin):
    list_display = ('title', 'category', 'is_pinned', 'is_published', 'allow_comments', 'author', 'published_at')
    list_filter = ('category', 'is_pinned', 'is_published', 'allow_comments')
    search_fields = ('title', 'summary', 'body')
    ordering = ('-is_pinned', '-published_at')


@admin.register(MediaPostReaction)
class MediaPostReactionAdmin(admin.ModelAdmin):
    list_display = ('post', 'user', 'reaction_type', 'created_at')
    list_filter = ('reaction_type',)
    search_fields = ('post__title', 'user__username')


@admin.register(MediaPostComment)
class MediaPostCommentAdmin(admin.ModelAdmin):
    list_display = ('post', 'user', 'is_hidden', 'moderated_by', 'created_at')
    list_filter = ('is_hidden', 'created_at')
    search_fields = ('post__title', 'user__username', 'body')


@admin.register(NewsTickerItem)
class NewsTickerItemAdmin(admin.ModelAdmin):
    list_display = ('text', 'text_color', 'display_order', 'is_active', 'created_by', 'updated_at')
    list_filter = ('is_active',)
    search_fields = ('text',)
    ordering = ('display_order', '-updated_at')


@admin.register(NewsTickerSettings)
class NewsTickerSettingsAdmin(admin.ModelAdmin):
    list_display = ('is_enabled', 'speed', 'background_color', 'updated_by', 'updated_at')


@admin.register(JointEnforcementOrder)
class JointEnforcementOrderAdmin(admin.ModelAdmin):
    list_display = ('order_number', 'direction', 'action_type', 'status', 'institution', 'program', 'recommended_seat_capacity', 'created_at')
    list_filter = ('direction', 'action_type', 'status')
    search_fields = ('order_number', 'source_decree_ref', 'institution__name', 'program__name', 'justification')
    ordering = ('-created_at',)


@admin.register(NationalQualityStatusReport)
class NationalQualityStatusReportAdmin(admin.ModelAdmin):
    list_display = ('report_number', 'title', 'academic_year', 'period_type', 'status', 'submitted_at', 'minister_reviewed_at')
    list_filter = ('period_type', 'status', 'academic_year')
    search_fields = ('report_number', 'title', 'executive_summary', 'supreme_council_resolution_ref')
    ordering = ('-created_at',)

