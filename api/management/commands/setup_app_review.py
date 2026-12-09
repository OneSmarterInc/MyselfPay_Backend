"""Create only the dedicated synthetic patient used in App Store review."""
import os
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
import core
import phone_accounts
import review_access

class Command(BaseCommand):
    help = 'Create the fictional App Review patient; leaves signup/deletion test numbers unused.'
    def handle(self, *args, **options):
        phone = '+12025550147'
        if not review_access.configuration(phone, 'mobile-auth:register:setup'):
            raise CommandError('Enable valid, expiring APP_REVIEW settings first.')
        # Obtain the operator-entered code only for this command; never log it.
        code = os.environ.get('APP_REVIEW_SETUP_CODE', '')
        if not review_access.approve(phone, 'mobile-auth:register:setup', review_access.PREFIX + os.environ['APP_REVIEW_CODE_SHA256'], code):
            raise CommandError('APP_REVIEW_SETUP_CODE does not match the configured hash.')
        path = settings.DOMAIN_DATABASE
        with core.connect(path) as db:
            ident, _ = phone_accounts.identity(db, phone)
        if ident:
            self.stdout.write('App Review patient already exists; existing account preserved.')
            return
        data = {'intent':'register','phone':phone,'name':'App Review'}
        issued = phone_accounts.issue(path,data)
        result = phone_accounts.finish(path,{**data,**issued,'code':code})
        with core.connect(path) as db:
            db.execute('DELETE FROM sessions WHERE member_id=?',(result['member']['id'],))
            db.execute('UPDATE account_zip_codes SET zip_code=? WHERE member_id=?',('45459',result['member']['id']))
        self.stdout.write('Created fictional App Review patient +1 202-555-0147. No SMS sent.')
