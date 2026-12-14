CREATE ROLE poc_reader LOGIN PASSWORD 'synthetic-reader' NOSUPERUSER NOCREATEDB NOCREATEROLE;
ALTER ROLE poc_reader SET default_transaction_read_only = on;
ALTER ROLE poc_reader SET statement_timeout = '10s';
CREATE SCHEMA source_data;
CREATE TABLE source_data.visits (
    visit_id bigint PRIMARY KEY,
    department varchar(12) NOT NULL,
    amount integer NOT NULL
);
INSERT INTO source_data.visits VALUES (101, 'A01', 25), (102, 'A02', 40);

-- The synthetic producer assigns a committed, immutable event ID at one writer.
CREATE TABLE source_data.visit_changes (
    event_id bigint PRIMARY KEY,
    changed_at timestamp NOT NULL,
    visit_id bigint NOT NULL,
    department varchar(12) NOT NULL,
    amount integer NOT NULL,
    operation varchar(1) NOT NULL CHECK (operation IN ('U', 'D'))
);
CREATE INDEX visit_changes_watermark ON source_data.visit_changes (changed_at, event_id);
INSERT INTO source_data.visit_changes VALUES
    (1, '2026-01-01 00:00:00', 101, 'A01', 25, 'U'),
    (2, '2026-01-01 00:00:00', 102, 'A02', 40, 'U');

CREATE TABLE source_data.departments (code varchar(12) PRIMARY KEY);
INSERT INTO source_data.departments VALUES ('A01'), ('A02'), ('A03');
CREATE TABLE source_data.providers (id bigint PRIMARY KEY);
INSERT INTO source_data.providers VALUES (1), (2);
GRANT USAGE ON SCHEMA source_data TO poc_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA source_data TO poc_reader;
