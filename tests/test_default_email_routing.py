import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import booking,core
import test_booking

class DefaultEmailRoutingTests(unittest.TestCase):
 setUp=test_booking.BookingTests.setUp
 tearDown=test_booking.BookingTests.tearDown
 verify_email=test_booking.BookingTests.verify_email
 verify_phone=test_booking.BookingTests.verify_phone
 create=test_booking.BookingTests.create
 def test_switch_updates_directory_open_request_and_invalidates_old_clinic_sessions(self):
  from center_pro.email_views import publish_default
  item=self.create()
  with booking.connection(self.db,write=True) as db:
   db.execute('UPDATE booking_requests SET otp_hash=?,otp_expires=?,clinic_session_hash=?,clinic_session_expires=? WHERE id=?',('old-code',9999999999,'old-session',9999999999,item['id']))
   with patch('center_pro.email_views.DomainConnection',return_value=db):
    publish_default(SimpleNamespace(directory_key='clinic-1'),'new@example.test')
   current=booking.resolve_center(db,'clinic-1')
   self.assertEqual(current['email'],'new@example.test');self.assertTrue(current['default_email_managed'])
   self.assertEqual(booking.request_recipient(current),'new@example.test')
   row=booking.get_row(db,item['id']);payload=booking.unpack(row)
   self.assertEqual(booking.delivery_address(payload),'new@example.test')
   self.assertIsNone(row['otp_hash']);self.assertIsNone(row['clinic_session_hash'])
   self.assertEqual(db.execute('SELECT email_hash FROM center_request_routes WHERE request_id=?',(item['id'],)).fetchone()['email_hash'],booking.digest('new@example.test'))
