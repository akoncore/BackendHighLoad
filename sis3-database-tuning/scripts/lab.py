"""Isolated PostgreSQL 16 lab; does not connect to installed system databases."""
import argparse, json, os, platform, subprocess, sys, time, tempfile
from pathlib import Path
import psycopg2

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / '.runtime'
RESULTS = ROOT / 'results'
PRIMARY = 'host=127.0.0.1 port=55433 dbname=sis3 user=sis3 connect_timeout=5'
REPLICA = 'host=127.0.0.1 port=55434 dbname=sis3 user=sis3 connect_timeout=5'

def connect(dsn=PRIMARY):
    c = psycopg2.connect(dsn, options='-c statement_timeout=30000 -c timezone=UTC')
    c.autocommit = True
    return c

def command(bin_dir, name, *args):
    # Real file avoids inherited PIPE handles keeping communicate() open on Windows.
    with tempfile.TemporaryFile() as log:
        p = subprocess.run([str(bin_dir / (name + ('.exe' if os.name == 'nt' else ''))), *map(str,args)],
                           stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        log.seek(0)
        output=log.read().decode('utf-8',errors='replace')
    if p.returncode: raise RuntimeError(output)
    return output

def start(bin_dir, node):
    command(bin_dir,'pg_ctl','-D',RUNTIME/node,'-l',RUNTIME/(node+'.log'),'-w','start')

def stop(bin_dir):
    for node in ('replica','primary'):
        if (RUNTIME/node/'postmaster.pid').exists():
            command(bin_dir,'pg_ctl','-D',RUNTIME/node,'-m','fast','-w','stop')

def prepare(bin_dir):
    if RUNTIME.exists():
        raise RuntimeError('.runtime already exists; keep previous data safe. Use start or stop, or move the directory yourself.')
    RUNTIME.mkdir()
    RESULTS.mkdir(exist_ok=True)
    command(bin_dir,'initdb','-D',RUNTIME/'primary','-U','sis3','--auth=trust','--encoding=UTF8','--locale=C')
    with (RUNTIME/'primary'/'postgresql.conf').open('a') as f:
        f.write("\nlisten_addresses='127.0.0.1'\nport=55433\nshared_buffers='128MB'\nwork_mem='4MB'\nmax_connections=80\nwal_level=replica\nmax_wal_senders=3\nmax_replication_slots=3\nwal_keep_size='128MB'\nmax_slot_wal_keep_size='1GB'\nhot_standby=on\n")
    start(bin_dir,'primary')
    c = connect(PRIMARY.replace('dbname=sis3','dbname=postgres'))
    c.cursor().execute('CREATE DATABASE sis3')
    c.close()
    c = connect()
    cur = c.cursor()
    cur.execute('SET statement_timeout=0')
    schema = (ROOT.parent/'product-catalog-design/db/schema.sql').read_text(encoding='utf-8')
    for s in ('baseline','tuned'):
        print('Loading',s,flush=True)
        cur.execute(f'CREATE SCHEMA {s}; SET search_path TO {s},public')
        cur.execute(schema)
        cur.execute((ROOT/'sql/seed.sql').read_text(encoding='utf-8'))
        if s == 'tuned':
            cur.execute((ROOT/'sql/tune.sql').read_text(encoding='utf-8'))
    print('Vacuum/analyze',flush=True)
    cur.execute('VACUUM (ANALYZE)')
    cur.execute('CHECKPOINT')
    cur.execute('SELECT version()')
    meta = {'postgres':cur.fetchone()[0], 'python':sys.version, 'platform':platform.platform(),
            'cpu_count':os.cpu_count(), 'products_per_schema':1000000,'outbox_per_schema':1000000,
            'source_commit':'bc1240f82ac13e345b8f04f25e3a4808f438edcf',
            'date':'2026-11-28','primary_port':55433,'replica_port':55434}
    cur.execute("SELECT name,setting,unit FROM pg_settings WHERE name IN ('shared_buffers','work_mem','max_connections','fsync','synchronous_commit','full_page_writes','max_parallel_workers_per_gather')")
    meta['settings'] = cur.fetchall()
    (RESULTS/'environment.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
    c.close()
    print('Creating streaming standby',flush=True)
    command(bin_dir,'pg_basebackup','-h','127.0.0.1','-p','55433','-U','sis3','-D',RUNTIME/'replica',
            '-R','-X','stream','-C','-S','sis3_standby','--checkpoint=fast')
    with (RUNTIME/'replica'/'postgresql.conf').open('a') as f:
        f.write('\nport=55434\n')
    start(bin_dir,'replica')
    print('Ready: primary 55433, replica 55434',flush=True)

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('action',choices=['prepare','start','stop'])
    p.add_argument('--pg-bin',type=Path,default=Path('C:/Program Files/PostgreSQL/16/bin'))
    a = p.parse_args()
    if a.action == 'prepare':
        try: prepare(a.pg_bin)
        except BaseException:
            stop(a.pg_bin)
            raise
    elif a.action == 'start':
        start(a.pg_bin,'primary')
        start(a.pg_bin,'replica')
    else: stop(a.pg_bin)
