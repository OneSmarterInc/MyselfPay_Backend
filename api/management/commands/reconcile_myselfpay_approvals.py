import json
from django.conf import settings
from django.core.management.base import BaseCommand,CommandError
from main_data import reconcile_approved_profiles

class Command(BaseCommand):
    help='Repair already-approved main-data profile edits. Pending changes are never applied.'
    def add_arguments(self,parser):parser.add_argument('--apply',action='store_true')
    def handle(self,*args,**options):
        try:result=reconcile_approved_profiles(settings.DOMAIN_DATABASE,apply=options['apply'])
        except (ValueError,OSError) as exc:raise CommandError(str(exc)) from exc
        self.stdout.write(json.dumps(result,indent=2))
