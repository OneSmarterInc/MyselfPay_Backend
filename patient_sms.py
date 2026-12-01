"""Durable patient status SMS. Provider calls only run in the background worker."""
import base64,json,os,re,secrets,time
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode
from urllib.request import Request,build_opener
import booking,core
from booking_sms import NoRedirect,error_code

SCHEMA="""CREATE TABLE IF NOT EXISTS patient_sms_outbox (
 id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES booking_requests(id) ON DELETE CASCADE,
 event TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
 created DOUBLE PRECISION NOT NULL, last_attempt DOUBLE PRECISION, provider_sid TEXT,
 error_code TEXT NOT NULL DEFAULT '', UNIQUE(request_id,event)
);
CREATE INDEX IF NOT EXISTS patient_sms_pending ON patient_sms_outbox(state,created);
"""

def initialize(path):
 with core.connect(path) as db:db.executescript(SCHEMA)

def enabled():
 if os.getenv('PATIENT_SMS_ENABLED','').lower() in ('1','true','yes'):return True
 from django.apps import apps
 if not apps.ready:return False
 from api.models import TwilioConfiguration
 return TwilioConfiguration.objects.filter(pk=1,status_sms_enabled=True).exists()

def configuration():
 from admin_settings import twilio_configuration
 values=twilio_configuration()
 sender=values.get('sms_from','').strip()
 if not re.fullmatch(r'AC[0-9a-fA-F]{32}',values.get('account_sid','')) or not re.fullmatch(r'SK[0-9a-fA-F]{32}',values.get('api_key_sid','')) or not values.get('api_key_secret') or not re.fullmatch(r'\+[1-9][0-9]{7,14}',sender):
  raise RuntimeError('Configure Twilio Account SID, API key/secret and SMS sender number before sending status SMS.')
 return {**values,'sender':sender}

def enqueue(db,row,event,base_url='',details=None):
 if not enabled():return
 payload=booking.unpack(row)
 phone=payload.get('phone','')
 if not re.fullmatch(r'\+[1-9][0-9]{7,14}',phone):return
 if not base_url:
  from django.conf import settings
  base_url=settings.FRONTEND_ORIGIN
 center=str(payload.get('clinic_name') or payload.get('center_name') or 'the facility')[:160]
 # Directory payloads use clinic_name; retain only necessary status details.
 title={'submitted':'Request received','confirmed':'Appointment confirmed','declined':'Request could not be scheduled'}[event]
 body=f"MySelfPay: {title}. {center}. Reference {row['id']}."
 exam=' '.join(str(payload.get(key) or '') for key in ('service','exam')).strip()
 if exam:body+=' Exam: '+exam[:120]+'.'
 if event=='submitted':body+=' The facility will contact you to confirm a time.'
 elif event=='confirmed':
  import appointment_slots
  body+=' '+appointment_slots.label(payload.get('approved_slot'))
  if details and details.get('ends_at'):
   from datetime import datetime
   from zoneinfo import ZoneInfo
   end=datetime.fromisoformat(details['ends_at']).astimezone(ZoneInfo(payload['timezone']))
   body+='; ends '+end.strftime('%I:%M %p').lstrip('0')
 elif event=='declined':
  reasons={'no_openings':'No openings available.','not_offered':'This exam is not offered.','other':'The facility could not schedule this request.'}
  body+=' '+reasons.get(payload.get('closed_reason'),'Contact the facility for details.')
 body+=' Log in to check My requests: '+base_url.rstrip('/')+'/#login\nReply STOP to opt out.'
 encrypted=booking.pack({'phone':phone,'body':body})
 db.execute("INSERT INTO patient_sms_outbox(id,request_id,event,payload,state,created) VALUES(?,?,?,?,'queued',?) ON CONFLICT(request_id,event) DO NOTHING",(secrets.token_urlsafe(24),row['id'],event,encrypted,time.time()))

class SendFailure(Exception):
 def __init__(self,code,uncertain=False):self.code=str(code);self.uncertain=uncertain

def send(phone,body,values):
 auth=base64.b64encode((values['api_key_sid']+':'+values['api_key_secret']).encode()).decode()
 url='https://api.twilio.com/2010-04-01/Accounts/'+values['account_sid']+'/Messages.json'
 request=Request(url,data=urlencode({'To':phone,'From':values['sender'],'Body':body}).encode(),headers={'Authorization':'Basic '+auth,'Content-Type':'application/x-www-form-urlencoded'})
 try:
  with build_opener(NoRedirect()).open(request,timeout=12) as response:result=json.loads(response.read(65536))
 except HTTPError as exc:raise SendFailure(error_code(exc) or exc.code,uncertain=exc.code>=500) from None
 except (URLError,OSError,ValueError):raise SendFailure('transport_unknown',uncertain=True) from None
 sid=result.get('sid','')
 if not re.fullmatch(r'SM[0-9a-fA-F]{32}',sid):raise SendFailure('response_unknown',uncertain=True)
 if result.get('status') in ('failed','undelivered','canceled'):raise SendFailure(result.get('error_code') or 'rejected')
 return sid

def process(path,limit=25):
 values=configuration()
 counts={'accepted':0,'failed':0,'uncertain':0}
 with booking.connection(path,write=True) as db:
  # A crashed sender may have reached Twilio: never automatically replay it.
  db.execute("UPDATE patient_sms_outbox SET state='uncertain',error_code='worker_interrupted' WHERE state='sending' AND last_attempt<?",(time.time()-300,))
  ids=[row['id'] for row in db.execute("SELECT id FROM patient_sms_outbox WHERE state='queued' ORDER BY created,id LIMIT ?",(limit,)).fetchall()]
 for ident in ids:
  with booking.connection(path,write=True) as db:
   claimed=db.execute("UPDATE patient_sms_outbox SET state='sending',last_attempt=? WHERE id=? AND state='queued'",(time.time(),ident))
   if claimed.rowcount!=1:continue
   row=db.execute('SELECT payload FROM patient_sms_outbox WHERE id=?',(ident,)).fetchone()
   payload=booking.unpack(row)
  try:sid=send(payload['phone'],payload['body'],values)
  except SendFailure as exc:
   state='uncertain' if exc.uncertain else 'failed';counts[state]+=1
   with booking.connection(path,write=True) as db:db.execute('UPDATE patient_sms_outbox SET state=?,error_code=? WHERE id=?',(state,exc.code,ident))
  else:
   counts['accepted']+=1
   with booking.connection(path,write=True) as db:db.execute("UPDATE patient_sms_outbox SET state='sent',provider_sid=? WHERE id=?",(sid,ident))
 return counts
