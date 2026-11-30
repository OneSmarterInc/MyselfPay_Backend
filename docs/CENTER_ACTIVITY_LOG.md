# Center activity log

Center logs default to 10 records per page and support 10 or 20 rows. From/To dates filter all activity before pagination, in the center timezone. The selected end date includes the complete local day, including timezone/DST boundaries. Invalid or reversed ranges return a validation error.

The interface displays the affected staff name/email, who performed the action, and available old/new values and price-change reasons. New access assignment/revocation events store staff identity snapshots, so removing a membership no longer removes identity from its history. New verified-email/default events also retain their address and before/after values. Existing active membership references can resolve to their staff identities. Deleted historical memberships with no saved identity cannot be reconstructed and are shown as unrecorded older identities, never guessed.

All reads, identity resolution, counts and filters remain center scoped. Existing profile/price/contact timelines remain in the log. No historical event is deleted or rewritten.

Deployment: pull backend main, run python manage.py migrate --noinput, restart myselfpay-backend.service, then deploy frontend main. Validation: 30 backend activity/staff/owner/email tests, 190 frontend tests, production build, and desktop/mobile browser checks for 10 rows, date filter parameters and staff identity display.
