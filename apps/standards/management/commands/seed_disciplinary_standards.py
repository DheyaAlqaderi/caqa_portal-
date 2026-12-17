from django.core.management.base import BaseCommand
from apps.standards.national_standards_seed import seed_all_phase1_standards


class Command(BaseCommand):
    help = 'Seeds CAQA Yemen disciplinary accreditation guides (Engineering, Humanities, Allied Health, Postgraduate), sector opening indicators, and cleans unbalanced test records.'

    def handle(self, *args, **options):
        summary = seed_all_phase1_standards(clean_garbage=True)
        self.stdout.write(self.style.SUCCESS(
            f"Phase 1 Standards Seeding Complete: "
            f"removed_versions={summary['removed_versions']}, "
            f"removed_categories={summary['removed_categories']}, "
            f"created_versions={summary['created_versions']}, "
            f"created_categories={summary['created_categories']}, "
            f"created_indicators={summary['created_indicators']}, "
            f"classified_programs={summary['classified_programs']}"
        ))
