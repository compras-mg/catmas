"""Install the GitHub-only publisher under the existing extraction lock.

Requires the current installed rotina_integrada.py and preserves its other
changes. Does not modify credentials, task schedules, or pending batch data.
"""
import argparse
import datetime as dt
import hashlib
import os
from pathlib import Path
import shutil
import sys
import uuid

HERE=Path(__file__).resolve().parent

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--destino',type=Path,required=True)
    args=parser.parse_args();target=args.destino.resolve()
    if os.name!='nt':raise RuntimeError('Instalacao destinada ao Windows da rotina.')
    sys.path.insert(0,str(target))
    import extrair_catmas as extraction
    source=(target/'rotina_integrada.py').read_text(encoding='utf-8-sig')
    old='    return di.publish(gh, DIFF_STATE, folder, meta, p, patch_pages, MARKER, validate_remote, dc.patch)'
    new="    if (BASE/'ativar-v2.json').exists():\n        import publicar_v2\n        return publicar_v2.publish(gh, DIFF_STATE, folder, meta, p, validate_remote)\n"+old
    check='    di.verify_content(served,p.URL)'
    check_new="    if served.get('content_differences',{}).get('schema')==2:\n        import publicar_v2\n        publicar_v2.verify_content(served,p.URL)\n    else: di.verify_content(served,p.URL)"
    verify='def verify(meta, timeout=600):\n'
    verify_new=verify+"    if meta.get('content_differences',{}).get('schema')==2:\n        import publicar_v2\n        return publicar_v2.verify_publication(meta,p.URL,timeout)\n"
    if "import publicar_v2" in source:raise RuntimeError('Rotina ja tem integracao v2; conferir versao antes de reinstalar.')
    for a,b in ((old,new),(check,check_new),(verify,verify_new)):
        if source.count(a)!=1:raise RuntimeError('Rotina instalada diferente do trecho revisado; nada alterado.')
        source=source.replace(a,b)
    compile(source,'rotina_integrada.py','exec')
    files={'diferencas_v2.py':(HERE/'diferencas_v2.py').read_bytes(),'publicar_v2.py':(HERE/'publicar_v2.py').read_bytes(),'rotina_integrada.py':source.encode()}
    for name in ('diferencas_v2.py','publicar_v2.py'):compile(files[name],name,'exec')
    import json
    manifest=json.loads((HERE/'site-v2/manifesto.json').read_bytes())
    for name,digest in manifest['new'].items():
        data=(HERE/'site-v2'/name).read_bytes()
        if hashlib.sha256(data).hexdigest()!=digest:raise RuntimeError('Pacote de paginas alterado.')
        files['site-v2/'+name]=data
    files['site-v2/manifesto.json']=(HERE/'site-v2/manifesto.json').read_bytes()
    # Enable only after all code and clients are written. Restore on any error.
    files['ativar-v2.json']=b'{"schema":2,"github_only":true}\n'
    with extraction.output_lock(target/'publicacao/processo'):
        backup=target/'backups-v2'/dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f');backup.mkdir(parents=True)
        existed=set()
        for name in files:
            path=target/name
            if path.exists():
                existed.add(name);copy=backup/name;copy.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,copy)
        try:
            for name,data in files.items():
                path=target/name;path.parent.mkdir(parents=True,exist_ok=True)
                temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp');temp.write_bytes(data);os.replace(temp,path)
        except Exception:
            for name in files:
                if name in existed:shutil.copy2(backup/name,target/name)
                else:(target/name).unlink(missing_ok=True)
            raise
    print('V2 instalada. Backup:',backup)
    print('Executar rotina_integrada.py all --scheduled e conferir publicacao. Nenhum agendamento alterado.')

if __name__=='__main__':main()
