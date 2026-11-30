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
