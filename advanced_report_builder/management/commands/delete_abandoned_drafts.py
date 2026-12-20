"""Delete the report drafts left a day: their editor closed without Save or Cancel. Drafts are also cleared as new ones
are made, so this is for a site where few reports are made (a daily cron job, say).

    python manage.py delete_abandoned_drafts
"""

from django.core.management.base import BaseCommand

from advanced_report_builder.views.draft import delete_abandoned_drafts


class Command(BaseCommand):
    help = 'Delete report drafts left for a day'

    def handle(self, *args, **options):
        self.stdout.write(f'Deleted {delete_abandoned_drafts()} abandoned draft(s).')
