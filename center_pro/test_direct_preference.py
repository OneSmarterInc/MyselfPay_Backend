from datetime import timedelta
from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIRequestFactory,force_authenticate
from unittest.mock import patch
from .models import Center,Membership,BookingRequest,WorkingHours,AuditEvent
from .views import SlotsView,ConfirmView,RequestView
from .services import confirm_preference,Conflict

class DirectPreferenceTests(TestCase):
 def setUp(self):
  self.center=Center.objects.create(name='Synthetic test',timezone='America/New_York')
  self.user=get_user_model().objects.create_user(username='owner')
  self.member=Membership.objects.create(user=self.user,center=self.center,role='owner')
  day=(timezone.now()+timedelta(days=5)).date().isoformat()
  self.item=BookingRequest.objects.create(center=self.center,reference='TEST-DIRECT',patient_name='Synthetic patient',exam='MRI',preferred_windows=[{'date':day,'period':'morning'},{'date':day,'period':'afternoon'}])
 def view(self,view,data=None):
  factory=APIRequestFactory();request=factory.post('/',data,format='json') if data is not None else factory.get('/',{'booking_id':self.item.pk})
  force_authenticate(request,self.user)
  return view.as_view()(request,center_id=self.center.pk,**({'booking_id':self.item.pk} if view!=SlotsView else {}))
 def test_owner_and_staff_can_select_without_hours_or_exact_slot(self):
  for role in ['owner','staff']:
   self.member.role=role;self.member.save()
   response=self.view(SlotsView)
   self.assertEqual(response.status_code,200)
   self.assertTrue(response.data[0]['direct_selectable']);self.assertEqual(response.data[0]['slots'],[])
  response=self.view(ConfirmView,{'preferred_index':1});self.assertEqual(response.status_code,200)
  self.item.refresh_from_db();self.assertEqual(self.item.status,'confirmed');self.assertIn('Patient preferred window:',self.item.slot.resource)
  self.assertEqual(self.view(RequestView).data['confirmed_appointment']['kind'],'window')
 def test_retry_no_duplicate_and_change_rejected(self):
  for _ in range(2):confirm_preference(user=self.user,center_id=self.center.pk,booking_id=self.item.pk,preferred_index=0)
  self.assertEqual(AuditEvent.objects.filter(action='appointment.preference_confirmed').count(),1)
  with self.assertRaises(Conflict):confirm_preference(user=self.user,center_id=self.center.pk,booking_id=self.item.pk,preferred_index=1)
 def test_bad_index_closed_or_expired_rejected(self):
  self.assertEqual(self.view(ConfirmView,{'preferred_index':8}).status_code,400)
  self.assertEqual(self.view(ConfirmView,{'preferred_index':0,'slot_id':1}).status_code,400)
  self.item.status='closed';self.item.save();self.assertEqual(self.view(ConfirmView,{'preferred_index':0}).status_code,409)
  self.item.status='pending';self.item.preferred_windows=[{'date':'2020-01-01','period':'morning'}];self.item.save()
  self.assertFalse(self.view(SlotsView).data[0]['direct_selectable'])
  self.assertEqual(self.view(ConfirmView,{'preferred_index':0}).status_code,400)
 def test_other_center_user_cannot_confirm(self):
  other=get_user_model().objects.create_user(username='other')
  from rest_framework.exceptions import PermissionDenied
  with self.assertRaises(PermissionDenied):confirm_preference(user=other,center_id=self.center.pk,booking_id=self.item.pk,preferred_index=0)
 def test_exact_slot_confirmation_remains_separate(self):
  response=self.view(ConfirmView,{'slot_id':99999})
  self.assertEqual(response.status_code,404)

 def test_linked_request_records_original_period_not_an_invented_exact_time(self):
  from .integration import confirm_existing_preference
  self.center.directory_key='synthetic-center';self.center.save();self.item.legacy_id='legacy-synthetic';self.item.save()
  preference=self.item.preferred_windows[0];row={'status':'requested'}
  with patch('center_pro.integration.DomainConnection',return_value='synthetic-db'),patch('booking.get_row',return_value=row),patch('booking.unpack',return_value={'clinic_id':'synthetic-center','slots':[preference]}),patch('appointment_slots.update',return_value=row) as update,patch('booking_chat.enqueue'):
   confirm_existing_preference(self.item,0,preference)
   update.assert_called_once_with('synthetic-db',row,'scheduled',{'preferred_index':0})
