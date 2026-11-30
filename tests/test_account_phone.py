import unittest
from unittest.mock import patch
import core,booking
from tests.test_phone_only_auth import PhoneOnlyTests

class AccountPhoneTests(unittest.TestCase):
 tearDown=PhoneOnlyTests.tearDown
 post=PhoneOnlyTests.post
 issue=PhoneOnlyTests.issue
 finish=PhoneOnlyTests.finish
 def setUp(self):
  PhoneOnlyTests.setUp(self)
  result=self.finish(self.issue())
  self.member=result.json()['member']['id']
 def send_change(self,phone='+15550129999'):
  with patch('booking_sms.configuration',return_value={}),patch('booking_sms.send_code',return_value='VE'+'2'*32):
   response=self.post('account/mobile/code',{'phone':phone})
  return response
 def check_change(self,ident,phone='+15550129999',approved=True):
  with patch('booking_sms.check_code',return_value=approved):
   return self.post('account/mobile/verify',{'phone':phone,'verification_id':ident,'code':'123456'})
 def test_verified_replacement_updates_identity_and_rotates_session(self):
  ident=self.send_change().json()['verification_id']
  with core.connect(self.db) as db:self.assertEqual(db.execute('SELECT phone FROM mobile_accounts WHERE member_id=?',(self.member,)).fetchone()['phone'],'+15550128888')
  response=self.check_change(ident)
  self.assertEqual(response.status_code,200,response.content)
  self.assertEqual(response.json()['member']['phone'],'+15550129999')
  with core.connect(self.db) as db:
   self.assertEqual(db.execute('SELECT phone FROM user_accounts WHERE member_id=?',(self.member,)).fetchone()['phone'],'+15550129999')
   self.assertEqual(db.execute('SELECT COUNT(*) n FROM sessions WHERE member_id=?',(self.member,)).fetchone()['n'],1)
  self.assertEqual(self.check_change(ident).status_code,403)
  self.assertEqual(self.client.get('/api/me').status_code,200)
  self.post('logout');self.csrf=''
  self.assertEqual(self.finish(self.issue('login',phone='+15550129999')).status_code,200)
 def test_wrong_changed_expired_and_excessive_codes_do_not_replace(self):
  ident=self.send_change().json()['verification_id']
  self.assertEqual(self.check_change(ident,approved=False).status_code,400)
  self.assertEqual(self.check_change(ident,phone='+15550127777').status_code,403)
  with core.connect(self.db) as db:db.execute('UPDATE booking_phone_checks SET expires=0 WHERE id=?',(ident,))
  self.assertEqual(self.check_change(ident).status_code,410)
  ident=self.send_change().json()['verification_id']
  for _ in range(5):self.assertEqual(self.check_change(ident,approved=False).status_code,400)
  self.assertEqual(self.check_change(ident).status_code,429)
  with core.connect(self.db) as db:self.assertEqual(db.execute('SELECT phone FROM mobile_accounts WHERE member_id=?',(self.member,)).fetchone()['phone'],'+15550128888')
 def test_another_accounts_phone_cannot_be_claimed_and_other_purpose_cannot_be_used(self):
  data=self.issue(phone='+15550127777',name='Other')
  self.finish(data)
  with patch('booking_sms.send_code') as send:
   response=self.send_change('+15550128888')
   self.assertEqual(response.status_code,409,response.content)
  # A login challenge is not a mobile replacement challenge.
  login=self.issue('login',phone='+15550127777')
  self.assertEqual(self.check_change(login['verification_id'],phone='+15550126666').status_code,403)
