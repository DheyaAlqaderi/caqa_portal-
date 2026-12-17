from django.core.management.base import BaseCommand
from apps.assistant.models import KnowledgeArticle
from apps.assistant.knowledge_base import BUILTIN_KNOWLEDGE_ARTICLES


class Command(BaseCommand):
    help = 'Seed or synchronize the built-in CAQA Smart Assistant knowledge base articles.'

    def handle(self, *args, **options):
        created_count = 0
        updated_count = 0
        for item in BUILTIN_KNOWLEDGE_ARTICLES:
            defaults = {
                'category': item['category'],
                'priority': item.get('priority', 50),
                'title': item['title'],
                'summary': item['summary'],
                'content': item['content'],
                'keywords': item.get('keywords', ''),
                'sample_questions': item.get('sample_questions', []),
                'action_links': item.get('action_links', []),
                'target_roles': item.get('target_roles', []),
                'is_active': True,
                'is_builtin': True,
            }
            obj, created = KnowledgeArticle.objects.update_or_create(
                slug=item['slug'],
                defaults=defaults,
            )
            if created:
                created_count += 1
            else:
                updated_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f'CAQA Smart Assistant KB synchronized: {created_count} created, {updated_count} updated '
                f'(Total active: {KnowledgeArticle.objects.filter(is_active=True).count()}).'
            )
        )
