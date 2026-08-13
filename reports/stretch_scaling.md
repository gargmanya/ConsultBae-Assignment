# Stretch: launching the audio app to 5,000 gig workers in a weekend

## What breaks first
1. **The dev server.** `flask run` / `app.run(debug=True)` is single-threaded
   and not meant for concurrent load — the first burst of simultaneous
   submissions (e.g. a push notification going out to all 5,000 at once)
   would queue and time out. Needs a real WSGI server (gunicorn/uwsgi)
   behind nginx, with multiple workers.
2. **SQLite.** SQLite locks the whole file on writes. Fine for this
   take-home's ~100 rows; not fine for hundreds of concurrent audio
   submissions each doing an INSERT. Needs Postgres (or MySQL) with
   connection pooling.
3. **Synchronous audio processing.** Right now `analyze_audio()` (ffmpeg
   convert + numpy analysis) runs inline in the request, blocking that
   worker for the whole upload+conversion. Under load this serializes
   everything and requests start timing out well before the server is
   actually out of CPU. Needs to move to a background job queue (Celery /
   RQ / SQS+Lambda): the request just stores the raw file and returns
   immediately, a worker pool processes the analysis asynchronously.
4. **Local disk storage.** `audio_app/uploads/` on one box doesn't
   scale (disk fills up, no redundancy, can't horizontally scale the web
   tier because uploads live on one machine). Needs object storage
   (S3/GCS) with the app only storing the URL/key.
5. **Duplicate submissions.** Nothing currently stops the same person
   submitting 10 times if they retry on a flaky connection, or two
   people entering the same phone number by mistake. At scale this
   needs idempotency (e.g. a client-generated request ID) plus a
   dedupe/rate-limit per phone number.

## What I'd change before launch
- **Direct-to-storage uploads.** Have the client request a pre-signed S3
  upload URL and upload straight there, instead of proxying the audio
  file through the Flask app. Cuts server bandwidth/cost dramatically
  and removes the biggest source of slow requests.
- **Async processing pipeline.** Upload → message queue → worker pool
  does the ffmpeg conversion + metrics → writes to Postgres. The user
  gets an immediate "received" response instead of waiting on analysis.
- **Managed Postgres with a connection pooler** (e.g. PgBouncer), sized
  for the expected concurrent-write rate, not SQLite.
- **Basic autoscaling** on the web tier and worker tier — a weekend
  launch to 5,000 people is spiky, not steady load.
- **File size/type validation up front** (already capped at 25MB here,
  but at scale I'd also validate codec/duration client-side before
  upload to reject obviously broken files early rather than paying for
  storage + a failed analysis job).
- **Monitoring/alerting** on queue depth and error rate from day one —
  with a weekend launch there's no one watching logs live unless alerts
  are already wired up.

## Storage & cost, roughly
5,000 workers × a few short clips each × ~1-2MB/clip (compressed) is a
few GB total — cheap on S3 either way. The real cost driver is compute
for audio processing (ffmpeg conversion) if it's not batched/queued
efficiently, and egress if the "play submission" review view streams
full files instead of paginated/lazy-loaded previews.

## Duplicates & failures
- Retries on flaky mobile networks are the most likely real-world
  failure mode, not malicious duplicate submissions — the fix
  (idempotency key from the client, dedupe by phone+time-window) is the
  same for both.
- Partial uploads (connection dropped mid-upload) need a way to detect
  and either resume or explicitly discard, rather than leaving orphaned
  partial files in storage.
