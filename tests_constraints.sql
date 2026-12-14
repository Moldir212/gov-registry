-- Gov Registry: database constraint tests.
-- Run in pgAdmin (Query Tool on government_registry). Results appear on the Messages tab.
-- Tests 1-15 try an invalid write and expect PostgreSQL to reject it; 16-21 check cascade, defaults,
-- the transaction, the trigger, the view and the role (run apply_db_additions.py first).
-- Everything runs inside one transaction that is rolled back at the end: no data is changed.

BEGIN;

CREATE TEMP TABLE test_result (n SERIAL, test TEXT, result TEXT, detail TEXT) ON COMMIT DROP;

CREATE OR REPLACE FUNCTION pg_temp.expect_error(test_name TEXT, stmt TEXT) RETURNS void AS $$
BEGIN
    BEGIN
        EXECUTE stmt;
        INSERT INTO test_result (test, result, detail) VALUES (test_name, 'FAIL', 'statement was accepted');
    EXCEPTION WHEN others THEN
        INSERT INTO test_result (test, result, detail) VALUES (test_name, 'PASS', SQLERRM);
    END;
END;
$$ LANGUAGE plpgsql;

-- CHECK constraints (7)
SELECT pg_temp.expect_error('CHECK application.status',
  $q$UPDATE application SET status = 'done' WHERE application_id = (SELECT MIN(application_id) FROM application)$q$);
SELECT pg_temp.expect_error('CHECK application.priority',
  $q$UPDATE application SET priority = 9 WHERE application_id = (SELECT MIN(application_id) FROM application)$q$);
SELECT pg_temp.expect_error('CHECK citizen.gender',
  $q$INSERT INTO citizen (iin, full_name, birth_date, gender) VALUES ('999999999901', 'Test', '2000-01-01', 'Z')$q$);
SELECT pg_temp.expect_error('CHECK service.fee',
  $q$UPDATE service SET fee = -5 WHERE service_id = (SELECT MIN(service_id) FROM service)$q$);
SELECT pg_temp.expect_error('CHECK institution.type',
  $q$UPDATE institution SET type = 'bank' WHERE institution_id = (SELECT MIN(institution_id) FROM institution)$q$);
SELECT pg_temp.expect_error('CHECK ministry.established_year',
  $q$UPDATE ministry SET established_year = 1800 WHERE ministry_id = (SELECT MIN(ministry_id) FROM ministry)$q$);
SELECT pg_temp.expect_error('CHECK document.status',
  $q$UPDATE document SET status = 'lost' WHERE document_id = (SELECT MIN(document_id) FROM document)$q$);

-- UNIQUE constraints (4)
SELECT pg_temp.expect_error('UNIQUE citizen.iin',
  $q$INSERT INTO citizen (iin, full_name, birth_date) SELECT iin, 'Copy', '2000-01-01' FROM citizen LIMIT 1$q$);
SELECT pg_temp.expect_error('UNIQUE document.application_id (one document per application)',
  $q$INSERT INTO document (application_id, document_type) SELECT application_id, 'Copy' FROM document LIMIT 1$q$);
SELECT pg_temp.expect_error('UNIQUE document.document_number',
  $q$INSERT INTO document (application_id, document_type, document_number)
     SELECT (SELECT a.application_id FROM application a WHERE NOT EXISTS
               (SELECT 1 FROM document d WHERE d.application_id = a.application_id) LIMIT 1),
            'Copy', (SELECT document_number FROM document WHERE document_number IS NOT NULL LIMIT 1)$q$);
SELECT pg_temp.expect_error('UNIQUE ministry.name',
  $q$INSERT INTO ministry (name) SELECT name FROM ministry LIMIT 1$q$);

-- FOREIGN KEY constraints (3)
SELECT pg_temp.expect_error('FK application.citizen_id -> citizen',
  $q$INSERT INTO application (citizen_id, service_id) VALUES (-1, (SELECT MIN(service_id) FROM service))$q$);
SELECT pg_temp.expect_error('FK application.service_id -> service',
  $q$INSERT INTO application (citizen_id, service_id) VALUES ((SELECT MIN(citizen_id) FROM citizen), -1)$q$);
SELECT pg_temp.expect_error('FK: delete a citizen who has applications',
  $q$DELETE FROM citizen WHERE citizen_id = (SELECT MIN(citizen_id) FROM application)$q$);

