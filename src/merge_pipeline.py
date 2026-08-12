"""
ConsultBae take-home — Task 1: Merge pipeline.

Ingests source1_naukri_applicants.csv, source2_gig_workers.csv and
source3_cbnexus_contacts.csv into one SQLite database (db/consultbae.db),
deduplicating the same human being across all three files.

Matching strategy (see reports/data_issues_report.md for why):
  1. Clean/normalize every raw record (name, email, phone, city).
  2. Build a graph: each raw record is a node. Draw an edge between two
     records if they share a normalized email OR a normalized phone number.
  3. Connected components of that graph = one real person. This lets us
     transitively match source2 (has email, no phone) to source3 (has
     phone, no email) *through* source1 (which has both), without ever
     guessing on name alone.
  4. Records that don't share an identifier with anything else become a
     new person on their own.
  5. Every raw row is preserved in `source_records` with a match_method
     and match_confidence, so nothing is silently dropped or overwritten.

Run: python src/merge_pipeline.py
"""
import csv
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
DB_PATH = BASE / "db" / "consultbae.db"
SCHEMA_PATH = BASE / "src" / "schema.sql"

# ---------------------------------------------------------------- cleaning --

CITY_MAP = {
    "gurgaon": "Gurugram", "gurugram": "Gurugram",
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru",
    "delhi": "Delhi", "new delhi": "Delhi", "delhi ncr": "Delhi",
    "noida": "Noida", "pune": "Pune",
}


def norm_city(city):
    if not city:
        return None
    c = re.sub(r"\s+", " ", city.strip().lower())
    return CITY_MAP.get(c, city.strip().title())


def norm_email(email):
    if not email:
        return None
    e = email.strip().lower()
    return e if e else None


