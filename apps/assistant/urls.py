from django.urls import path
from . import views, admin_views

app_name = 'assistant'

urlpatterns = [
    path('', views.assistant_chat_page, name='chat_page'),
    path('api/bootstrap/', views.api_bootstrap, name='api_bootstrap'),
    path('api/ask/', views.api_ask, name='api_ask'),
    path('api/suggest/', views.api_suggest, name='api_suggest'),
    path('api/new-conversation/', views.api_new_conversation, name='api_new_conversation'),
    path('api/feedback/<int:message_id>/', views.api_feedback, name='api_feedback'),

    # Phase 4: Admin Knowledge Base Management, Self-Learning Gap Closure & Local Ollama Engine (ADMIN / IT_DIRECTOR)
    path('manage/', admin_views.kb_manage_dashboard, name='kb_manage'),
    path('manage/create/', admin_views.kb_article_create, name='kb_article_create'),
    path('manage/<int:pk>/edit/', admin_views.kb_article_edit, name='kb_article_edit'),
    path('manage/<int:pk>/toggle/', admin_views.kb_article_toggle, name='kb_article_toggle'),
    path('manage/<int:pk>/delete/', admin_views.kb_article_delete, name='kb_article_delete'),
    path('manage/sync-builtin/', admin_views.kb_sync_builtin, name='kb_sync_builtin'),
    path('manage/gap/<int:msg_id>/attach/', admin_views.kb_gap_attach_to_article, name='kb_gap_attach'),
    path('manage/gap/<int:msg_id>/dismiss/', admin_views.kb_gap_dismiss, name='kb_gap_dismiss'),
    path('manage/ollama-settings/', admin_views.kb_save_ollama_settings, name='kb_save_ollama_settings'),
    path('manage/ollama-test/', admin_views.kb_test_ollama_connection, name='kb_test_ollama_connection'),
]
