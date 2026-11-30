import json
import unittest
import booking,core,center_portal,center_price_apply
import test_booking,test_center_portal

class CustomExamTests(unittest.TestCase):
 setUp=test_booking.BookingTests.setUp
 tearDown=test_booking.BookingTests.tearDown
 verify_email=test_booking.BookingTests.verify_email
 verify_phone=test_booking.BookingTests.verify_phone
 login=test_center_portal.CenterPortalTests.login
 def test_custom_exam_all_protocol_prices_publish_and_reload(self):
  token,csrf=self.login()
  rows=[{'exam':'PET/CT','amount':str(amount),'price_type':'fixed','contrast':contrast,'interpretation_included':'yes'} for contrast,amount in [('without',350),('with',450),('either',400),('unknown',300)]]
  saved=center_portal.submit_prices(self.db,token,csrf,'clinic-1',rows,True)['saved']
  self.assertEqual(len(saved),4)
  self.assertFalse(center_portal.dashboard(self.db,token)['live_prices'])
  for row in saved:center_price_apply.approve(self.db,row['id'],'reviewer')
  live=center_portal.dashboard(self.db,token)['live_prices']
  self.assertEqual({(p['exam'],p['contrast'],p['amount_cents']) for p in live},{('PET/CT','without',35000),('PET/CT','with',45000),('PET/CT','either',40000),('PET/CT','unknown',30000)})
  with core.connect(self.db) as db:
   payload=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(core.active_batch(db),'clinic-1')).fetchone()['payload'])
  self.assertIn('PET/CT without contrast',payload['other']);self.assertIn('PET/CT with contrast',payload['other'])
 def test_ultrasound_can_have_a_with_contrast_price(self):
  token,csrf=self.login()
  saved=center_portal.submit_prices(self.db,token,csrf,'clinic-1',[{'exam':'Ultrasound','amount':'200','price_type':'fixed','contrast':'with','interpretation_included':'unknown'}],True)['saved'][0]
  center_price_apply.approve(self.db,saved['id'],'reviewer')
  self.assertEqual(center_portal.dashboard(self.db,token)['live_prices'][0]['contrast'],'with')
 def test_exam_validation_and_confirmation_are_preserved(self):
  from api.serializers import CenterPriceSerializer
  item={'exam':'Mammogram','amount':'250','contrast':'unknown'}
  form=CenterPriceSerializer(data={'id':'clinic-1','consent':True,'prices':[item]});self.assertTrue(form.is_valid(),form.errors)
  bad=CenterPriceSerializer(data={'id':'clinic-1','consent':True,'prices':[{**item,'exam':'<script>'}]});self.assertFalse(bad.is_valid())
  token,csrf=self.login()
  with self.assertRaises(booking.BookingError):center_portal.submit_prices(self.db,token,csrf,'clinic-1',[item],False)

 def test_remove_price_publishes_immediately_and_withdraws_matching_pending(self):
  token,csrf=self.login()
  price=lambda exam,contrast,amount:{'exam':exam,'amount':amount,'price_type':'fixed','contrast':contrast,'interpretation_included':'unknown'}
  saved=center_portal.submit_prices(self.db,token,csrf,'clinic-1',[price('MRI','without','400'),price('MRI','with','500'),price('PET/CT','unknown','800')],True)['saved']
  for row in saved:center_price_apply.approve(self.db,row['id'],'reviewer')
  before=center_portal.dashboard(self.db,token)['live_prices']
  removed=next(row for row in before if row['exam']=='MRI' and row['contrast']=='without')
  pending=center_portal.submit_prices(self.db,token,csrf,'clinic-1',[price('MRI','without','450')],True)['saved'][0]
  with core.connect(self.db) as db:previous=core.active_batch(db)
  center_portal.remove_prices(self.db,token,csrf,'clinic-1',[removed['id']],[])
  live=center_portal.dashboard(self.db,token)['live_prices']
  self.assertEqual({(row['exam'],row['contrast']) for row in live},{('MRI','with'),('PET/CT','unknown')})
  with core.connect(self.db) as db:
   self.assertEqual(db.execute('SELECT status FROM center_price_submissions WHERE id=?',(pending['id'],)).fetchone()['status'],'replaced')
   center=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(core.active_batch(db),'clinic-1')).fetchone()['payload'])
   self.assertNotIn('$400',center['mri']);self.assertIn('$500',center['mri'])
   self.assertIsNotNone(db.execute('SELECT id FROM offers WHERE batch_id=? AND id=?',(previous,removed['id'])).fetchone())
  with self.assertRaises(center_price_apply.PriceError):center_price_apply.approve(self.db,pending['id'],'reviewer')
 def test_remove_last_price_and_pending_only_and_reject_foreign_or_bad_csrf(self):
  token,csrf=self.login()
  item={'exam':'CT','amount':'200','price_type':'fixed','contrast':'unknown','interpretation_included':'unknown'}
  saved=center_portal.submit_prices(self.db,token,csrf,'clinic-1',[item],True)['saved'][0]
  center_portal.remove_prices(self.db,token,csrf,'clinic-1',[],[saved['id']])
  with self.assertRaises(center_price_apply.PriceError):center_price_apply.approve(self.db,saved['id'],'reviewer')
  saved=center_portal.submit_prices(self.db,token,csrf,'clinic-1',[item],True)['saved'][0];center_price_apply.approve(self.db,saved['id'],'reviewer')
  offer=center_portal.dashboard(self.db,token)['live_prices'][0]
  for key,code,ids in [('other',csrf,[offer['id']]),('clinic-1','wrong',[offer['id']]),('clinic-1',csrf,['foreign'])]:
   with self.assertRaises(booking.BookingError):center_portal.remove_prices(self.db,token,code,key,ids,[])
  center_portal.remove_prices(self.db,token,csrf,'clinic-1',[offer['id']],[])
  self.assertEqual(center_portal.dashboard(self.db,token)['live_prices'],[])
  with core.connect(self.db) as db:
   center=json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(core.active_batch(db),'clinic-1')).fetchone()['payload'])
   self.assertEqual(center['ct'],'')
