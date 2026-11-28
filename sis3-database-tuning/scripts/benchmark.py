"""Real measurements. Closed-loop latency includes fetching rows and pool wait."""
import argparse, csv, hashlib, json, math, queue, statistics, time, uuid
from concurrent.futures import ThreadPoolExecutor
from lab import ROOT, RESULTS, PRIMARY, REPLICA, connect

QUERIES = {
 'card': ('SELECT id,title,price,currency,stock,version FROM {s}.products WHERE id=%s',
          lambda i:(hashlib.md5(str(1+(i*7919)%1000000).encode()).hexdigest(),)),
 'category': ('SELECT id,title,price,currency FROM {s}.products WHERE category_id=%s AND (price,id)>(%s,%s::uuid) ORDER BY price,id LIMIT 51',
              lambda i:(1+i%100,10000+(i*97)%50000,'00000000-0000-0000-0000-000000000000')),
 'outbox_day': ("SELECT type,count(*),sum((payload->>'version')::integer) FROM {s}.outbox WHERE created_at>=%s::timestamptz AND created_at<%s::timestamptz GROUP BY type ORDER BY type",
                lambda i:(f'2026-11-{1+i%29:02d} 00:00:00+00',f'2026-11-{2+i%29:02d} 00:00:00+00')),
 'attributes': ("SELECT id,title FROM {s}.products WHERE attributes @> %s::jsonb ORDER BY id LIMIT 51",
                lambda i:('{"color":"rare"}',))
}

def query(c,name,s,i):
    sql,params = QUERIES[name]
    with c.cursor() as cur:
        cur.execute(sql.format(s=s),params(i))
        return cur.fetchall()

class Pool:
    def __init__(self,dsn,size):
        self.q=queue.Queue(size)
        for _ in range(size): self.q.put(connect(dsn))
    def run(self,fn):
        c=self.q.get(timeout=5)
        try: return fn(c)
        finally: self.q.put(c)
    def close(self):
        while not self.q.empty(): self.q.get_nowait().close()

def percentile(xs,q):
    return sorted(xs)[max(0,math.ceil(len(xs)*q)-1)]

def verify():
    a,b=connect(),connect(REPLICA)
    checks={}
    with a.cursor() as cur:
        for s in ('baseline','tuned'):
            cur.execute(f'SELECT (SELECT count(*) FROM {s}.products),(SELECT count(*) FROM {s}.outbox)')
            checks[s+'_counts']=cur.fetchone()
        assert checks['baseline_counts']==checks['tuned_counts']
        assert checks['baseline_counts'][0]==1000000
    # Standby replay watermark, measured after initial fixture creation.
    with a.cursor() as cur:
        cur.execute('SELECT pg_current_wal_lsn()::text'); lsn=cur.fetchone()[0]
    deadline=time.perf_counter()+30
    while True:
        with b.cursor() as cur:
            cur.execute('SELECT pg_last_wal_replay_lsn()>=%s::pg_lsn',(lsn,))
            if cur.fetchone()[0]: break
        if time.perf_counter()>deadline: raise TimeoutError('replica replay')
        time.sleep(.05)
    for name in QUERIES:
        for i in range(20):
            x=query(a,name,'baseline',i)
            assert x==query(a,name,'tuned',i)==query(b,name,'tuned',i), (name,i)
    checks['same_results_80_cases']=True
    with b.cursor() as cur:
        cur.execute('SELECT pg_is_in_recovery()'); assert cur.fetchone()[0]
        try:
            cur.execute("UPDATE tuned.products SET stock=stock WHERE id=md5('1')::uuid")
            raise AssertionError('standby accepted write')
        except Exception as e:
            assert getattr(e,'pgcode',None)=='25006', str(e)
    checks['standby_rejects_write']=True
    # Constraints and atomic conflict handling are checked on primary.
    with a.cursor() as cur:
        try:
            cur.execute("UPDATE tuned.products SET price=-1 WHERE id=md5('2')::uuid")
            raise AssertionError('negative price accepted')
        except Exception as e:
            assert getattr(e,'pgcode',None)=='23514', str(e)
        cur.execute('SELECT count(*) FROM tuned.outbox'); before=cur.fetchone()[0]
        sql=(ROOT/'sql/write.sql').read_text(encoding='utf-8')
        cur.execute(sql,(100,hashlib.md5(b'2').hexdigest(),-1))
        assert cur.fetchall()==[]
        cur.execute('SELECT count(*) FROM tuned.outbox'); assert cur.fetchone()[0]==before
    checks['negative_price_rejected']=True
    checks['version_conflict_creates_no_event']=True
    # Actual commit + replay + read-your-write check, not just static recovery status.
    with a.cursor() as cur:
        cur.execute("UPDATE tuned.products SET version=version+1 WHERE id=md5('1')::uuid RETURNING version")
        version=cur.fetchone()[0]
        cur.execute('SELECT pg_current_wal_lsn()::text'); lsn=cur.fetchone()[0]
    t=time.perf_counter()
    while True:
        with b.cursor() as cur:
            cur.execute('SELECT pg_last_wal_replay_lsn()>=%s::pg_lsn',(lsn,))
            if cur.fetchone()[0]: break
        if time.perf_counter()-t>30: raise TimeoutError('replication after write')
        time.sleep(.005)
    checks['commit_to_observed_replay_ms']=(time.perf_counter()-t)*1000
    with b.cursor() as cur:
        cur.execute("SELECT version FROM tuned.products WHERE id=md5('1')::uuid")
        assert cur.fetchone()[0]==version
    with a.cursor() as cur:
        cur.execute("UPDATE tuned.products SET version=1 WHERE id=md5('1')::uuid")
        cur.execute('SELECT state,sync_state FROM pg_stat_replication')
        checks['replication']=cur.fetchall()
    a.close(); b.close()
    return checks

