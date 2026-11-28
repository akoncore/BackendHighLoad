-- Atomic optimistic update + outbox. Replace parameters in your driver.
-- Execute on PRIMARY only. Zero rows returned means version conflict/not found.
WITH changed AS (
 UPDATE tuned.products SET price=%s,version=version+1,updated_at=now()
 WHERE id=%s::uuid AND version=%s
 RETURNING id,version
)
INSERT INTO tuned.outbox(aggregate_id,type,payload)
SELECT id,'product_updated',jsonb_build_object('id',id,'version',version)
FROM changed
RETURNING created_at,id;
