import json
import unittest
import booking,core,center_profile,center_portal,geo
import test_booking,test_center_portal

class CenterStateTests(unittest.TestCase):
 setUp=test_booking.BookingTests.setUp
 tearDown=test_booking.BookingTests.tearDown
 verify_email=test_booking.BookingTests.verify_email
 verify_phone=test_booking.BookingTests.verify_phone
 login=test_center_portal.CenterPortalTests.login
 def test_state_change_is_reviewed_and_moves_entry_and_offers_to_selected_state(self):
  with booking.connection(self.db,write=True) as db:
   row=db.execute('SELECT payload FROM entries WHERE entry_key=?',('clinic-1',)).fetchone()
   payload=json.loads(row['payload']);payload['states']='OH'
   db.execute('UPDATE entries SET payload=? WHERE entry_key=?',(json.dumps(payload),'clinic-1'))
   offer={'id':'state-mri','mod':'MRI','scope':'MRI','contrast':'without','type':'fixed','amount':400,'region':'OH','locations':[{'state':'OH','city':'Dayton','latitude':39.75,'longitude':-84.19,'precision':'city'}]}
   db.execute('INSERT INTO offers(batch_id,id,entry_key,amount_cents,max_cents,price_type,payload) VALUES(?,?,?,?,?,?,?)',('batch','state-mri','clinic-1',40000,None,'fixed',json.dumps(offer)))
  token,csrf=self.login()
  result=center_profile.submit(self.db,token,csrf,'clinic-1','state','CA')
  with booking.connection(self.db) as db:
   old=core.active_batch(db)
   self.assertEqual(booking.resolve_center(db,'clinic-1')['states'],'OH')
  center_profile.approve(self.db,result['saved']['id'],'reviewer')
  with booking.connection(self.db) as db:
   current=booking.resolve_center(db,'clinic-1')
   self.assertEqual(current['states'],'CA');self.assertEqual(current['locations'],[{'state':'CA','label':'California','precision':'state'}])
   self.assertEqual(current['area'],'California')
   self.assertEqual(json.loads(db.execute('SELECT payload FROM entries WHERE batch_id=? AND entry_key=?',(old,'clinic-1')).fetchone()['payload'])['states'],'OH')
   for row in db.execute('SELECT payload FROM offers WHERE batch_id=? AND entry_key=?',(core.active_batch(db),'clinic-1')).fetchall():
    offer=json.loads(row['payload']);self.assertEqual(offer['locations'][0]['state'],'CA')
  for state,expected in [('California',True),('Ohio',False)]:
   result=core.search({'location':state,'scope':'state'},self.db)
   self.assertEqual(any(row['entry']['booking_id']=='clinic-1' for row in result['offers']),expected)
 def test_all_supported_states_and_territories_validate(self):
  for name in geo.state_choices():
   code=geo.lookup(name)[0]['state'];self.assertEqual(center_profile.clean('state',code.lower()),code)
  for value in ('ZZ','National','CA;OH',''):
   with self.assertRaises(booking.BookingError):center_profile.clean('state',value)
 def test_state_update_cannot_edit_another_center(self):
  token,csrf=self.login()
  with self.assertRaises(booking.BookingError):center_profile.submit(self.db,token,csrf,'unowned','state','CA')
