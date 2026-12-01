from contextlib import nullcontext
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from unittest.mock import patch
from django.test import TestCase
from .models import Center,WorkingHours
import booking,center_schedule

class BookingHoursTests(TestCase):
 def setUp(self):
  self.center=Center.objects.create(name='Hours test',directory_key='hours-test',timezone='America/Chicago')
  for day in range(7):WorkingHours.objects.create(center=self.center,weekday=day,opens='10:00',closes='15:30',closed=day in (2,3,6))
  self.data={'first_name':'Alex','phone':'+15555550123','timezone':'America/Chicago','service':'MRI','exam':'Knee','contrast':'unknown','consent':True}
 def date_for(self,weekday):
  day=datetime.now(ZoneInfo('America/Chicago')).date()+timedelta(days=1)
  while day.weekday()!=weekday:day+=timedelta(days=1)
  return day.isoformat()
 def test_public_options_use_saved_timezone_and_hours(self):
  with patch('booking.connection',return_value=nullcontext(object())),patch('booking.resolve_center',return_value={'name':'Hours test'}),patch('booking.price_snapshot',return_value='Ask for a price'):
   result=booking.options('unused','hours-test')
  self.assertEqual(result['timezone'],'America/Chicago')
  self.assertTrue(next(row for row in result['working_hours'] if row['weekday']==2)['closed'])
  self.assertFalse(next(row for row in result['working_hours'] if row['weekday']==5)['closed'])
 def test_closed_day_rejected_open_saturday_accepted_and_clipped(self):
  hours=center_schedule.saved('hours-test')['working_hours']
  with self.assertRaises(booking.BookingError):booking.validate({**self.data,'slots':[{'date':self.date_for(2),'period':'morning'}]},hours)
  result=booking.validate({**self.data,'slots':[{'date':self.date_for(5),'period':'morning'}]},hours)
  self.assertEqual(result['slots'][0]['date'],self.date_for(5))
  day=datetime.fromisoformat(self.date_for(5)).date()
  self.assertEqual(tuple(t.isoformat() for t in center_schedule.bounds(hours,day,'afternoon')),('12:00:00','15:30:00'))
 def test_changed_hours_immediately_change_options_and_validation(self):
  day=self.date_for(5)
  WorkingHours.objects.filter(center=self.center,weekday=5).update(closed=True)
  with self.assertRaises(booking.BookingError):booking.validate({**self.data,'slots':[{'date':day,'period':'morning'}]},center_schedule.saved('hours-test')['working_hours'])
 def test_unsaved_center_uses_legacy_defaults_and_no_overlapping_period_rejected(self):
  self.assertIsNone(center_schedule.saved('unmapped'))
  WorkingHours.objects.filter(center=self.center,weekday=5).update(opens='13:00',closes='16:00')
  hours=center_schedule.saved('hours-test')['working_hours']
  with self.assertRaises(booking.BookingError):booking.validate({**self.data,'slots':[{'date':self.date_for(5),'period':'morning'}]},hours)
