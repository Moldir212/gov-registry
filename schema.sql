-- Gov Registry: the 8 tables used by the web application (main.py).
-- Reconstructed from the live database catalog (schema_report.txt, PostgreSQL 18.6).
-- Order matters: a table is created after the tables it references.

CREATE TABLE ministry (
    ministry_id      SERIAL PRIMARY KEY,
    name             VARCHAR(150) NOT NULL UNIQUE,
    minister_name    VARCHAR(150),
    established_year INTEGER CHECK (established_year > 1900)
);

CREATE TABLE institution (
    institution_id SERIAL PRIMARY KEY,
    name           VARCHAR(150) NOT NULL,
    type           VARCHAR(50)  NOT NULL
                   CHECK (type IN ('hospital','school','tson','police','court','ministry_office','other')),
    address        TEXT,
    city           VARCHAR(80)  NOT NULL,
    phone          VARCHAR(20),
    ministry_id    INTEGER REFERENCES ministry(ministry_id)
);

CREATE TABLE service (
    service_id     SERIAL PRIMARY KEY,
    service_name   VARCHAR(150) NOT NULL,
    service_type   VARCHAR(50)  NOT NULL,
    fee            NUMERIC(10,2) DEFAULT 0 CHECK (fee >= 0),
    description    TEXT,
    institution_id INTEGER REFERENCES institution(institution_id)
);

CREATE TABLE official (
    official_id    SERIAL PRIMARY KEY,
    full_name      VARCHAR(150) NOT NULL,
    position       VARCHAR(100) NOT NULL,
    phone          VARCHAR(20),
    email          VARCHAR(100),
    institution_id INTEGER NOT NULL REFERENCES institution(institution_id)
);

CREATE TABLE citizen (
    citizen_id SERIAL PRIMARY KEY,
    iin        VARCHAR(12)  NOT NULL UNIQUE,
    full_name  VARCHAR(150) NOT NULL,
    birth_date DATE         NOT NULL,
    gender     CHAR(1) CHECK (gender IN ('M','F')),
    address    TEXT,
    email      VARCHAR(100)
);

CREATE TABLE citizen_phone (
    phone_id     SERIAL PRIMARY KEY,
    citizen_id   INTEGER NOT NULL REFERENCES citizen(citizen_id) ON DELETE CASCADE,
    phone_number VARCHAR(20) NOT NULL,
    is_primary   BOOLEAN DEFAULT FALSE
);

CREATE TABLE application (
    application_id   SERIAL PRIMARY KEY,
    citizen_id       INTEGER NOT NULL REFERENCES citizen(citizen_id),
    service_id       INTEGER NOT NULL REFERENCES service(service_id),
    application_date DATE NOT NULL DEFAULT CURRENT_DATE,
    status           VARCHAR(30) NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending','in_progress','approved','rejected','completed')),
    priority         SMALLINT DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
    comment          TEXT
);

CREATE TABLE document (
    document_id     SERIAL PRIMARY KEY,
    application_id  INTEGER NOT NULL UNIQUE REFERENCES application(application_id),
    document_type   VARCHAR(100) NOT NULL,
    document_number VARCHAR(50) UNIQUE,
    issue_date      DATE,
    expiry_date     DATE,
    status          VARCHAR(30) DEFAULT 'draft'
                    CHECK (status IN ('draft','issued','expired','cancelled')),
    processed_by    INTEGER REFERENCES official(official_id)
);

-- Translation columns added later by migrate_i18n.py (ALTER TABLE ... ADD COLUMN IF NOT EXISTS ... TEXT)
ALTER TABLE ministry    ADD COLUMN name_en TEXT, ADD COLUMN name_kk TEXT, ADD COLUMN minister_name_en TEXT;
ALTER TABLE institution ADD COLUMN name_en TEXT, ADD COLUMN name_kk TEXT, ADD COLUMN city_en TEXT,
                        ADD COLUMN city_kk TEXT, ADD COLUMN address_en TEXT, ADD COLUMN address_kk TEXT;
ALTER TABLE service     ADD COLUMN service_name_en TEXT, ADD COLUMN service_name_kk TEXT,
                        ADD COLUMN description_en TEXT, ADD COLUMN description_kk TEXT,
                        ADD COLUMN service_type_en TEXT, ADD COLUMN service_type_kk TEXT;
ALTER TABLE official    ADD COLUMN full_name_en TEXT, ADD COLUMN position_en TEXT, ADD COLUMN position_kk TEXT;
ALTER TABLE citizen     ADD COLUMN full_name_en TEXT, ADD COLUMN address_en TEXT, ADD COLUMN address_kk TEXT;
ALTER TABLE document    ADD COLUMN document_type_en TEXT, ADD COLUMN document_type_kk TEXT;
