-- Lab migration only: run in the tuned schema, never against a live SIS2 DB.
-- currency is returned by the SIS1 category query but absent from its index.
DROP INDEX idx_products_cat_price;
CREATE INDEX idx_products_cat_price ON products(category_id,price,id) INCLUDE(title,currency);

-- Partition the growing time-series outbox, not the UUID product lookup table.
ALTER TABLE outbox RENAME TO outbox_old;
CREATE TABLE outbox (
 id bigint GENERATED ALWAYS AS IDENTITY,
 aggregate_id uuid NOT NULL,
 type text NOT NULL CHECK(type IN ('product_created','product_updated','product_deleted')),
 payload jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(created_at,id)
) PARTITION BY RANGE(created_at);
DO $$
DECLARE d date;
BEGIN
 FOR d IN SELECT generate_series('2026-11-01'::date,'2026-11-30'::date,interval '1 day')::date LOOP
  EXECUTE format('CREATE TABLE %I PARTITION OF outbox FOR VALUES FROM (%L) TO (%L)',
     'outbox_'||to_char(d,'YYYYMMDD'),d::text||' 00:00:00+00',(d+1)::text||' 00:00:00+00');
 END LOOP;
END $$;
-- Safety net; production must pre-create tomorrow's partition and monitor this one.
CREATE TABLE outbox_default PARTITION OF outbox DEFAULT;
INSERT INTO outbox OVERRIDING SYSTEM VALUE SELECT * FROM outbox_old;
SELECT setval(pg_get_serial_sequence('outbox','id'),(SELECT max(id) FROM outbox));
DROP TABLE outbox_old;
-- PK(created_at,id) already supports time ranges; a separate created_at index is redundant.
-- Composite key is intentional: PostgreSQL requires the partition key in a PK.
-- Consumers deduplicate by (created_at,id), NOT a claimed global UNIQUE(id).
