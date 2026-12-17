from django.contrib import admin
from .models import (
    Institution,
    College,
    Department,
    AcademicProgram,
    OpeningReadinessStandard,
    OpeningReadinessIndicator,
    OpeningRequest,
    OpeningIndicatorResponse,
    HigherEducationLicense,
)

class CollegeInline(admin.StackedInline):
    model = College
    extra = 1

class DepartmentInline(admin.TabularInline):
    model = Department
    extra = 1

class AcademicProgramInline(admin.TabularInline):
    model = AcademicProgram
    extra = 1

@admin.register(Institution)
class InstitutionAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'institution_type', 'governorate', 'president_name', 'quality_center_dean', 'created_at')
    list_filter = ('institution_type', 'governorate')
    search_fields = ('name', 'code', 'president_name', 'quality_center_dean')
    inlines = [CollegeInline]

@admin.register(College)
class CollegeAdmin(admin.ModelAdmin):
    list_display = ('name', 'institution', 'dean_name', 'establishment_year')
    list_filter = ('institution',)
    search_fields = ('name', 'dean_name')
    inlines = [DepartmentInline, AcademicProgramInline]

@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'college', 'head_name', 'establishment_year')
    list_filter = ('college__institution', 'college')
    search_fields = ('name', 'head_name')
    inlines = [AcademicProgramInline]

@admin.register(AcademicProgram)
class AcademicProgramAdmin(admin.ModelAdmin):
    list_display = ('name', 'college', 'department', 'academic_sector', 'degree_level', 'study_system', 'study_duration_years', 'total_credit_hours')
    list_filter = ('academic_sector', 'degree_level', 'study_system', 'college__institution')
    search_fields = ('name', 'code', 'department_head')


@admin.register(OpeningReadinessStandard)
class OpeningReadinessStandardAdmin(admin.ModelAdmin):
    list_display = ('code', 'title', 'order', 'is_active', 'governing_policy')
    list_filter = ('is_active',)


@admin.register(OpeningReadinessIndicator)
class OpeningReadinessIndicatorAdmin(admin.ModelAdmin):
    list_display = ('code', 'standard', 'entity_scope', 'academic_sector', 'is_mandatory', 'is_active', 'order')
    list_filter = ('standard', 'entity_scope', 'academic_sector', 'is_mandatory', 'is_active')
    search_fields = ('code', 'title', 'suggested_evidences')


@admin.register(OpeningRequest)
class OpeningRequestAdmin(admin.ModelAdmin):
    list_display = ('request_number', 'institution', 'entity_type', 'proposed_name', 'stage', 'board_recommendation', 'ministerial_license_number')
    list_filter = ('entity_type', 'stage', 'board_recommendation')
    search_fields = ('request_number', 'proposed_name', 'ministerial_license_number')


@admin.register(OpeningIndicatorResponse)
class OpeningIndicatorResponseAdmin(admin.ModelAdmin):
    list_display = ('opening_request', 'indicator', 'desk_review_status', 'committee_verification_status')
    list_filter = ('desk_review_status', 'committee_verification_status')


@admin.register(HigherEducationLicense)
class HigherEducationLicenseAdmin(admin.ModelAdmin):
    list_display = ('license_number', 'license_type', 'institution', 'entity_type', 'entity_name', 'status', 'is_verified_electronic', 'issue_date')
    list_filter = ('license_type', 'status', 'entity_type', 'is_verified_electronic', 'institution')
    search_fields = ('license_number', 'entity_name', 'admissions_portal_code', 'institution__name')