-- NOT NULL (1)
SELECT pg_temp.expect_error('NOT NULL citizen.birth_date',
  $q$INSERT INTO citizen (iin, full_name) VALUES ('999999999902', 'Test')$q$);

-- Positive checks: these must succeed
DO $$
DECLARE
    new_id INTEGER;
    phones INTEGER;
    app INTEGER;
    before_docs INTEGER;
    after_docs INTEGER;
BEGIN
    -- ON DELETE CASCADE: deleting a citizen removes their phones
    INSERT INTO citizen (iin, full_name, birth_date) VALUES ('999999999903', 'Cascade Test', '2000-01-01')
        RETURNING citizen_id INTO new_id;
    INSERT INTO citizen_phone (citizen_id, phone_number) VALUES (new_id, '+77000000000');
    DELETE FROM citizen WHERE citizen_id = new_id;
    SELECT COUNT(*) INTO phones FROM citizen_phone WHERE citizen_id = new_id;
    INSERT INTO test_result (test, result, detail)
    VALUES ('ON DELETE CASCADE citizen -> citizen_phone', CASE WHEN phones = 0 THEN 'PASS' ELSE 'FAIL' END,
            phones || ' phones left');

    -- Defaults: a new application gets status 'pending' and today's date
    INSERT INTO application (citizen_id, service_id)
    VALUES ((SELECT MIN(citizen_id) FROM citizen), (SELECT MIN(service_id) FROM service))
    RETURNING application_id INTO app;
    INSERT INTO test_result (test, result, detail)
    SELECT 'DEFAULT status and application_date',
           CASE WHEN status = 'pending' AND application_date = CURRENT_DATE THEN 'PASS' ELSE 'FAIL' END,
           status || ', ' || application_date
    FROM application WHERE application_id = app;

    -- Transaction: INSERT a document, then a failing UPDATE -> both are rolled back
    SELECT COUNT(*) INTO before_docs FROM document;
    BEGIN
        INSERT INTO document (application_id, document_type, document_number, issue_date, status)
        VALUES (app, 'Test', 'TEST-ROLLBACK-1', CURRENT_DATE, 'issued');
        UPDATE application SET status = 'finished' WHERE application_id = app;
    EXCEPTION WHEN others THEN
        NULL;  -- the whole block is rolled back to its start
    END;
    SELECT COUNT(*) INTO after_docs FROM document;
    INSERT INTO test_result (test, result, detail)
    VALUES ('Transaction: failed UPDATE also undoes the INSERT', CASE WHEN after_docs = before_docs THEN 'PASS' ELSE 'FAIL' END,
            before_docs || ' documents before, ' || after_docs || ' after');

    -- Trigger: a status change is written to application_status_log
    SELECT COUNT(*) INTO before_docs FROM application_status_log WHERE application_id = app;
    UPDATE application SET status = 'in_progress' WHERE application_id = app;
    SELECT COUNT(*) INTO after_docs FROM application_status_log WHERE application_id = app;
    INSERT INTO test_result (test, result, detail)
    VALUES ('TRIGGER trg_application_status logs a status change', CASE WHEN after_docs = before_docs + 1 THEN 'PASS' ELSE 'FAIL' END,
            after_docs - before_docs || ' new log row(s)');

    -- View: application_full has one row per application
    INSERT INTO test_result (test, result, detail)
    SELECT 'VIEW application_full = one row per application',
           CASE WHEN (SELECT COUNT(*) FROM application_full) = (SELECT COUNT(*) FROM application) THEN 'PASS' ELSE 'FAIL' END,
           (SELECT COUNT(*) FROM application_full) || ' rows in the view';

    -- Role: registry_app may not delete
    BEGIN
        EXECUTE 'SET LOCAL ROLE registry_app';
        DELETE FROM citizen WHERE citizen_id = (SELECT MIN(citizen_id) FROM citizen);
        EXECUTE 'RESET ROLE';
        INSERT INTO test_result (test, result, detail) VALUES ('ROLE registry_app cannot DELETE', 'FAIL', 'delete was allowed');
    EXCEPTION WHEN others THEN
        INSERT INTO test_result (test, result, detail) VALUES ('ROLE registry_app cannot DELETE', 'PASS', SQLERRM);
    END;
END $$;

SELECT n, result, test, detail FROM test_result ORDER BY n;
SELECT COUNT(*) FILTER (WHERE result = 'PASS') AS passed, COUNT(*) AS total FROM test_result;

ROLLBACK;
