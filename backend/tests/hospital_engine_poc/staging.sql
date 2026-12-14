CREATE ROLE poc_writer LOGIN PASSWORD 'synthetic-writer' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE SCHEMA staging;
CREATE TABLE staging.full_rows (
    visit_id bigint PRIMARY KEY,
    department varchar(12) NOT NULL,
    amount integer NOT NULL
);
CREATE TABLE staging.delta_rows (
    event_id bigint PRIMARY KEY,
    visit_id bigint NOT NULL,
    department varchar(12) NOT NULL,
    amount integer NOT NULL,
    operation varchar(1) NOT NULL
);
CREATE TABLE staging.snapshot (LIKE staging.full_rows INCLUDING ALL);
CREATE TABLE staging.applied_batches (
    batch_id text PRIMARY KEY,
    row_count integer NOT NULL,
    content_sha256 text NOT NULL
);
GRANT USAGE ON SCHEMA staging TO poc_writer;
GRANT SELECT, INSERT, UPDATE ON staging.full_rows, staging.delta_rows TO poc_writer;