def plans_and_sizes():
    c=connect()
    plans={}; sizes={}
    with c.cursor() as cur:
        for s in ('baseline','tuned'):
            for name,(sql,params) in QUERIES.items():
                cur.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql.format(s=s),params(12))
                plans[s+'_'+name]=cur.fetchone()[0][0]
            cur.execute("SELECT relname, pg_total_relation_size(relid) FROM pg_statio_user_tables WHERE schemaname=%s ORDER BY relname",(s,))
            sizes[s]=cur.fetchall()
    c.close()
    (RESULTS/'plans.json').write_text(json.dumps(plans,indent=2),encoding='utf-8')
    (RESULTS/'sizes.json').write_text(json.dumps(sizes,indent=2),encoding='utf-8')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--quick',action='store_true',help='100 SQL / 200 mixed samples per trial; preliminary tails')
    args=parser.parse_args()
    count=100 if args.quick else 1000
    checks=verify()
    (RESULTS/'checks.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    plans_and_sizes()
    rows=[]; summaries=[]
    def record(case,variant,trial,samples,seconds):
        for i,ms in enumerate(samples): rows.append((case,variant,trial,i,ms))
        summaries.append(dict(case=case,variant=variant,trial=trial,n=len(samples),errors=0,
                              p50_ms=percentile(samples,.5),p95_ms=percentile(samples,.95),
                              p99_ms=percentile(samples,.99),mean_ms=statistics.mean(samples),
                              elapsed_s=seconds,ops_s=len(samples)/seconds))
        print(case,variant,trial,'p95=',round(percentile(samples,.95),3),'p99=',round(percentile(samples,.99),3),flush=True)
    # Same inputs each side; alternating order reduces systematic first-run bias.
    for trial in range(1,4):
        variants=['baseline','tuned'] if trial%2 else ['tuned','baseline']
        for name in QUERIES:
            for s in variants:
                c=connect()
                for i in range(60): query(c,name,s,i)
                samples=[]; t0=time.perf_counter()
                for i in range(count):
                    t=time.perf_counter_ns(); query(c,name,s,i)
                    samples.append((time.perf_counter_ns()-t)/1e6)
                record(name,s,trial,samples,time.perf_counter()-t0)
                c.close()
    # 16 concurrent workers; finite closed-loop batch, not a fixed arrival rate.
    for trial in range(1,4):
        variants=['new_connection','pool_primary','pool_replica','pool_split']
        if trial%2==0: variants.reverse()
        for variant in variants:
            pools=[]
            if variant=='pool_primary': pools=[Pool(PRIMARY,8)]
            elif variant=='pool_replica': pools=[Pool(REPLICA,8)]
            elif variant=='pool_split': pools=[Pool(PRIMARY,4),Pool(REPLICA,4)]
            def operation(i):
                t=time.perf_counter_ns()
                name='card' if i%10<8 else 'category'
                if pools:
                    pools[i%len(pools)].run(lambda c:query(c,name,'tuned',i))
                else:
                    c=connect()
                    try: query(c,name,'tuned',i)
                    finally: c.close()
                return (time.perf_counter_ns()-t)/1e6
            try:
                with ThreadPoolExecutor(max_workers=16) as ex:
                    list(ex.map(operation,range(100)))
                    t0=time.perf_counter(); samples=list(ex.map(operation,range(count*2)))
                    seconds=time.perf_counter()-t0
                record('read_mix',variant,trial,samples,seconds)
            finally:
                for pool in pools: pool.close()
    # Measure write cost separately, after read phases, with real commit and WAL.
    write_sql=(ROOT/'sql/write.sql').read_text(encoding='utf-8')
    for trial in range(1,4):
        for s in (['baseline','tuned'] if trial%2 else ['tuned','baseline']):
            c=connect(); samples=[]; t0=time.perf_counter()
            with c.cursor() as cur:
                ids=[hashlib.md5(str(i+100).encode()).hexdigest() for i in range(count)]
                cur.execute(f'SELECT id::text,version FROM {s}.products WHERE id=ANY(%s::uuid[])',(ids,))
                versions=dict(cur.fetchall())
                t0=time.perf_counter()
                for i in range(count):
                    ident=hashlib.md5(str(i+100).encode()).hexdigest()
                    expected=versions[str(uuid.UUID(ident))]
                    t=time.perf_counter_ns()
                    cur.execute(write_sql.replace('tuned.',s+'.'),(10000+trial,ident,expected))
                    assert len(cur.fetchall())==1
                    samples.append((time.perf_counter_ns()-t)/1e6)
            record('write_outbox',s,trial,samples,time.perf_counter()-t0)
            c.close()
    # Preserve raw evidence even if subsequent diagnostics fail.
    with (RESULTS/'raw.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f); w.writerow(['case','variant','trial','sample','latency_ms']); w.writerows(rows)
    with (RESULTS/'summary.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(summaries[0])); w.writeheader(); w.writerows(summaries)
    (RESULTS/'checks.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
    print('Finished:',len(rows),'successful samples',flush=True)

if __name__=='__main__': main()
