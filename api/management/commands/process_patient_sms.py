import json,time
from django.conf import settings
from django.core.management.base import BaseCommand,CommandError
import core,patient_sms

class Command(BaseCommand):
 help='Inspect patient status SMS queue; --send sends queued notifications.'
 def add_arguments(self,parser):
  parser.add_argument('--watch',action='store_true');parser.add_argument('--send',action='store_true');parser.add_argument('--limit',type=int,default=25)
 def handle(self,**options):
  if not 1<=options['limit']<=100:raise CommandError('Limit must be 1–100.')
  if options['watch']:
   from django.db import close_old_connections
   while True:
    close_old_connections()
    if patient_sms.enabled():
     try:self.stdout.write(json.dumps(patient_sms.process(settings.DOMAIN_DATABASE,options['limit'])))
     except RuntimeError as error:self.stderr.write(str(error))
    time.sleep(10)
  if options['send']:
   if not patient_sms.enabled():raise CommandError('Enable Send request status SMS in Twilio settings first.')
   try:result=patient_sms.process(settings.DOMAIN_DATABASE,options['limit'])
   except RuntimeError as error:raise CommandError(str(error))
  else:
   with core.connect(settings.DOMAIN_DATABASE) as db:result={row['state']:row['n'] for row in db.execute('SELECT state,COUNT(*) AS n FROM patient_sms_outbox GROUP BY state').fetchall()}
  self.stdout.write(json.dumps(result))
