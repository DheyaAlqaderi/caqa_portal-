"""
Global Context Processor for the Slim Fixed Bottom News Ticker (Phase 4).
Injects active multi-color plain-text ticker items and settings into every authenticated user dashboard page.
"""
from apps.decisions.models import NewsTickerItem, NewsTickerSettings


def news_ticker_context(request):
    user = getattr(request, 'user', None)
    if not (user and user.is_authenticated):
        return {
            'caqa_ticker_show': False,
            'caqa_ticker_items': [],
            'caqa_ticker_settings': None,
        }
    try:
        settings_obj = NewsTickerSettings.objects.first()
        if settings_obj is None:
            settings_obj = NewsTickerSettings(is_enabled=True, speed='MEDIUM', background_color='#0B1F3A')
        if not settings_obj.is_enabled:
            return {
                'caqa_ticker_show': False,
                'caqa_ticker_items': [],
                'caqa_ticker_settings': settings_obj,
            }
        items = list(
            NewsTickerItem.objects.filter(is_active=True)
            .order_by('display_order', '-updated_at', '-pk')
            .only('id', 'text', 'text_color')[:30]
        )
        return {
            'caqa_ticker_show': bool(items),
            'caqa_ticker_items': items,
            'caqa_ticker_settings': settings_obj,
        }
    except Exception:
        return {
            'caqa_ticker_show': False,
            'caqa_ticker_items': [],
            'caqa_ticker_settings': None,
        }
