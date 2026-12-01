import unittest,json
from unittest.mock import patch
import booking,core,patient_sms,appointment_slots,test_booking

class PatientSMSTests(unittest.TestCase):
 setUpFixture=test_booking.BookingTests.setUp
 tearDownFixture=test_booking.BookingTests.tearDown
 verify_email=test_booking.BookingTests.verify_email
 verify_phone=test_booking.BookingTests.verify_phone
 create=test_booking.BookingTests.create
 def setUp(self):
  self.setUpFixture();patient_sms.initialize(self.db)
  self.enabled=patch('patient_sms.enabled',return_value=True);self.enabled.start()
 def tearDown(self):self.enabled.stop();self.tearDownFixture()
 def events(self):
  with booking.connection(self.db) as db:return [dict(row) for row in db.execute('SELECT * FROM patient_sms_outbox ORDER BY created').fetchall()]
 def test_submission_confirmation_and_decline_are_queued_once_with_details(self):
  first=self.create();self.assertEqual(self.create()['id'],first['id'])
  with booking.connection(self.db,write=True) as db:
   row=booking.get_row(db,first['id']);appointment_slots.update(db,row,'scheduled',{'preferred_index':0})
   appointment_slots.update(db,booking.get_row(db,first['id']),'scheduled',{'preferred_index':0})
  second=self.create({**self.data,'idempotency_key':'second','exam':'Shoulder'})
  with booking.connection(self.db,write=True) as db:appointment_slots.update(db,booking.get_row(db,second['id']),'unable',reason='no_openings')
  rows=self.events();self.assertEqual([row['event'] for row in rows],['submitted','confirmed','submitted','declined'])
  bodies=[booking.unpack(row)['body'] for row in rows]
  self.assertIn('Appointment confirmed',bodies[1]);self.assertIn('Morning',bodies[1]);self.assertIn('No openings available',bodies[3])
  for row,body in zip(rows,bodies):
   self.assertIn('Synthetic Imaging',body);self.assertIn('/#login',body);self.assertIn('My requests',body)
   self.assertNotIn(self.data['phone'],row['payload']);self.assertNotIn(body,row['payload'])
 def test_worker_accepts_once_and_does_not_replay_uncertain_sends(self):
  self.create()
  with patch('patient_sms.configuration',return_value={}),patch('patient_sms.send',return_value='SM'+'1'*32) as send:
   self.assertEqual(patient_sms.process(self.db)['accepted'],1)
   self.assertEqual(patient_sms.process(self.db)['accepted'],0);send.assert_called_once()
  self.create({**self.data,'idempotency_key':'second','exam':'Other'})
  with patch('patient_sms.configuration',return_value={}),patch('patient_sms.send',side_effect=patient_sms.SendFailure('timeout',True)) as send:
   self.assertEqual(patient_sms.process(self.db)['uncertain'],1);patient_sms.process(self.db);send.assert_called_once()
 def test_provider_optout_failure_is_not_retried_and_rollback_does_not_queue(self):
  first=self.create()
  with patch('patient_sms.configuration',return_value={}),patch('patient_sms.send',side_effect=patient_sms.SendFailure('21610')) as send:
   self.assertEqual(patient_sms.process(self.db)['failed'],1);patient_sms.process(self.db);send.assert_called_once()
  try:
   with booking.connection(self.db,write=True) as db:
    patient_sms.enqueue(db,booking.get_row(db,first['id']),'declined');raise RuntimeError('rollback')
  except RuntimeError:pass
  self.assertEqual(len(self.events()),1)
 def test_admin_sender_requires_country_code(self):
  from api.admin import TwilioConfigurationForm
  form=TwilioConfigurationForm(data={'sms_from':'5551234567','status_sms_enabled':True})
  self.assertFalse(form.is_valid());self.assertIn('sms_from',form.errors)

 def test_transport_uses_saved_sender_and_messaging_api(self):
  from unittest.mock import MagicMock
  from urllib.parse import parse_qs
  values={'api_key_sid':'SK'+'1'*32,'api_key_secret':'test-secret','account_sid':'AC'+'2'*32,'sender':'+15551234567'}
  response=MagicMock();response.__enter__.return_value.read.return_value=json.dumps({'sid':'SM'+'3'*32,'status':'queued'}).encode()
  with patch('patient_sms.build_opener') as opener:
   opener.return_value.open.return_value=response
   self.assertEqual(patient_sms.send('+15557654321','Status update',values),'SM'+'3'*32)
   request=opener.return_value.open.call_args.args[0]
   self.assertIn('/Messages.json',request.full_url)
   self.assertEqual(parse_qs(request.data.decode()),{'To':['+15557654321'],'From':['+15551234567'],'Body':['Status update']})
 def test_configuration_reuses_saved_credentials_without_verify_service(self):
  values={'api_key_sid':'SK'+'1'*32,'api_key_secret':'test-secret','account_sid':'AC'+'2'*32,'sms_from':'+15551234567'}
  with patch('admin_settings.twilio_configuration',return_value=values):
   self.assertEqual(patient_sms.configuration()['sender'],'+15551234567')
