-- Run once as the database owner. Grant dashboard access as described in web/README.md.
CREATE TABLE IF NOT EXISTS job_feedback (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('saved', 'applied', 'dismissed')),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS applications (
    job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    stage TEXT NOT NULL DEFAULT 'applied' CHECK (stage IN ('applied', 'interview', 'offer', 'rejected')),
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    cv_id TEXT NOT NULL CHECK (cv_id IN ('it_en', 'it_de', 'tutor', 'service')),
    cover_note TEXT NOT NULL CHECK (length(cover_note) <= 4000)
);

CREATE INDEX IF NOT EXISTS job_feedback_updated_idx ON job_feedback(updated_at);

-- Retain prior decisions so a new click cannot alter a closed week's weights.
CREATE TABLE IF NOT EXISTS job_feedback_events (
    event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('saved', 'applied', 'dismissed')),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS job_feedback_events_date_idx ON job_feedback_events(recorded_at);

CREATE OR REPLACE FUNCTION append_job_feedback_event() RETURNS trigger LANGUAGE plpgsql
SET search_path = public, pg_temp AS $$
BEGIN
    INSERT INTO job_feedback_events(job_id, status, recorded_at)
      VALUES (NEW.job_id, NEW.status, NEW.updated_at);
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS job_feedback_event ON job_feedback;
CREATE TRIGGER job_feedback_event AFTER INSERT OR UPDATE OF status ON job_feedback
FOR EACH ROW EXECUTE FUNCTION append_job_feedback_event();
