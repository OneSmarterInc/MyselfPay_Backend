# Immediate center price removal

Clearing a previously saved price and confirming the form sends its exact published offer IDs and pending submission IDs to `POST /api/center/remove-prices`. Existing center session/owner membership and CSRF rules apply. IDs are validated against the selected center and current published batch; stale or foreign IDs fail before mutation.

Published offers are removed in a new immutable directory batch. The previous batch remains available for rollback. Affected MRI, CT, or other-imaging price summaries are regenerated from remaining numeric offers to prevent stale source text showing withdrawn amounts. Matching pending exam/protocol submissions are withdrawn so review cannot republish them. Pending-only deletions do not create a new directory batch. Audit records include the removed prices and IDs.

New and changed nonblank amounts still use the existing consent and administrator review flow. Unchanged prices are not resubmitted. A removal-only form may clear the last price. No schema migration is required.

Deploy backend before frontend so the removal endpoint exists when users save cleared fields. Restart `myselfpay-backend.service` after pulling backend main.
