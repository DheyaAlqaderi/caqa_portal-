from django.contrib import admin
from .models import KnowledgeArticle, AssistantConversation, AssistantMessage, AssistantRuntimeSettings


@admin.register(KnowledgeArticle)
class KnowledgeArticleAdmin(admin.ModelAdmin):
    list_display = ('title', 'slug', 'category', 'priority', 'is_active', 'is_builtin', 'updated_at')
    list_filter = ('category', 'is_active', 'is_builtin')
    search_fields = ('title', 'slug', 'summary', 'content', 'keywords')
    ordering = ('-priority', 'category', 'title')


@admin.register(AssistantConversation)
class AssistantConversationAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'title', 'is_active', 'created_at', 'updated_at')
    list_filter = ('is_active',)
    search_fields = ('user__username', 'title')


@admin.register(AssistantMessage)
class AssistantMessageAdmin(admin.ModelAdmin):
    list_display = ('id', 'conversation', 'sender', 'detected_intent', 'confidence_score', 'was_helpful', 'gap_resolved', 'created_at')
    list_filter = ('sender', 'detected_intent', 'was_helpful', 'gap_resolved')
    search_fields = ('content',)


@admin.register(AssistantRuntimeSettings)
class AssistantRuntimeSettingsAdmin(admin.ModelAdmin):
    list_display = ('ollama_enabled', 'ollama_base_url', 'ollama_model', 'ollama_timeout_seconds', 'ollama_use_grounded_rag', 'updated_at')
