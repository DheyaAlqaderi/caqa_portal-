"""
Grievance & Appeals Registry — Django Admin
سجل التظلمات والطعون الأكاديمية — لوحة الإدارة
"""
from django.contrib import admin
from django.utils.html import format_html
from .models import (
    GrievanceAppeal,
    GrievanceLegalReview,
    GrievanceCommittee,
    GrievanceCommitteeMember,
    GrievanceVote,
    BlacklistedReviewerForApplication,
)


class GrievanceCommitteeMemberInline(admin.TabularInline):
    model = GrievanceCommitteeMember
    extra = 0
    readonly_fields = ['coi_signed_at']
    fields = ['user', 'role_in_committee', 'coi_signed', 'coi_statement', 'coi_signed_at']


class GrievanceVoteInline(admin.TabularInline):
    model = GrievanceVote
    extra = 0
    readonly_fields = ['voted_at']
    fields = ['voter', 'vote_choice', 'justification', 'voted_at']


@admin.register(GrievanceAppeal)
class GrievanceAppealAdmin(admin.ModelAdmin):
    list_display = [
        'grievance_number', 'institution', 'status_badge',
        'ground_category', 'is_within_statutory_deadline',
        'submission_date', 'is_closed',
    ]
    list_filter = ['status', 'ground_category', 'is_within_statutory_deadline', 'is_closed']
    search_fields = ['grievance_number', 'institution__name', 'petition_summary']
    readonly_fields = [
        'grievance_number', 'days_elapsed_at_submission',
        'created_at', 'updated_at', 'is_closed',
    ]
    fieldsets = (
        ('بيانات القيد والهوية', {
            'fields': ('grievance_number', 'institution', 'decision', 'submitted_by', 'submission_date')
        }),
        ('تفاصيل الطعن', {
            'fields': ('ground_category', 'petition_summary', 'petition_document',
                       'fee_receipt_document', 'supporting_evidence_zip')
        }),
        ('الميعاد القانوني', {
            'fields': ('is_within_statutory_deadline', 'days_elapsed_at_submission')
        }),
        ('الحالة الإجرائية', {
            'fields': ('status', 'is_closed')
        }),
        ('القرار النهائي للمجلس', {
            'fields': ('final_decree_number', 'final_resolution_notes', 'resolved_by', 'resolved_at'),
            'classes': ('collapse',)
        }),
        ('بيانات النظام', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    date_hierarchy = 'submission_date'

    def status_badge(self, obj):
        colors = {
            'DRAFT': '#6c757d',
            'SUBMITTED': '#0d6efd',
            'UNDER_LEGAL_REVIEW': '#fd7e14',
            'FORMALLY_REJECTED': '#dc3545',
            'FORMALLY_ACCEPTED': '#198754',
            'COMMITTEE_ASSIGNED': '#0dcaf0',
            'UNDER_COMMITTEE_INVESTIGATION': '#6610f2',
            'COMMITTEE_REPORT_SUBMITTED': '#d63384',
            'REFERRED_TO_COUNCIL': '#ffc107',
            'FINAL_UPHELD': '#dc3545',
            'FINAL_OVERTURNED_GRANTED': '#198754',
            'FINAL_OVERTURNED_REEVALUATE': '#20c997',
        }
        color = colors.get(obj.status, '#6c757d')
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:4px;font-size:12px">{}</span>',
            color, obj.get_status_display()
        )
    status_badge.short_description = 'المرحلة الإجرائية'


@admin.register(GrievanceLegalReview)
class GrievanceLegalReviewAdmin(admin.ModelAdmin):
    list_display = [
        'grievance', 'reviewed_by', 'admissibility_recommendation',
        'standing_verified', 'deadline_verified', 'documents_complete', 'reviewed_at'
    ]
    list_filter = ['admissibility_recommendation', 'standing_verified', 'deadline_verified', 'documents_complete']
    search_fields = ['grievance__grievance_number', 'reviewed_by__username']
    readonly_fields = ['reviewed_at']


@admin.register(GrievanceCommittee)
class GrievanceCommitteeAdmin(admin.ModelAdmin):
    list_display = [
        'grievance', 'chairperson', 'coi_declared',
        'committee_recommendation', 'formed_at'
    ]
    list_filter = ['coi_declared', 'committee_recommendation']
    search_fields = ['grievance__grievance_number', 'chairperson__username']
    readonly_fields = ['formed_at', 'submitted_at']
    inlines = [GrievanceCommitteeMemberInline]


@admin.register(GrievanceCommitteeMember)
class GrievanceCommitteeMemberAdmin(admin.ModelAdmin):
    list_display = ['user', 'committee', 'role_in_committee', 'coi_signed', 'coi_signed_at']
    list_filter = ['role_in_committee', 'coi_signed']
    search_fields = ['user__username', 'committee__grievance__grievance_number']
    readonly_fields = ['coi_signed_at']


@admin.register(GrievanceVote)
class GrievanceVoteAdmin(admin.ModelAdmin):
    list_display = ['voter', 'grievance', 'vote_choice', 'voted_at']
    list_filter = ['vote_choice']
    search_fields = ['voter__username', 'grievance__grievance_number']
    readonly_fields = ['voted_at']
    inlines = []


@admin.register(BlacklistedReviewerForApplication)
class BlacklistedReviewerForApplicationAdmin(admin.ModelAdmin):
    list_display = ['reviewer', 'application', 'reason', 'blacklisted_at']
    list_filter = ['reason']
    search_fields = ['reviewer__username', 'application__application_number']
    readonly_fields = ['blacklisted_at']