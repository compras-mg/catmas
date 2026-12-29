"""Bounded, immutable deltas. Complete catalogues are transient/current only.

Objects are compressed and bounded for GitHub Pages. Full database versions
remain in Git history; this module does not rewrite existing commits.
"""
from __future__ import annotations
import collections
import contextlib
import datetime as dt
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import uuid

FIELDS = ('spec','material_nome','situacao','material_codigo','servico_id','grupo','classe',
          'natureza','agricultura_familiar','sustentavel','ok_registro_precos',
          'especificacao_longa','linhas_fornecimento','elementos_codigos','complementacao_especificacao')
LIST_FIELDS = {'linhas_fornecimento','elementos_codigos'}
MAX_BLOCK = 1024 * 1024
BUCKETS = 8

def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(',', ':'),allow_nan=False).encode()

def sha(data):
    return hashlib.sha256(data).hexdigest()

def atomic(path, data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)

@contextlib.contextmanager
def locked(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    lock=root/'.writer.lock'
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    try:
        os.write(fd,str(os.getpid()).encode());os.close(fd)
        yield
    finally:
        lock.unlink(missing_ok=True)

def read_json(path):
    return json.loads(Path(path).read_bytes())

def put(root, value):
    raw=encode(value)
    if len(raw)>MAX_BLOCK:
        raise ValueError('Bloco excede limite; nao publicado.')
    packed=gzip.compress(raw,mtime=0)
    name='objects/'+sha(packed)+'.json.gz'
    path=Path(root)/name
    if path.exists():
        if sha(path.read_bytes())!=sha(packed):raise ValueError('Objeto existente corrompido.')
    else:atomic(path,packed)
    return {'path':name,'sha256':sha(packed),'bytes':len(packed)}

def get(root, ref):
    path=Path(root)/ref['path']
    if not path.resolve().is_relative_to(Path(root).resolve()):raise ValueError('Caminho invalido.')
    raw=path.read_bytes()
    if sha(raw)!=ref['sha256']:raise ValueError('Hash divergente.')
    return json.loads(gzip.decompress(raw))

def same(field, old, new):
    if type(old) is type(new) and old==new:return True
    if field in LIST_FIELDS and isinstance(old,str) and isinstance(new,str):
        # A semicolon is the list separator; duplicates remain significant.
        return collections.Counter(x.strip() for x in old.split(';')) == collections.Counter(x.strip() for x in new.split(';'))
    return False

def compare(before, after):
    """Stream both databases by stable identity; no catalogue held in RAM."""
    connections=[]
    try:
        columns=[]
        for path in (before,after):
            db=sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
            connections.append(db)
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Banco invalido.')
            cols={r[1] for r in db.execute('PRAGMA table_info(items)')}
            if not {'item_id','codigo','tipo'}.issubset(cols):raise ValueError('Identidade ausente.')
            invalid=db.execute("SELECT 1 FROM items WHERE item_id IS NULL OR typeof(item_id)<>'integer' OR item_id<1 OR codigo IS NULL OR length(codigo)<>9 OR codigo GLOB '*[^0-9]*' OR tipo NOT IN ('MATERIAL','SERVICO') OR tipo IS NULL LIMIT 1").fetchone()
            if invalid or db.execute('SELECT item_id FROM items GROUP BY item_id HAVING COUNT(*)>1 LIMIT 1').fetchone():raise ValueError('Identidade invalida ou duplicada.')
            columns.append(cols)
        fields=[f for f in FIELDS if f in columns[0]&columns[1]]
        selected=['item_id','codigo','tipo']+fields
        cursors=[iter(db.execute('SELECT '+','.join(selected)+' FROM items ORDER BY item_id')) for db in connections]
        a,b=(next(c,None) for c in cursors)
        while a is not None or b is not None:
            if b is None or a is not None and a[0]<b[0]:
                yield [a[0],a[1],'@saida',{'tipo':a[2]},None,'presenca'];a=next(cursors[0],None);continue
            if a is None or b[0]<a[0]:
                yield [b[0],b[1],'@entrada',None,{'tipo':b[2]},'presenca'];b=next(cursors[1],None);continue
            if a[1:3]!=b[1:3]:
                raise ValueError('Identidade divergente; lote preservado para revisao.')
            for i,field in enumerate(fields,3):
                if not same(field,a[i],b[i]):yield [b[0],b[1],field,a[i],b[i],'outra_diferenca']
            a=next(cursors[0],None);b=next(cursors[1],None)
        missing=set(FIELDS)&(columns[0]^columns[1])
        if missing:raise ValueError('Mudanca de esquema requer revisao: '+','.join(sorted(missing)))
    finally:
        for db in connections:db.close()

def add_interval(root, manifest, source, records, *, legacy=False):
    """Stage objects only; caller publishes the resulting manifest last."""
    key=sha(encode([source['before'],source['after']]))
    year=dt.datetime.fromisoformat(source['published_after'].replace('Z','+00:00')).astimezone(dt.timezone(dt.timedelta(hours=-3))).strftime('%Y')
    pages=list(manifest.get('years',{}).get(year,[]))
    index=get(root,pages[-1]) if pages else {'schema':2,'intervals':[]}
    if any(i['key']==key for i in index['intervals']):
        raise ValueError('Intervalo ja existe; retomar pela confirmacao do ciclo.')
    # Spool partitions to disk: bounded memory even during legacy migration.
    blocks=[];count=0;content_hash=hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix='catmas-delta-') as tmp:
        handles={}
        try:
            for row in records:
                ident=row[0]
                if isinstance(ident,bool) or not isinstance(ident,int) or ident<1:raise ValueError('ID invalido.')
                bucket=ident%BUCKETS
                data=encode(row)+b'\n'
                if len(data)+256>MAX_BLOCK:raise ValueError('Registro individual excede bloco; lote nao publicado.')
                if bucket not in handles:handles[bucket]=open(Path(tmp)/str(bucket),'wb')
                handles[bucket].write(data);content_hash.update(data);count+=1
        finally:
            for f in handles.values():f.close()
        for bucket in sorted(handles):
            chunk=[];size=64
            def flush():
                if not chunk:return
                ref=put(root,{'schema':2,'rows':chunk})
                blocks.append(dict(ref,bucket=bucket,rows=len(chunk)))
            with open(Path(tmp)/str(bucket),'rb') as f:
                for line in f:
                    if size+len(line)>MAX_BLOCK-128:flush();chunk=[];size=64
                    chunk.append(json.loads(line));size+=len(line)
            flush()
    interval={'key':key,'source':source,'rows':count,'blocks':blocks,'legacy':legacy,'records_sha256':content_hash.hexdigest()}
    # Index pages are bounded too. A year can have multiple immutable pages.
    if len(encode({'schema':2,'intervals':[interval]}))>MAX_BLOCK:
        raise ValueError('Indice de intervalo excede limite; reduzir tamanho da carga.')
    if len(encode(dict(index,intervals=index['intervals']+[interval])))>MAX_BLOCK:
        pages.append(put(root,{'schema':2,'intervals':[interval]}))
    else:
        index['intervals'].append(interval)
        if pages:pages[-1]=put(root,index)
        else:pages.append(put(root,index))
    updated=dict(manifest,schema=2,years=dict(manifest.get('years',{})))
    updated['years'][year]=pages
    return updated,interval

