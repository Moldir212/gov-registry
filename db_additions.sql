-- Gov Registry: indexes, view, trigger and application role.
-- Applied with: python3 apply_db_additions.py  (or run in pgAdmin, then set the role password).
-- Safe to run twice: every statement uses IF NOT EXISTS / OR REPLACE.

-- 1. Indexes on foreign-key columns (PostgreSQL does not create them automatically)
CREATE INDEX IF NOT EXISTS idx_application_citizen  ON application(citizen_id);
CREATE INDEX IF NOT EXISTS idx_application_service  ON application(service_id);
CREATE INDEX IF NOT EXISTS idx_application_status   ON application(status);
CREATE INDEX IF NOT EXISTS idx_service_institution  ON service(institution_id);
CREATE INDEX IF NOT EXISTS idx_official_institution ON official(institution_id);
CREATE INDEX IF NOT EXISTS idx_institution_ministry ON institution(ministry_id);
CREATE INDEX IF NOT EXISTS idx_phone_citizen        ON citizen_phone(citizen_id);

-- 2. VIEW: one application with citizen, service and institution
CREATE OR REPLACE VIEW application_full AS
SELECT a.application_id, a.application_date, a.status, a.priority,
       c.iin, c.full_name,
       s.service_name, s.fee,
       i.name AS institution, i.city, i.type AS category
FROM application a
JOIN citizen c          ON c.citizen_id = a.citizen_id
JOIN service s          ON s.service_id = a.service_id
LEFT JOIN institution i ON i.institution_id = s.institution_id;

-- 3. TRIGGER: every status change is written to a history table
CREATE TABLE IF NOT EXISTS application_status_log (
    log_id         SERIAL PRIMARY KEY,
    application_id INTEGER NOT NULL REFERENCES application(application_id),
    old_status     VARCHAR(30),
    new_status     VARCHAR(30) NOT NULL,
    changed_at     TIMESTAMP NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION log_status_change() RETURNS trigger AS $$
BEGIN
    IF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO application_status_log (application_id, old_status, new_status)
        VALUES (NEW.application_id, OLD.status, NEW.status);
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_application_status ON application;
CREATE TRIGGER trg_application_status
AFTER UPDATE OF status ON application
FOR EACH ROW EXECUTE FUNCTION log_status_change();

-- 4. ROLE: the web application logs in with limited rights instead of the superuser "postgres"
-- The password is NOT set here (no credentials in Git): apply_db_additions.py sets it from .env.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'registry_app') THEN
        CREATE ROLE registry_app LOGIN;
    END IF;
END $$;
GRANT SELECT ON ministry, institution, service, official, application_full TO registry_app;
GRANT SELECT, INSERT ON citizen, citizen_phone, document, application_status_log TO registry_app;
GRANT SELECT, INSERT, UPDATE ON application TO registry_app;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO registry_app;
-- No DELETE anywhere: the registry never deletes records.
