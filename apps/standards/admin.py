from django.contrib import admin
from .models import StandardVersion, StandardCategory, StandardIndicator

@admin.register(StandardVersion)
class StandardVersionAdmin(admin.ModelAdmin):
    list_display = ('title', 'track', 'academic_sector', 'version_number', 'status', 'passing_score_threshold', 'is_locked', 'effective_date')
    list_filter = ('track', 'academic_sector', 'status', 'is_locked')
    search_fields = ('title', 'version_number', 'adoption_decree', 'governing_regulation_ref', 'changelog')

class StandardIndicatorInline(admin.StackedInline):
    model = StandardIndicator
    extra = 1

@admin.register(StandardCategory)
class StandardCategoryAdmin(admin.ModelAdmin):
    list_display = ('code', 'title', 'track', 'version', 'weight_percentage', 'order', 'is_active')
    list_filter = ('track', 'version', 'is_active')
    search_fields = ('code', 'title', 'description')
    inlines = [StandardIndicatorInline]

@admin.register(StandardIndicator)
class StandardIndicatorAdmin(admin.ModelAdmin):
    list_display = ('code', 'category', 'title', 'is_core_standard', 'order')
    list_filter = ('category__track', 'is_core_standard', 'category')
    search_fields = ('code', 'title', 'explanation', 'suggested_evidences')