def new_manifest():return {'schema':2,'buckets':BUCKETS,'years':{}}

def migrate(legacy, root, expected):
    """Preserve every legacy record exactly, without retaining full catalogues."""
    root=Path(root)
    with locked(root),tempfile.TemporaryDirectory(prefix='catmas-migration-') as tmp:
        spool={};sources=None;original=collections.Counter()
        try:
            for bucket in range(8):
                data=(Path(legacy)/f'{bucket}.json').read_bytes()
                if sha(data)!=expected[f'base-diffs-v1/{bucket}.json']:raise ValueError('Legado sem hash valido.')
                doc=json.loads(data);del data
                if doc.get('schema')!=1:raise ValueError('Schema legado invalido.')
                if sources is None:sources=doc['sources']
                elif sources!=doc['sources']:raise ValueError('Fontes legadas divergentes.')
                for ident,rows in doc['items'].items():
                    if int(ident)%8!=bucket:raise ValueError('Particao legada invalida.')
                    for row in rows:
                        if len(row)!=7 or not 0<=row[6]<len(sources):raise ValueError('Registro legado invalido.')
                        pos=row[6]
                        if pos not in spool:spool[pos]=open(Path(tmp)/str(pos),'wb')
                        # Preserve original record ID and classification.
                        record=[int(ident),row[1],row[2],row[3],row[4],row[5],row[0]]
                        spool[pos].write(encode(record)+b'\n');original[pos]+=1
                del doc
        finally:
            for f in spool.values():f.close()
        manifest=new_manifest();counts=[]
        for pos,source in enumerate(sources or []):
            if pos in spool:
                with open(Path(tmp)/str(pos),'rb') as f:
                    manifest,interval=add_interval(root,manifest,source,(json.loads(line) for line in f),legacy=True)
            else:manifest,interval=add_interval(root,manifest,source,[],legacy=True)
            if interval['rows']!=original[pos]:raise ValueError('Contagem migrada divergente.')
            counts.append(interval['rows'])
        ref=put(root,manifest)
        receipt={'schema':2,'manifest':ref,'rows':sum(counts),'interval_counts':counts}
        atomic(root/'migracao.json',encode(receipt))
        return receipt

def decompress(source,dest):
    with gzip.open(source,'rb') as a,open(dest,'wb') as b:shutil.copyfileobj(a,b)
