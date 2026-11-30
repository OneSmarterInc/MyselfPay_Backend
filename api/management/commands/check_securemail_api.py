from django.core.management.base import BaseCommand

class Command(BaseCommand):
    help = 'Report retirement of the Secure Mail integration without network access.'
    def handle(self, *args, **options):
        self.stdout.write('Secure Mail integration removed. Website email uses existing SMTP.')
