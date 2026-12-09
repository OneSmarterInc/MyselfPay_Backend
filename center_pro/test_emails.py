from datetime import timedelta
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from .test_helpers import OriginClient
from .models import Center,Membership,CenterEmail,CenterEmailCheck,CenterLoginOTP
from .email_views import digest

class CenterEmailTests(TestCase):
 def test_domain_bulk_writes_share_the_email_activation_transaction(self):
  from django.db import transaction
  from .integration import DomainConnection
  from .models import AuditEvent
  db=DomainConnection()
  sql='INSERT INTO '+AuditEvent._meta.db_table+' (center_id,actor_id,action,reference,details,created_at) VALUES(?,?,?,?,?,?)'
  rows=[(self.center.pk,self.owner.pk,'test.email.bulk',ref,'{}',timezone.now()) for ref in ('first','second')]
  with self.assertRaises(RuntimeError):
   with transaction.atomic():
    db.executemany(sql,rows)
    self.assertEqual(AuditEvent.objects.filter(action='test.email.bulk').count(),2)
    raise RuntimeError('Roll back publication')
  self.assertFalse(AuditEvent.objects.filter(action='test.email.bulk').exists())

 def setUp(self):
  self.owner=get_user_model().objects.create_user(username='email-owner',email='owner@example.test')
  self.staff=get_user_model().objects.create_user(username='email-staff',email='staff@example.test')
  self.center=Center.objects.create(name='Email center',directory_key='email-center')
  self.other=Center.objects.create(name='Other center',directory_key='other-center')
  Membership.objects.create(center=self.center,user=self.owner,role='owner')
  Membership.objects.create(center=self.other,user=self.owner,role='owner')
  Membership.objects.create(center=self.center,user=self.staff,role='staff')
  self.client=OriginClient();self.client.force_authenticate(self.owner)
  self.url=f'/api/center-pro/centers/{self.center.pk}/emails'
  self.entry_patch=patch('center_pro.email_views.entry',return_value={'email':self.owner.email});self.entry_patch.start();self.addCleanup(self.entry_patch.stop)
  self.publish=patch('center_pro.email_views.publish_default');self.writer=self.publish.start();self.addCleanup(self.publish.stop)
 def request(self,action='add',**kwargs):
  with patch('booking_mail.send_message') as send:
   response=self.client.post(self.url,{'action':action,**kwargs},format='json')
  self.assertEqual(response.status_code,200,response.data)
  send.assert_called_once();self.assertTrue(send.call_args.kwargs['smtp_only'])
  code=send.call_args.args[0].get_body(preferencelist=('plain',)).get_content().split('code is: ')[1].split()[0]
  return response.data['challenge'],code
 def verify(self,challenge,code):return self.client.post(self.url+'/verify',{'challenge':challenge,'code':code},format='json')
 def test_add_requires_otp_and_inactive_email_has_no_login_membership(self):
  self.assertEqual(self.client.get(self.url).data['emails'][0]['email'],self.owner.email)
  challenge,code=self.request(email='SECOND@EXAMPLE.TEST')
  self.assertFalse(CenterEmail.objects.filter(address='second@example.test').exists())
  result=self.verify(challenge,code);self.assertEqual(result.status_code,200,result.data)
  self.assertEqual(CenterEmail.objects.filter(center=self.center).count(),2)
  self.assertTrue(CenterEmail.objects.get(address=self.owner.email).is_default)
  self.assertFalse(Membership.objects.filter(user__email='second@example.test').exists())
  self.assertEqual(self.verify(challenge,code).status_code,400)
 def test_default_switch_requires_new_otp_and_preserves_staff_and_other_center(self):
  challenge,code=self.request(email='second@example.test');self.verify(challenge,code)
  second=CenterEmail.objects.get(address='second@example.test')
  challenge,code=self.request('default',email_id=second.pk)
  self.assertTrue(Membership.objects.filter(center=self.center,user=self.owner).exists())
  result=self.verify(challenge,code);self.assertEqual(result.status_code,200,result.data)
  self.assertTrue(result.data['login_required']);self.writer.assert_called_once()
  self.assertEqual(CenterEmail.objects.filter(center=self.center,is_default=True).get().address,second.address)
  self.assertFalse(Membership.objects.filter(center=self.center,user=self.owner).exists())
  self.assertTrue(Membership.objects.filter(center=self.other,user=self.owner,role='owner').exists())
  self.assertTrue(Membership.objects.filter(center=self.center,user=self.staff,role='staff').exists())
  self.assertTrue(Membership.objects.filter(center=self.center,user__email=second.address,role='owner').exists())
  self.assertEqual(self.client.get(self.url).status_code,404)
 def test_change_default_email_activates_only_after_correct_code(self):
  old=self.client.get(self.url).data['emails'][0]
  challenge,code=self.request('change',email_id=old['id'],email='changed@example.test')
  bad='000000' if code!='000000' else '111111'
  self.assertEqual(self.verify(challenge,bad).status_code,400)
  self.assertEqual(CenterEmail.objects.get(pk=old['id']).address,self.owner.email)
  self.assertEqual(self.verify(challenge,code).status_code,200)
  self.assertEqual(CenterEmail.objects.filter(center=self.center).count(),1)
  self.assertEqual(CenterEmail.objects.get(center=self.center).address,'changed@example.test')
 def test_attempt_limit_expiry_and_actor_binding(self):
  challenge,code=self.request(email='new@example.test')
  other=get_user_model().objects.create_user(username='other-owner',email='other@example.test')
  Membership.objects.create(center=self.center,user=other,role='owner')
  self.client.force_authenticate(other);self.assertEqual(self.verify(challenge,code).status_code,400)
  self.client.force_authenticate(self.owner)
  bad='000000' if code!='000000' else '111111'
  for _ in range(5):self.assertEqual(self.verify(challenge,bad).status_code,400)
  self.assertEqual(self.verify(challenge,code).status_code,400)
  challenge,code=self.request(email='new@example.test')
  CenterEmailCheck.objects.filter(challenge_digest=digest(challenge)).update(expires_at=timezone.now()-timedelta(seconds=1))
  self.assertEqual(self.verify(challenge,code).status_code,400)
 def test_staff_cannot_manage_emails_and_other_center_target_is_rejected(self):
  self.client.force_authenticate(self.staff);self.assertEqual(self.client.get(self.url).status_code,403)
  self.assertEqual(self.client.post(self.url,{'action':'add','email':'new@example.test'},format='json').status_code,403)
  self.client.force_authenticate(self.owner)
  foreign=CenterEmail.objects.create(center=self.other,address='foreign@example.test',is_default=True,verified_at=timezone.now())
  with patch('booking_mail.send_message') as send:
   self.assertEqual(self.client.post(self.url,{'action':'default','email_id':foreign.pk},format='json').status_code,404)
  send.assert_not_called()
 def test_smtp_failure_does_not_change_default_or_leave_live_challenge(self):
  import booking_mail
  with patch('booking_mail.send_message',side_effect=booking_mail.MailUnavailable('Unavailable')):
   response=self.client.post(self.url,{'action':'add','email':'new@example.test'},format='json')
  self.assertEqual(response.status_code,503)
  self.assertFalse(CenterEmailCheck.objects.filter(used_at__isnull=True).exists())
  self.assertEqual(CenterEmail.objects.get(is_default=True).address,self.owner.email)

 def test_verified_default_overrides_old_directory_and_legacy_inbox(self):
  from center_email_policy import default_for,managed
  import booking,json
  from .integration import Result
  from unittest.mock import MagicMock
  CenterEmail.objects.create(center=self.center,address='active@example.test',is_default=True,verified_at=timezone.now())
  db=MagicMock();db.execute.return_value.fetchone.return_value={'payload':json.dumps({'email':'outdated@example.test','appointment_email_approved':True})}
  with patch('core.active_batch',return_value='active'):
   result=booking.resolve_center(db,self.center.directory_key)
  self.assertEqual(result['email'],'active@example.test')
  self.assertTrue(result['default_email_managed'])
  self.assertTrue(managed([{'id':self.center.directory_key}]))
  self.assertEqual(default_for(self.center.directory_key),'active@example.test')

 def test_missing_csrf_cannot_issue_email_otp(self):
  client=OriginClient(enforce_csrf_checks=True);client.force_login(self.owner)
  session=client.session;session['center_pro_verified_user']=self.owner.pk;session.save()
  with patch('booking_mail.send_message') as send:
   response=client.post(self.url,{'action':'add','email':'blocked@example.test'},format='json')
  self.assertEqual(response.status_code,403);send.assert_not_called()

 def test_owner_can_delete_inactive_email_but_cannot_delete_default(self):
  self.client.get(self.url)
  inactive=CenterEmail.objects.create(center=self.center,address='inactive@example.test',verified_at=timezone.now())
  challenge,code=self.request('default',email_id=inactive.pk)
  response=self.client.delete(self.url,{'email_id':inactive.pk},format='json')
  self.assertEqual(response.status_code,200,response.data)
  self.assertFalse(CenterEmail.objects.filter(pk=inactive.pk).exists())
  self.assertEqual(self.verify(challenge,code).status_code,400)
  default=CenterEmail.objects.get(center=self.center,is_default=True)
  self.assertEqual(self.client.delete(self.url,{'email_id':default.pk},format='json').status_code,400)
  self.assertTrue(CenterEmail.objects.filter(pk=default.pk).exists())
  foreign=CenterEmail.objects.create(center=self.other,address='other@example.test',verified_at=timezone.now())
  self.assertEqual(self.client.delete(self.url,{'email_id':foreign.pk},format='json').status_code,404)
  self.client.force_authenticate(self.staff)
  self.assertEqual(self.client.delete(self.url,{'email_id':default.pk},format='json').status_code,403)
