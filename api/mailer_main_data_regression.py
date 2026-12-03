import json,tempfile
from pathlib import Path
from unittest.mock import patch
from django.test import TestCase,override_settings
from django.utils import timezone
from api.models import MailerContact,MailerCampaign,MailerMessage,MailerReply,MailerSuppression
import core,admin_mailer

class MainDataMailerTests(TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.path=str(Path(self.temp.name)/'main.sqlite3');self.config=override_settings(DOMAIN_DATABASE=self.path);self.config.enable();self.addCleanup(self.config.disable)
  core.initialize(self.path)
  with core.connect(self.path) as db:
   db.executescript((core.ROOT/'ops/myselfpay-main-data.sql').read_text(encoding='utf-8-sig'))
   db.execute("INSERT INTO settings VALUES('directory-source','myselfpay_main_data')")
   db.execute("INSERT INTO settings VALUES('active_batch','main-batch')")
   db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',('main-batch','mainhash','myselfpay_main_data',100,'published','{}'))
   for key,email in [('first','shared@example.test'),('second','shared@example.test'),('third','first@example.test; second@example.test'),('invalid','not found'),('missing',None)]:
    db.execute('INSERT INTO myselfpay_main_data(record_key,entry_key,center_name,center_state,center_email) VALUES(?,?,?,?,?)',(key,key,key+' center','Ohio OH',email))
    db.execute('INSERT INTO entries VALUES(?,?,?,?)',('main-batch',key,key,json.dumps({'name':key,'email':'stale@example.test'})))
 def test_main_table_is_source_and_shared_addresses_remain_separate_centers(self):
  self.assertEqual(admin_mailer.sync_contacts(),3)
  self.assertEqual(MailerContact.objects.filter(active=True,email='shared@example.test').count(),2)
  self.assertEqual(MailerContact.objects.get(center_key='third').email,'first@example.test')
  self.assertFalse(MailerContact.objects.filter(email='stale@example.test').exists())
 def test_refresh_preserves_history_ids_and_unsubscribe(self):
  admin_mailer.sync_contacts();contact=MailerContact.objects.get(center_key='first');pk=contact.pk
  campaign=MailerCampaign.objects.create(subject='Test',body='Test',selection='all',reply_to='reply@example.test',created_by='reviewer')
  message=MailerMessage.objects.create(campaign=campaign,contact=contact,email=contact.email,center_names='Test center',position=1,message_id='history@example.test',state='sent')
  reply=MailerReply.objects.create(message=message,identity='identity',sender=contact.email,subject='Reply',body_encrypted='not-read',received_at=timezone.now())
  MailerSuppression.objects.create(email=contact.email)
  admin_mailer.sync_contacts()
  self.assertEqual(MailerContact.objects.get(center_key='first').pk,pk)
  self.assertTrue(MailerMessage.objects.filter(pk=message.pk).exists());self.assertTrue(MailerReply.objects.filter(pk=reply.pk).exists())
  self.assertEqual(admin_mailer.mailer_contacts().count(),1)
  self.assertEqual(admin_mailer.mailer_contacts(audience='unsubscribed').count(),2)
 def test_same_batch_skips_resync_and_new_batch_refreshes(self):
  admin_mailer.refresh_main_contacts_if_needed()
  with patch('admin_mailer.sync_contacts') as sync:
   admin_mailer.refresh_main_contacts_if_needed();sync.assert_not_called()
  with core.connect(self.path) as db:db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?)',('new-batch','newhash','myselfpay_main_data',200,'published','{}'))
  with patch('admin_mailer.sync_contacts') as sync:
   admin_mailer.refresh_main_contacts_if_needed();sync.assert_called_once()
 def test_email_parser_does_not_create_multiple_recipients(self):
  self.assertEqual(admin_mailer.directory_email('Name <first@example.test>; second@example.test'),'first@example.test')
  self.assertEqual(admin_mailer.directory_email('null'),'')
  self.assertEqual(admin_mailer.directory_email('not-an-email'),'')