def norm_phone(phone):
    """Strip +91 / leading 0 / spaces / dashes down to a bare 10-digit number."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) > 10:
        digits = digits[-10:]
    return digits if len(digits) == 10 else None


def norm_name(name):
    if not name:
        return None
    return re.sub(r"\s+", " ", name.strip()).title()


def parse_experience(val):
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


# -------------------------------------------------------------- source readers --

def read_source1():
    """Naukri applicants: Full Name, Email, Phone, City, Experience (Years),
    Current CTC, Applied Date, Skills."""
    rows = []
    with open(DATA / "source1_naukri_applicants.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not r.get("Full Name", "").strip():
                continue
            rows.append({
                "source_system": "naukri",
                "raw_name": r["Full Name"].strip(),
                "raw_email": norm_email(r.get("Email")),
                "raw_phone": norm_phone(r.get("Phone")),
                "raw_city": norm_city(r.get("City")),
                "experience_years": parse_experience(r.get("Experience (Years)")),
                "ctc_or_rate": r.get("Current CTC"),
                "applied_date": r.get("Applied Date"),
                "skills_raw": r.get("Skills"),
                "status": None,
                "verified": None,
                "projects_completed": None,
            })
    return rows


def read_source2():
    """Gig workers: email_id, worker_name, rate, location, status, skill_tags.
    Known issues (see report): one fully blank row, one row with columns
    shifted left by one (skill_tags text sitting in the email column)."""
    rows = []
    skipped = []
    with open(DATA / "source2_gig_workers.csv", newline="", encoding="utf-8") as f:
        for i, r in enumerate(csv.DictReader(f), start=2):  # start=2: header is line 1
            email = (r.get("email_id") or "").strip()
            name = (r.get("worker_name") or "").strip()

            # Fully blank row.
            if not any((r.get(k) or "").strip() for k in r):
                skipped.append((i, "fully blank row", r))
                continue

            # Shifted row: email_id column actually contains a skills list
            # (has commas + lowercase tech words, no '@'), and the *real*
            # email got pushed into worker_name column instead.
            if email and "@" not in email:
                skipped.append((i, "column-shifted row (email_id holds skills, rest shifted)", r))
                # Recoverable: shift fields back manually.
                shifted_email = name  # worker_name slot actually holds the email
                if shifted_email and "@" in shifted_email:
                    rows.append({
                        "source_system": "gig_workers",
                        "raw_name": None,  # name was lost off the end of the row
                        "raw_email": norm_email(shifted_email),
                        "raw_phone": None,
                        "raw_city": norm_city(r.get("rate")),  # 'rate' col now holds worker_name in shifted row -> not reliable, left None below
                        "experience_years": None,
                        "ctc_or_rate": None,
                        "applied_date": None,
                        "skills_raw": email,  # original email_id cell actually held the skills
                        "status": None,
                        "verified": None,
                        "projects_completed": None,
                    })
                continue

            if not email:
                skipped.append((i, "missing email_id", r))
                continue

            rows.append({
                "source_system": "gig_workers",
                "raw_name": name or None,
                "raw_email": norm_email(email),
                "raw_phone": None,
                "raw_city": norm_city(r.get("location")),
                "experience_years": None,
                "ctc_or_rate": r.get("rate"),
                "applied_date": None,
                "skills_raw": r.get("skill_tags"),
                "status": (r.get("status") or "").strip().title() or None,
                "verified": None,
                "projects_completed": None,
            })
    return rows, skipped


def read_source3():
    """CBNexus contacts: Name, Phone Number, City, Verified, Projects Completed.
    Known issue: the header row is duplicated partway through the file
    (two files were concatenated). Must not be ingested as a data row."""
    rows = []
    skipped = []
    with open(DATA / "source3_cbnexus_contacts.csv", newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        header = next(reader)
        for i, raw in enumerate(reader, start=2):
            if not raw or not any(c.strip() for c in raw):
                continue
            r = dict(zip(header, raw))
            if r.get("Name", "").strip() == "Name":  # repeated header row
                skipped.append((i, "duplicated header row mid-file", r))
                continue
            rows.append({
                "source_system": "cbnexus",
                "raw_name": r["Name"].strip(),
                "raw_email": None,
                "raw_phone": norm_phone(r.get("Phone Number")),
                "raw_city": norm_city(r.get("City")),
                "experience_years": None,
                "ctc_or_rate": None,
                "applied_date": None,
                "skills_raw": None,
                "status": None,
                "verified": (r.get("Verified") or "").strip().upper() or None,
                "projects_completed": int(r["Projects Completed"]) if (r.get("Projects Completed") or "").strip().isdigit() else None,
            })
    return rows, skipped


# -------------------------------------------------------------- matching --

class UnionFind:
    def __init__(self, n):
        self.parent = list(range(n))

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def match_all(all_rows):
    """Union records that share a normalized email or phone. Returns
    list of (row, match_method) with match_method set per-row based on
    which identifier connected it to its group (best-effort label)."""
    n = len(all_rows)
    uf = UnionFind(n)
    by_email, by_phone = {}, {}
    for idx, row in enumerate(all_rows):
        if row["raw_email"]:
            by_email.setdefault(row["raw_email"], []).append(idx)
        if row["raw_phone"]:
            by_phone.setdefault(row["raw_phone"], []).append(idx)

    for group in list(by_email.values()) + list(by_phone.values()):
        for other in group[1:]:
            uf.union(group[0], other)

    groups = {}
    for idx in range(n):
        root = uf.find(idx)
        groups.setdefault(root, []).append(idx)
    return groups, by_email, by_phone


def pick_best(field, rows, preferred_sources=("naukri", "gig_workers", "cbnexus")):
    for src in preferred_sources:
        for r in rows:
            if r["source_system"] == src and r.get(field):
                return r[field]
    for r in rows:
        if r.get(field):
            return r[field]
    return None


def build_database():
    DB_PATH.parent.mkdir(exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA_PATH.read_text())

    s1 = read_source1()
    s2, s2_skipped = read_source2()
    s3, s3_skipped = read_source3()
    all_rows = s1 + s2 + s3

    groups, by_email, by_phone = match_all(all_rows)

    cur = conn.cursor()
    n_people = 0
    for root, idxs in groups.items():
        rows = [all_rows[i] for i in idxs]
        full_name = pick_best("raw_name", rows) or "Unknown"
        email = pick_best("raw_email", rows)
        phone = pick_best("raw_phone", rows)
        city = pick_best("raw_city", rows)

        cur.execute(
            "INSERT INTO people (full_name, email, phone, city) VALUES (?,?,?,?)",
            (full_name, email, phone, city),
        )
        person_id = cur.lastrowid
        n_people += 1

        for r in rows:
            method = "unmatched-new"
            confidence = "low"
            if len(rows) > 1:
                if r["raw_email"] and len(by_email.get(r["raw_email"], [])) > 1:
                    method, confidence = "email", "high"
                elif r["raw_phone"] and len(by_phone.get(r["raw_phone"], [])) > 1:
                    method, confidence = "phone", "high"
                else:
                    method, confidence = "transitive", "medium"

            cur.execute(
                """INSERT INTO source_records
                   (person_id, source_system, raw_name, raw_email, raw_phone, raw_city,
                    experience_years, ctc_or_rate, applied_date, skills_raw, status,
                    verified, projects_completed, match_method, match_confidence)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (person_id, r["source_system"], r["raw_name"], r["raw_email"], r["raw_phone"],
                 r["raw_city"], r["experience_years"], r["ctc_or_rate"], r["applied_date"],
                 r["skills_raw"], r["status"], r["verified"], r["projects_completed"],
                 method, confidence),
            )

    conn.commit()

    print(f"Ingested {len(s1)} naukri rows, {len(s2)} gig_worker rows "
          f"({len(s2_skipped)} skipped/repaired), {len(s3)} cbnexus rows "
          f"({len(s3_skipped)} skipped).")
    print(f"-> {n_people} unique people after matching, "
          f"{len(all_rows)} total source records.")

    if s2_skipped:
        print("\nsource2 issues:")
        for line, reason, _ in s2_skipped:
            print(f"  line {line}: {reason}")
    if s3_skipped:
        print("\nsource3 issues:")
        for line, reason, _ in s3_skipped:
            print(f"  line {line}: {reason}")

    # Flag multi-record people whose components disagree (e.g. duplicate
    # cbnexus rows for the same phone with different project counts).
    cur.execute("""
        SELECT person_id, COUNT(DISTINCT projects_completed) c
        FROM source_records WHERE projects_completed IS NOT NULL
        GROUP BY person_id HAVING c > 1
    """)
    conflicts = cur.fetchall()
    if conflicts:
        print(f"\n{len(conflicts)} person(s) have CONFLICTING projects_completed "
              f"values across duplicate cbnexus rows (see data_issues_report.md):")
        for pid, _ in conflicts:
            cur.execute("SELECT full_name FROM people WHERE person_id=?", (pid,))
            print(f"  person_id={pid} ({cur.fetchone()[0]})")

    conn.close()


if __name__ == "__main__":
    build_database()
    print(f"\nDatabase written to {DB_PATH}")
