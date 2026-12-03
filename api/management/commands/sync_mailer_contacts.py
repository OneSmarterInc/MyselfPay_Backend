from django.core.management.base import BaseCommand
from api.models import MailerContact
from admin_mailer import sync_contacts,mailer_contacts
class Command(BaseCommand):
    help='Refresh Mailer contacts from the current directory source. Does not send email.'
    def handle(self,*args,**options):
        count=sync_contacts()
        self.stdout.write(f'Directory center email rows: {count}')
        self.stdout.write(f'Enabled centers: {mailer_contacts().count()}')
        self.stdout.write(f'Unsubscribed centers: {mailer_contacts(audience="unsubscribed").count()}')
