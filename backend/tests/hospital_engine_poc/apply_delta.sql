BEGIN;
CREATE TEMP TABLE latest_events ON COMMIT DROP AS
SELECT DISTINCT ON (visit_id) visit_id, department, amount, operation
FROM staging.delta_rows
ORDER BY visit_id, event_id DESC;
DELETE FROM staging.snapshot AS snapshot
USING latest_events
WHERE snapshot.visit_id = latest_events.visit_id AND latest_events.operation = 'D';
INSERT INTO staging.snapshot (visit_id, department, amount)
SELECT visit_id, department, amount FROM latest_events WHERE operation = 'U'
ON CONFLICT (visit_id) DO UPDATE SET
    department = EXCLUDED.department, amount = EXCLUDED.amount;
COMMIT;
