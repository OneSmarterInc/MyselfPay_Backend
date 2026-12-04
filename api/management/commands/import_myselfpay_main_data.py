import json
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from main_data import run

class Command(BaseCommand):
    help = 'Validate/upsert the main CSV (eight columns plus optional scraper_date). Dry run unless --apply; --publish refreshes the frontend catalog.'
    def add_arguments(self,parser):
        parser.add_argument('csv_file')
        parser.add_argument('--apply',action='store_true')
        parser.add_argument('--replace',action='store_true',help='Remove only main table rows missing from this CSV; retain historical directory batches and bookings.')
        parser.add_argument('--publish',action='store_true')
        parser.add_argument('--preserve-missing',action='store_true',help='Keep existing values when the matching CSV cell is blank or null.')
        parser.add_argument('--backup-dir',default='backups')
    def handle(self,*args,**options):
        try:
            result=run(options['csv_file'],settings.DOMAIN_DATABASE,apply=options['apply'],replace=options['replace'],publish_rows=options['publish'],backup_dir=options['backup_dir'],preserve_missing=options['preserve_missing'])
        except (ValueError,OSError) as exc:raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result,indent=2))
