from django.db import migrations,models
class Migration(migrations.Migration):
 dependencies=[('api','0024_patient_sms_outbox')]
 operations=[migrations.AddField(model_name='twilioconfiguration',name='sms_from',field=models.CharField(max_length=16,blank=True,verbose_name='SMS sender number',help_text='Your SMS-capable Twilio number including country code, such as +15551234567.')),migrations.AddField(model_name='twilioconfiguration',name='status_sms_enabled',field=models.BooleanField(default=False,verbose_name='Send request status SMS'))]
