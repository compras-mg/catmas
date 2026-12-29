import collections
import gzip
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import subprocess
import types
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'deployment/windows'))
import diferencas_v2 as v
import publicar_v2 as pub

SOURCE={'before':'a'*40,'after':'b'*40,'published_before':'2026-11-29T12:00:00-03:00','published_after':'2026-11-30T06:00:00-03:00'}

def all_rows(root, manifest):
    for pages in manifest['years'].values():
        for ref in pages:
            for interval in v.get(root,ref)['intervals']:
                for block in interval['blocks']:
                    yield from v.get(root,block)['rows']

def db(path,rows):
    with sqlite3.connect(path) as c:
        c.execute('CREATE TABLE items(item_id INTEGER,codigo TEXT,tipo TEXT,spec TEXT,linhas_fornecimento TEXT,elementos_codigos TEXT,complementacao_especificacao TEXT)')
        c.executemany('INSERT INTO items VALUES(?,?,?,?,?,?,?)',rows)

class V2Tests(unittest.TestCase):
    def test_lists_and_literal_fields(self):
        self.assertTrue(v.same('linhas_fornecimento','A; B','B; A'))
        for field,a,b in [('spec','A; B','B; A'),('elementos_codigos','A; A; B','B; A'),('spec',None,''),('linhas_fornecimento','Á; B','A; B')]:self.assertFalse(v.same(field,a,b))

    def test_streaming_diff_and_identity(self):
        with tempfile.TemporaryDirectory() as t:
            a,b=Path(t)/'a.db',Path(t)/'b.db'
            db(a,[(1,'000000001','MATERIAL','A','A; B','1; 2',None),(2,'000000002','MATERIAL','B','','','')])
            db(b,[(1,'000000001','MATERIAL','B','B; A','2; 1',''),(3,'000000003','MATERIAL','C','','','')])
            rows=list(v.compare(a,b));self.assertEqual([r[2] for r in rows],['spec','complementacao_especificacao','@saida','@entrada'])
            with sqlite3.connect(b) as c:c.execute("UPDATE items SET codigo='000000999' WHERE item_id=1")
            with self.assertRaisesRegex(ValueError,'Identidade divergente'):list(v.compare(a,b))

    def test_migration_preserves_ids_values_and_sources(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);legacy=root/'legacy';legacy.mkdir();store=root/'store'
            expected={};original=[]
            for i in range(8):
                ident=i+8;row=['legacy-'+str(i),'000000001','spec',None,'Á; B','somente_diacriticos',0]
                doc={'schema':1,'sources':[SOURCE],'items':{str(ident):[row]}}
                raw=v.encode(doc);(legacy/f'{i}.json').write_bytes(raw);expected[f'base-diffs-v1/{i}.json']=v.sha(raw)
                original.append([ident,*row[1:6],row[0]])
            receipt=v.migrate(legacy,store,expected);self.assertEqual(receipt['rows'],8)
            manifest=v.get(store,receipt['manifest']);self.assertCountEqual(all_rows(store,manifest),original)
            for pages in manifest['years'].values():
                for ref in pages:self.assertEqual(v.get(store,ref)['intervals'][0]['source'],SOURCE)
            target=store/receipt['manifest']['path'];target.write_bytes(b'bad')
            with self.assertRaises(ValueError):v.get(store,receipt['manifest'])

    def test_bounded_chunks_empty_interval_and_duplicate(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);old=v.MAX_BLOCK
            try:
                v.MAX_BLOCK=4096
                manifest,interval=v.add_interval(root,v.new_manifest(),SOURCE,([256,'000000001','spec','X'*400,'Y'*400,'outra_diferenca'] for _ in range(12)))
                self.assertGreater(len(interval['blocks']),1)
                self.assertEqual(len(list(all_rows(root,manifest))),12)
                for ref in interval['blocks']:self.assertLessEqual(len(gzip.decompress((root/ref['path']).read_bytes())),4096)
                with self.assertRaises(ValueError):v.add_interval(root,manifest,SOURCE,[])
                second=dict(SOURCE,before='b'*40,after='c'*40)
                manifest,interval=v.add_interval(root,manifest,second,[]);self.assertEqual(interval['rows'],0)
            finally:v.MAX_BLOCK=old

    def test_lock_does_not_steal_active_writer(self):
        with tempfile.TemporaryDirectory() as t:
            with v.locked(t):
                with self.assertRaises(FileExistsError):
                    with v.locked(t):pass
            self.assertFalse((Path(t)/'.writer.lock').exists())

    def test_real_git_publication_retry_and_next_cycle(self):
        class Git:
            def git_run(self,args,cwd,payload=None):
                r=subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.test',*args],cwd=cwd,input=payload,capture_output=True)
                if r.returncode:raise RuntimeError(r.stderr.decode())
                return r.stdout
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);remote=root/'remote';remote.mkdir();git=Git()
            git.git_run(['init','--bare','--quiet'],remote)
            seed=root/'seed';seed.mkdir();git.git_run(['init','--quiet'],seed);git.git_run(['checkout','-b','gh-pages'],seed)
            original=ROOT/'deployment/windows/site-v2'
            for name in pub.CLIENTS:
                if name=='catmas-diff-v2.js':continue
                target=seed/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((original/name).read_bytes())
            def batch(name,cycle,spec,when):
                path=root/name;path.mkdir();db(path/'data.db',[(1,'000000001','MATERIAL',spec,'A; B','1; 2','')])
                data=gzip.compress((path/'data.db').read_bytes(),mtime=0);(path/'data.db.gz').write_bytes(data)
                hist=gzip.compress(b'history fixture',mtime=0);(path/'history.db.gz').write_bytes(hist)
                meta={'cycle_id':cycle*32,'updated_at':when,'data_sha256':v.sha(data),'history_sha256':v.sha(hist),'items':1}
                return path,meta
            baseline,meta=batch('baseline','a','old','2026-11-29T06:00:00-03:00')
            legacy_hashes={}
            for i in range(8):
                data=v.encode({'schema':1,'sources':[],'items':{}});p=seed/f'base-diffs-v1/{i}.json';p.parent.mkdir(exist_ok=True);p.write_bytes(data);legacy_hashes[f'base-diffs-v1/{i}.json']=v.sha(data)
            meta['content_differences']={'schema':1,'sha256':legacy_hashes}
            (seed/'atualizacao.json').write_bytes(v.encode(meta))
            for name in ('data.db.gz','history.db.gz'):(seed/name).write_bytes((baseline/name).read_bytes())
            git.git_run(['add','.'],seed);git.git_run(['commit','-qm','baseline'],seed);git.git_run(['push','--quiet',str(remote),'HEAD:gh-pages'],seed)
            publisher=types.SimpleNamespace(GIT_URL=str(remote),BRANCH='gh-pages')
            folder,meta=batch('new','b','new','2026-11-30T06:00:00-03:00')
            result=pub.publish(git,root/'state',folder,meta,publisher,lambda a,b:None)
            head=git.git_run(['rev-parse','refs/heads/gh-pages'],remote).decode().strip();self.assertEqual(head,result['commit'])
            committed=json.loads(git.git_run(['show',head+':atualizacao.json'],remote))
            self.assertEqual(committed['content_differences']['schema'],2)
            self.assertTrue(committed['data_parts'])
            names=git.git_run(['ls-tree','-r','--name-only',head],remote).decode().splitlines()
            self.assertNotIn('data.db.gz',names);self.assertNotIn('base-diffs-v1/0.json',names)
            again=pub.publish(git,root/'state',folder,meta,publisher,lambda a,b:None);self.assertEqual(again['commit'],head)
            newer,newmeta=batch('next','c','newest','2026-12-01T06:00:00-03:00')
            result=pub.publish(git,root/'state',newer,newmeta,publisher,lambda a,b:None)
            self.assertNotEqual(result['commit'],head)
            # No publication can silently replace edited pages.
            fourth,fourthmeta=batch('bad','d','bad','2026-12-02T06:00:00-03:00')
            (fourth/'data.db.gz').write_bytes(b'broken')
            with self.assertRaises(Exception):pub.publish(git,root/'state',fourth,fourthmeta,publisher,lambda a,b:None)
            self.assertEqual(git.git_run(['rev-parse','refs/heads/gh-pages'],remote).decode().strip(),result['commit'])

if __name__=='__main__':unittest.main()
