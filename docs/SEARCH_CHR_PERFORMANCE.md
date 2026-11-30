# Search and CHR performance

Directory SQL excludes import evidence before transferring and decoding public card payloads. Stored source evidence is preserved. Immutable directory snapshots are retained for five minutes; the active batch is checked on every request, so publishing a new batch invalidates the snapshot immediately.

Public CHR responses use a bounded 60-second worker cache. Concurrent identical reads share one query. Keys include database source and all comparison/location filters. Failed reads are not cached. Ohio reuses the existing bounded PostgreSQL pool. Range aggregation avoids correlated per-row minimum subqueries while retaining strict threshold filtering and original maximums. Public CHR responses support gzip.

The browser reuses identical search responses for 15 seconds and CHR responses for 60 seconds. Concurrent identical reads share a request; responses are copied for each caller. Session changes and non-search writes invalidate these caches, including pending fills. Account, OTP and booking responses are never cached by this feature.

Deploy both repositories. Restart myselfpay-backend.service after pulling backend main. No migration or data reimport is required. Restart workers after directly importing CHR data to clear worker caches immediately; otherwise new CHR data appears after at most 60 seconds. Browser CHR results may remain cached for another 60 seconds; reload clears the browser cache.

Validation: 190 frontend tests and production build; 39 backend tests (one isolated PostgreSQL integration test skipped). Production latency must be measured after deployment; local tests do not establish AWS response times.
