# Patient request status SMS

Deploy from /var/www/MyselfPay_Backend after pulling main:

```sh
source venv/bin/activate
python manage.py migrate --noinput
sudo systemctl restart myselfpay-backend.service
sudo bash ops/install-patient-sms.sh
```

In Django admin, open Twilio configuration. Keep the existing saved API key secret, Account SID, and Verify Service SID. Enter your SMS-capable Twilio sender number with country code in SMS sender number, enable Send request status SMS, and save. The API key must permit creating Messaging messages. FRONTEND_ORIGIN must be the public website origin.

New requests, confirmations, and center rejections queue an encrypted notification with the reference, exam, status details, and login link. Messages only queue while enabled, for requests with a recorded valid mobile number. Existing historical events are not backfilled. OTP Verify is unchanged.

Inspect counts with `python manage.py process_patient_sms`. Check the worker with `sudo journalctl -u myselfpay-patient-sms.service -n 50 --no-pager`. Provider acceptance does not guarantee handset delivery; check Twilio Messaging logs for delivery failures. Failed, opted-out, and uncertain sends are not automatically replayed, avoiding duplicate messages after a timeout. No real SMS is sent by the test suite.
