-- Deterministic synthetic catalog; executed once in each isolated schema.
INSERT INTO categories(id,name) SELECT i, 'Category '||i FROM generate_series(1,100) i;
INSERT INTO brands(id,name) SELECT i, 'Brand '||i FROM generate_series(1,50) i;
INSERT INTO products(id,title,description,price,currency,brand_id,category_id,attributes,stock,updated_at)
SELECT md5(i::text)::uuid, 'Product '||i, repeat(md5(i::text),32),
       ((i::bigint*7919)%10000000)/100.0, 'KZT', 1+i%50, 1+i%100,
       jsonb_build_object('color',CASE WHEN i%1000=0 THEN 'rare' ELSE 'black' END,
                          'storage',CASE WHEN i%4=0 THEN '128GB' ELSE '256GB' END),
       i%200, '2026-11-01 00:00:00+00'::timestamptz
FROM generate_series(1,1000000) i;
INSERT INTO outbox(aggregate_id,type,payload,created_at)
SELECT md5((1+i%1000000)::text)::uuid,'product_updated',
       jsonb_build_object('id',md5((1+i%1000000)::text),'version',1),
       '2026-11-01 00:00:00+00'::timestamptz + ((i::bigint*7919)%2592000)*interval '1 second'
FROM generate_series(1,1000000) i;
-- Explicit identity inserts above must not leave the sequences at 1.
SELECT setval(pg_get_serial_sequence('categories','id'),100);
SELECT setval(pg_get_serial_sequence('brands','id'),50);
