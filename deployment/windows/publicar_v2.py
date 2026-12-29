"""GitHub-only publisher: current DBs + bounded gzip differences, one push."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import tempfile
import time
import urllib.request
import diferencas_incrementais as legacy
import diferencas_v2 as v2

CLIENTS=('index.html','history.html','base-comparison-v1.js','catmas-diff-v2.js','rastreador/worker.js','rastreador/content.js')

def hydrate(repo, head, root, ref):
    path=root/ref['path']
    if not path.exists() or v2.sha(path.read_bytes())!=ref['sha256']:
        v2.atomic(path,repo.data(head,ref['path']))
    return v2.get(root,ref)

def commit(repo, head, files, remove):
    repo.run(['read-tree',head])
    for path in remove:repo.run(['update-index','--force-remove','--',path])
    for name,path in files.items():
        blob=repo.run(['hash-object','-w',str(path.resolve())]).decode().strip()
        repo.run(['update-index','--add','--cacheinfo','100644',blob,name])
    tree=repo.run(['write-tree']).decode().strip()
    return repo.run(['commit-tree',tree,'-p',head],b'CATMAS: bases atuais e diferencas compactadas v2\n').decode().strip()

def reachable(root, ref):
    files={ref['path']:root/ref['path']}
    manifest=v2.get(root,ref)
    for pages in manifest['years'].values():
        for page in pages:
            files[page['path']]=root/page['path']
            for interval in v2.get(root,page)['intervals']:
                for block in interval['blocks']:files[block['path']]=root/block['path']
    return files

def publish(gh, root, folder, meta, publisher, validate_remote):
    root,folder=Path(root)/'v2',Path(folder)
    with v2.locked(root):
        repo=legacy.Repository(gh,root/'git',publisher.GIT_URL,publisher.BRANCH)
        head=repo.fetch();current=repo.json(head,'atualizacao.json')
        if current['cycle_id']==meta['cycle_id']:
            if any(current.get(k)!=meta[k] for k in ('data_sha256','history_sha256')):raise ValueError('Ciclo com hashes divergentes.')
            if current.get('content_differences',{}).get('schema')==2:return receipt(head,current,meta)
        if dt.datetime.fromisoformat(current['updated_at'])>dt.datetime.fromisoformat(meta['updated_at']):raise ValueError('Lote antigo; revisar pendencia antes de publicar.')
        validate_remote(meta,current)
        archive=root/'archive';archive.mkdir(exist_ok=True)
        ref=current.get('content_differences',{}).get('manifest')
        remove=[]
        if ref:
            manifest=hydrate(repo,head,archive,ref)
            for pages in manifest['years'].values():
                for page in pages:hydrate(repo,head,archive,page)
        else:
            legacy_folder=root/'legacy';legacy_folder.mkdir(exist_ok=True)
            for i in range(8):v2.atomic(legacy_folder/f'{i}.json',repo.data(head,f'base-diffs-v1/{i}.json'))
            migration=v2.migrate(legacy_folder,archive,current['content_differences']['sha256'])
            manifest=v2.get(archive,migration['manifest'])
            # All legacy values and original IDs are in bounded immutable gzip objects.
            remove=[f'base-diffs-v1/{i}.json' for i in range(8)]
        if current['cycle_id']!=meta['cycle_id']:
            with tempfile.TemporaryDirectory(prefix='catmas-current-') as tmp:
                a,b=Path(tmp)/'old.db',Path(tmp)/'new.db'
                packed=Path(tmp)/'old.db.gz'
                if current.get('data_parts'):
                    with packed.open('wb') as f:
                        for part in current['data_parts']:
                            data=repo.data(head,part['path'])
                            if v2.sha(data)!=part['sha256']:raise ValueError('Parte da base divergente.')
                            f.write(data)
                else:packed.write_bytes(repo.data(head,'data.db.gz'))
                if v2.sha(packed.read_bytes())!=current['data_sha256']:raise ValueError('Base anterior divergente.')
                v2.decompress(packed,a);v2.decompress(folder/'data.db.gz',b)
                source={'before':current['cycle_id'],'after':meta['cycle_id'],'published_before':current['updated_at'],'published_after':meta['updated_at']}
                manifest,interval=v2.add_interval(archive,manifest,source,v2.compare(a,b))
        ref=v2.put(archive,manifest)
        served=dict(meta,content_differences={'schema':2,'manifest':ref,'normalization':'listas-multiconjunto-v1'})
        files={}
        # Hydrate existing index refs; old blocks already exist remotely. Only new
        # objects enter the commit, so no complete history rewrite per cycle.
        for path,file in reachable(archive,ref).items():
            if file.exists():files[path]=file
            elif not repo.exists(head,path):raise ValueError('Objeto de historico ausente.')
        # Complete current bases are also split below GitHub's per-file limit.
        # Splitting does not change gzip bytes or total download size.
        for filename,key in [('data.db.gz','data_sha256'),('history.db.gz','history_sha256')]:
            file=folder/filename
            if v2.sha(file.read_bytes())!=served[key]:raise ValueError('Lote alterado.')
            stem=filename.split('.')[0];parts=[]
            with file.open('rb') as f:
                while data:=f.read(16*1024*1024):
                    name='current/'+v2.sha(data)+'.part'
                    local=root/name;v2.atomic(local,data);files[name]=local
                    parts.append({'path':name,'sha256':v2.sha(data),'bytes':len(data)})
            served[stem+'_parts']=parts
            remove.append(filename)
        prior_parts=[p['path'] for kind in ('data_parts','history_parts') for p in current.get(kind,[])]
        active={p['path'] for kind in ('data_parts','history_parts') for p in served[kind]}
        remove.extend(path for path in prior_parts if path not in active)
        bundle=Path(__file__).resolve().parent/'site-v2'
        expected=v2.read_json(bundle/'manifesto.json')
        # Activation must not overwrite unreviewed edits to published pages.
        for filename in CLIENTS:
            file=bundle/filename
            if v2.sha(file.read_bytes())!=expected['new'][filename]:raise ValueError('Pacote de paginas alterado.')
            if repo.exists(head,filename) and v2.sha(repo.data(head,filename)) not in (expected['old'].get(filename),expected['new'][filename]):raise ValueError('Pagina remota mudou; revisar antes de ativar: '+filename)
            files[filename]=file
        metadata=root/'prepared-atualizacao.json';v2.atomic(metadata,v2.encode(served));files['atualizacao.json']=metadata
        new=commit(repo,head,files,remove)
        record=receipt(new,served,meta);v2.atomic(folder/'diferencas-recibo.json',v2.encode(record))
        # No force. On conflict retry from latest remote and regenerate differences.
        repo.push(new)
        if repo.fetch()!=new:raise ValueError('Publicacao concorrente; retomar retry.')
        return record

def receipt(commit, served, requested):
    return {'commit':commit,'requested_cycle':requested['cycle_id'],'metadata':served,
            'last_processed':served['cycle_id'],'format':2}

def verify_content(metadata, url):
    # Verify root, paged indexes and every compressed block before confirmation.
    def read(ref):
        with urllib.request.urlopen(url+ref['path']+'?v='+ref['sha256'],timeout=90) as f:data=f.read()
        if v2.sha(data)!=ref['sha256'] or len(data)!=ref['bytes']:raise ValueError('Historico servido divergente.')
        import gzip
        return json.loads(gzip.decompress(data))
    manifest=read(metadata['content_differences']['manifest'])
    for pages in manifest['years'].values():
        for page in pages:
            for interval in read(page)['intervals']:
                for block in interval['blocks']:read(block)

def verify_publication(metadata, url, timeout=600):
    deadline=time.monotonic()+timeout
    while True:
        try:
            with urllib.request.urlopen(url+'atualizacao.json?v='+metadata['cycle_id'],timeout=60) as f:remote=json.load(f)
            if any(remote.get(k)!=metadata[k] for k in ('cycle_id','data_sha256','history_sha256')):raise ValueError('Aguardando nova carga.')
            for kind in ('data','history'):
                digest=hashlib.sha256()
                for part in metadata[kind+'_parts']:
                    with urllib.request.urlopen(url+part['path'],timeout=90) as f:data=f.read()
                    if v2.sha(data)!=part['sha256']:raise ValueError('Parte servida divergente.')
                    digest.update(data)
                if digest.hexdigest()!=metadata[kind+'_sha256']:raise ValueError('Base servida divergente.')
            for name in ('index.html','history.html','rastreador/worker.js'):
                with urllib.request.urlopen(url+name+'?v='+metadata['cycle_id'],timeout=60) as f:body=f.read().decode()
                if 'catmas-diff-v2.js' not in body:raise ValueError('Pagina v2 ainda nao servida.')
            return
        except Exception:
            if time.monotonic()>=deadline:raise ValueError('Envio preservado; Pages nao confirmado. Retome retry.') from None
            time.sleep(15)
