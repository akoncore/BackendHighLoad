"""Reproducible isolated Windows PostgreSQL + Redis HTTP lab. Never uses system databases."""
import argparse, concurrent.futures, csv, json, math, os, platform, subprocess, threading, time, uuid, tempfile
from pathlib import Path
from datetime import datetime, timezone
import requests
import psycopg2
ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/'.runtime'; OUT=ROOT/'results'
FLAGS=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0

def command(args):
    # Windows background PostgreSQL inherits pipe handles; use a file to avoid waiting for EOF.
    with tempfile.TemporaryFile() as log:
        p=subprocess.run([str(x) for x in args],stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=FLAGS)
        log.seek(0);output=log.read().decode(errors='replace')
    if p.returncode: raise RuntimeError(output)
    return output

def start(args, name, env=None):
    log=(RUN/(name+'.log')).open('w')
    p=subprocess.Popen([str(x) for x in args],stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,env=env,creationflags=FLAGS)
    log.close();return p

def stop(p):
    if p and p.poll() is None:
        p.terminate()
        try:p.wait(15)
        except subprocess.TimeoutExpired:p.kill();p.wait()

def wait_http(p):
    for _ in range(90):
        if p.poll() is not None: raise RuntimeError('Application exited; inspect .runtime logs')
        try:
            if requests.get('http://127.0.0.1:18084/actuator/health/readiness',timeout=1).status_code==200:return
        except requests.RequestException:pass
        time.sleep(1)
    raise RuntimeError('Application readiness timeout')

