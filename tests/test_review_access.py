import hashlib,os,tempfile,time,types,unittest,sys
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
import core,booking,booking_phone,review_access,phone_accounts,account_forget

class ReviewAccessTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.db=str(Path(self.temp.name)/'test.db')
  self.code='739184';self.env=patch.dict(os.environ,{'BOOKING_ENCRYPTION_KEY':Fernet.generate_key().decode(),'APP_REVIEW_ENABLED':'1','APP_REVIEW_CODE_SHA256':hashlib.sha256(self.code.encode()).hexdigest(),'APP_REVIEW_EXPIRES':str(time.time()+86400)});self.env.start()
  # Only spatial initialization is unrelated to these isolated account tests.
  with patch.dict(sys.modules,{'spatial':types.SimpleNamespace(initialize=lambda db:None)}):core.initialize(self.db)
  with core.connect(self.db) as db:
   db.executescript(Path('ops/booking-phone.sql').read_text());db.executescript(Path('ops/booking-schema.sql').read_text());db.executescript(__import__('mobile_accounts').SCHEMA)
 def tearDown(self):self.env.stop();self.temp.cleanup()
 def register(self,phone='+12025550147'):
  data={'phone':phone,'intent':'register','name':'Review Test'}
  with patch('booking_sms.configuration',side_effect=AssertionError('SMS must not be used')),patch('booking_sms.send_code',side_effect=AssertionError('SMS must not be sent')):
   issued=phone_accounts.issue(self.db,data)
   return phone_accounts.finish(self.db,{**data,**issued,'code':self.code})
 def test_register_login_and_delete_reviewer_without_sms(self):
  member=self.register()['member'];data={'phone':'+12025550147','intent':'login'}
  issued=phone_accounts.issue(self.db,data)
  result=phone_accounts.finish(self.db,{**data,**issued,'code':self.code});self.assertEqual(result['member']['id'],member['id'])
  issued=account_forget.issue(self.db,member['id'])
  self.assertTrue(account_forget.forget(self.db,member['id'],issued['verification_id'],self.code)['deleted'])
  with core.connect(self.db) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM members').fetchone()[0],0)
 def test_disabled_expired_invalid_and_non_review_phone_fail_closed(self):
  owner='mobile-auth:register:setup';phone='+12025550147'
  for changes in [{'APP_REVIEW_ENABLED':'0'},{'APP_REVIEW_EXPIRES':'0'},{'APP_REVIEW_EXPIRES':str(time.time()+61*86400)},{'APP_REVIEW_CODE_SHA256':'bad'}]:
   with patch.dict(os.environ,changes):self.assertIsNone(review_access.configuration(phone,owner))
  self.assertIsNone(review_access.configuration('+16145550142',owner))
  self.assertIsNone(review_access.configuration(phone,'registration:anything'))
 def test_normal_phone_still_uses_real_sms(self):
  with patch('booking_sms.configuration',return_value={}),patch('booking_sms.send_code',return_value='VE-test') as send:
   issued=booking_phone.request_code(self.db,'mobile-auth:register:normal','+16145550142')
   send.assert_called_once_with('+16145550142')
  with patch('booking_sms.check_code',return_value=False) as check:
   with self.assertRaises(booking.BookingError):booking_phone.verify_code(self.db,'mobile-auth:register:normal',issued['verification_id'],self.code)
   check.assert_called_once_with('VE-test',self.code)
 def test_wrong_code_attempts_replay_and_rotation(self):
  owner='mobile-auth:register:test';issued=booking_phone.request_code(self.db,owner,'+12025550147')
  for _ in range(5):
   with self.assertRaises(booking.BookingError):booking_phone.verify_code(self.db,owner,issued['verification_id'],'000000')
  with self.assertRaises(booking.BookingError):booking_phone.verify_code(self.db,owner,issued['verification_id'],self.code)
  issued=booking_phone.request_code(self.db,owner,'+12025550148')
  with patch.dict(os.environ,{'APP_REVIEW_CODE_SHA256':hashlib.sha256(b'918273').hexdigest()}):
   with self.assertRaises(booking.BookingError):booking_phone.verify_code(self.db,owner,issued['verification_id'],self.code)
  checked=booking_phone.verify_code(self.db,owner,issued['verification_id'],self.code)
  with self.assertRaises(booking.BookingError):booking_phone.verify_code(self.db,owner,issued['verification_id'],self.code)
 def test_wrong_owner_and_changed_phone_rejected(self):
  data={'phone':'+12025550147','intent':'register','name':'Reviewer'};issued=phone_accounts.issue(self.db,data)
  with self.assertRaises(booking.BookingError):phone_accounts.finish(self.db,{**data,**issued,'phone':'+12025550148','code':self.code})
  with core.connect(self.db) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM members').fetchone()[0],0)
