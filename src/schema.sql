-- ConsultBae merged database schema
-- One row per real human being (`people`). Every source system's raw record
-- is kept in `source_records` so we never lose the original data, and each
-- one links back to the person it was matched to.

CREATE TABLE IF NOT EXISTS people (
    person_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name       TEXT NOT NULL,
    email           TEXT,              -- best/primary email if known
    phone           TEXT,              -- normalized to 10-digit Indian mobile
    city             TEXT,             -- normalized city name
    skill_category  TEXT,              -- filled in later by the n8n LLM tagging flow
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS source_records (
    record_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id       INTEGER REFERENCES people(person_id),
    source_system   TEXT NOT NULL,     -- 'naukri' | 'gig_workers' | 'cbnexus'
    raw_name        TEXT,
    raw_email       TEXT,
    raw_phone       TEXT,
    raw_city        TEXT,
    experience_years REAL,
    ctc_or_rate     TEXT,              -- kept as text, units differ per source (see report)
    applied_date    TEXT,
    skills_raw      TEXT,
    status          TEXT,              -- gig worker Active/Inactive/paused
    verified        TEXT,              -- cbnexus Y/N
    projects_completed INTEGER,
    match_method    TEXT,              -- how this record was linked to a person: 'email' | 'phone' | 'name+city' | 'unmatched-new'
    match_confidence TEXT              -- 'high' | 'medium' | 'low'
);

CREATE TABLE IF NOT EXISTS audio_submissions (
    submission_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id       INTEGER REFERENCES people(person_id),
    name            TEXT NOT NULL,
    phone           TEXT NOT NULL,
    file_path       TEXT NOT NULL,
    duration_sec    REAL,
    sample_rate_hz  INTEGER,
    bitrate_kbps    REAL,
    loudness_db     REAL,
    noise_estimate  TEXT,
    submitted_at    TEXT DEFAULT (datetime('now'))
);