def main(a):
    RUN.mkdir(exist_ok=True);OUT.mkdir(exist_ok=True)
    data=RUN/'postgres';pg=a.pg_bin;app=redis=None;pg_started=False
    if not data.exists():
        command([pg/'initdb.exe','-D',data,'-U','sis4','--auth=trust','--encoding=UTF8','--locale=C'])
        with (data/'postgresql.conf').open('a') as f:
            f.write("\nlisten_addresses='127.0.0.1'\nport=55444\nshared_buffers='128MB'\nmax_connections=80\n")
    try:
        command([pg/'pg_ctl.exe','-D',data,'-l',RUN/'postgres.log','-w','start']);pg_started=True
        c=psycopg2.connect('host=127.0.0.1 port=55444 dbname=postgres user=sis4');c.autocommit=True
        with c.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname='catalog4'")
            if not cur.fetchone():cur.execute('CREATE DATABASE catalog4')
        c.close()
        redis=start([a.redis,'--bind','127.0.0.1','--port','16384','--save','','--appendonly','no','--maxmemory','128mb','--maxmemory-policy','allkeys-lru'],'redis')
        env=os.environ.copy();env.update(DB_URL='jdbc:postgresql://127.0.0.1:55444/catalog4?connectTimeout=2&socketTimeout=5',DB_USER='sis4',DB_PASSWORD='',REDIS_HOST='127.0.0.1',REDIS_PORT='16384',PORT='18084',GRPC_PORT='19094',EVENTS_ENABLED='false')
        rows=[];summaries=[];ids=[];metrics={};checks={}
        for enabled in [False,True]:
            env['CACHE_ENABLED']=str(enabled).lower()
            app=start([a.java,'-jar',ROOT/'target/catalog-scale-out-1.0.0.jar'],'app-'+str(enabled),env);wait_http(app)
            base='http://127.0.0.1:18084';body={'title':'benchmark','price':'100.00','stock':5,'currency':'KZT','category_id':1}
            if not ids:
                for _ in range(100):
                    response=requests.post(base+'/api/v1/products',json=body,headers={'Idempotency-Key':str(uuid.uuid4())},timeout=5)
                    response.raise_for_status();ids.append(response.json()['id'])
            for i in range(500):requests.get(base+'/api/v1/products/'+ids[i%100],timeout=5).raise_for_status()
            local=threading.local()
            def request(i):
                if not hasattr(local,'session'):local.session=requests.Session()
                card=i%5!=0; ident=ids[i%100];path='/api/v1/products/'+ident if card else '/api/v1/products?limit=20'
                began=time.perf_counter();status=0;valid=False
                try:
                    res=local.session.get(base+path,timeout=5);status=res.status_code
                    valid=status==200 and (res.json().get('id')==ident if card else isinstance(res.json().get('items'),list))
                except (requests.RequestException,ValueError):pass
                return ('cache' if enabled else 'baseline',i,'card' if card else 'list',(time.perf_counter()-began)*1000,status,valid)
            for repeat in range(1,4):
                begin=time.perf_counter()
                with concurrent.futures.ThreadPoolExecutor(max_workers=a.clients) as pool:batch=list(pool.map(request,range(a.requests)))
                elapsed=time.perf_counter()-begin
                rows.extend([(repeat,*row) for row in batch]);lat=sorted(row[3] for row in batch)
                summary={'mode':'cache' if enabled else 'baseline','repeat':repeat,'requests':a.requests,'clients':a.clients,'seconds':elapsed,'rps':a.requests/elapsed,'p50_ms':lat[math.ceil(.5*len(lat))-1],'p95_ms':lat[math.ceil(.95*len(lat))-1],'p99_ms':lat[math.ceil(.99*len(lat))-1],'errors':sum(not row[5] for row in batch)}
                summaries.append(summary);print(json.dumps(summary),flush=True)
            metrics['cache' if enabled else 'baseline']=requests.get(base+'/actuator/prometheus',timeout=5).text
            if enabled:
                ident=ids[0];old=requests.get(base+'/api/v1/products/'+ident,timeout=5).json();body['title']='changed'
                updated=requests.put(base+'/api/v1/products/'+ident,json=body,headers={'If-Match':'"'+str(old['version'])+'"'},timeout=5);updated.raise_for_status()
                checks['update_evicts']=requests.get(base+'/api/v1/products/'+ident,timeout=5).json()['title']=='changed'
                stop(redis);redis=None
                t=time.perf_counter()
                for _ in range(20):requests.get(base+'/api/v1/products/'+ident,timeout=5).raise_for_status()
                checks['redis_outage_20_reads_seconds']=time.perf_counter()-t
                checks['redis_outage_fallback']=True
                checks['readiness_without_redis']=requests.get(base+'/actuator/health/readiness',timeout=5).status_code==200
            stop(app);app=None
        c=psycopg2.connect('host=127.0.0.1 port=55444 dbname=catalog4 user=sis4')
        with c.cursor() as cur:
            cur.execute('SELECT count(*) FROM event_outbox');checks['pending_events_with_publisher_disabled']=cur.fetchone()[0]
            cur.execute('SELECT version()');postgres=cur.fetchone()[0]
            cur.execute('SELECT count(*) FROM products');total_products=cur.fetchone()[0]
        c.close()
        with (OUT/'local-raw.csv').open('w',newline='') as f:
            writer=csv.writer(f);writer.writerow(['repeat','mode','request','endpoint','latency_ms','status','valid']);writer.writerows(rows)
        (OUT/'local-summary.json').write_text(json.dumps(summaries,indent=2))
        (OUT/'local-checks.json').write_text(json.dumps(checks,indent=2))
        (OUT/'environment.json').write_text(json.dumps({'measured_at_utc':datetime.now(timezone.utc).isoformat(),'platform':platform.platform(),'cpu_count':os.cpu_count(),'python':platform.python_version(),'postgres':postgres,'java':str(a.java),'requests_per_run':a.requests,'clients':a.clients,'working_set_products':len(ids),'total_products':total_products,'events_enabled':False,'kubernetes':False,'workload':'80% card, 20% list; 500 warmup; 3 repeats; closed-loop; client queue excluded from per-request latency'},indent=2))
        for name,value in metrics.items():(OUT/(name+'-prometheus.txt')).write_text(value)
        assert all(s['errors']==0 for s in summaries), 'Load errors present'
        assert checks['update_evicts'] and checks['readiness_without_redis']
    finally:
        stop(app);stop(redis)
        if pg_started:command([pg/'pg_ctl.exe','-D',data,'-m','fast','-w','stop'])
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--pg-bin',type=Path,default=Path('C:/Program Files/PostgreSQL/16/bin'))
    p.add_argument('--redis',type=Path,required=True);p.add_argument('--java',type=Path,default=Path('C:/Program Files/Java/jdk-22/bin/java.exe'))
    p.add_argument('--requests',type=int,default=3000);p.add_argument('--clients',type=int,default=32)
    main(p.parse_args())
