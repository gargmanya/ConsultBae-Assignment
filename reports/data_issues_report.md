# Data Issues Report

Found by inspecting all 3 files by hand and confirmed by running `src/merge_pipeline.py`
(which logs every skip/repair it makes). 103 raw rows across the 3 files resolve
to **60 unique people**.

## 1. No common ID field across sources
`source1` has email + phone, `source2` has only email, `source3` has only phone.
**Fix:** matched records via normalized email OR normalized phone, using a
union-find over all rows so a match in `source1` can transitively bridge
`source2` (email) and `source3` (phone) even though those two never share a
field directly. See `match_all()` in `merge_pipeline.py`.

## 2. Inconsistent phone formats
Same number appears as `9000000254`, `+919000000254`, `09000000287`,
`919000000268`, `+91-9000000131`. **Fix:** stripped all non-digits and kept
the last 10 digits (`norm_phone`).

## 3. Inconsistent city names
`Gurgaon` / `gurugram ` / `GURUGRAM` are the same city; same for
`Bangalore` / `bangalore` / `Bengaluru`; and `Delhi` / `New Delhi` /
`Delhi NCR` / `new delhi`. Several also have trailing whitespace
(`"Noida "`). **Fix:** lowercased, trimmed, and mapped through a
canonical-city lookup (`CITY_MAP`) before storing.

## 4. Inconsistent email/name casing
`source2` mixes `ISHA.CHOPRA95@MAILTEST.EXAMPLE.ORG` with
`isha.chopra95@mailtest.example.org` for the same person. **Fix:** all
emails lowercased before matching, since email is a primary join key —
getting this wrong would have silently created duplicate people.

## 5. Exact duplicate row within `source1`
`Rohit Verma` (line 24) and `R. Verma` (line 30) have the identical
email `rohit.verma13@mailtest.example.org` and phone — same person,
listed twice under a shortened name. **Fix:** email-based matching
merges them automatically into one person; both raw rows are kept in
`source_records` for audit.

## 6. Same person, two different emails, in `source1`
`Nikhil Chopra` appears with `nikhil.chopra70@example.com` and
`alt.nikhil.chopra70@example.com` — same phone (`9000000103`) and
city both times. **Fix:** phone match catches this even though the
emails differ and don't overlap.

## 7. Fully blank row in `source2`
One row in `source2_gig_workers.csv` is entirely empty. **Fix:** detected
and skipped (logged as `fully blank row`).

## 8. Column-shifted / malformed row in `source2`
One row has its columns shifted left by one: the `email_id` cell actually
contains a skills list (`"react, javascript, mysql"`) and the real email
sits in the `worker_name` column. **Fix:** detected by checking whether
the `email_id` cell contains `@`; when it doesn't, the row is treated as
shifted and the email is recovered from the next column over. The
worker's name and other fields were pushed out of the row entirely and
could not be recovered, so they're stored as `NULL` rather than guessed.

## 9. Duplicated header row mid-file in `source3`
`source3_cbnexus_contacts.csv` contains a second `Name,Phone
Number,City,Verified,Projects Completed` header partway through (line
16) — looks like two exports were concatenated. **Fix:** detected and
skipped rows where the `Name` column literally equals `"Name"`.

## 10. Same name, different phone, conflicting stats in `source3`
Two `Arjun Mehta` rows in `source3` have different phone numbers
(`9000000131` vs `9000000272`) and different `Projects Completed`
values (9 vs 14). One of those phone numbers matches an `Arjun Mehta`
already seen in `source1`/`source2`; the other does not match anything
and has no email to cross-check. **Judgment call:** rather than guess
these are the same person (or the same person twice with a typo'd
phone), the pipeline keeps them as **two separate person records** and
this report flags it — a false merge would corrupt both people's
history, and I'd rather under-merge and flag than over-merge silently.
This is the kind of thing I'd confirm with the source teams in a real
job.

## 11. Mixed units in `source1`'s "Current CTC" column
Most values are plain rupee figures (`417964`), but some are small
decimals (`4.2`, `8.3`, `11.2`) that are clearly lakhs, not rupees, e.g.
`4.2` next to peers earning `4XX,XXX` — off by ~100,000x if taken
literally. **Fix:** left as-is in `ctc_or_rate` (stored as text, source
kept alongside) rather than silently "fixing" the unit with a guess,
since a wrong auto-conversion is worse than a flagged inconsistency.
Flagging here for whoever owns this data to confirm the units before
it's used for anything financial.

## 12. Mixed units in `source2`'s "rate" column
Same problem: some rows are `X/hr` (e.g. `1415/hr`), others are `Xk/month`
(e.g. `15k/month`) — not directly comparable without knowing hours/month
assumption. Stored as-is (text) rather than guessed-converted.

## 13. Inconsistent date formats in `source1`'s "Applied Date"
Four different formats appear: `24-07-2026`, `2026-08-08`, `7 Jul 2026`,
`07/13/2026`. The last one is ambiguous (`07/13` can't be `DD/MM` since
there's no 13th month, so it's `MM/DD`, but other rows in the same
column use `DD-MM-YYYY` — the format isn't even consistent row to row).
Stored as raw text rather than parsed into a single date type, to avoid
silently mis-parsing an ambiguous format.

## 14. Inconsistent skill tag casing/naming
`source1` skills are capitalized (`REST APIs`, `n8n`), `source2`'s
`skill_tags` are lowercase (`rest apis`) with slightly different naming
(`web scraping` vs `Web Scraping`). Not normalized into a controlled
vocabulary for this assignment — flagged here since it would need a
canonical skill taxonomy (exactly the kind of thing Task 2's LLM tagging
step is meant to abstract over, by tagging a *category* instead of
relying on exact tag strings matching).
