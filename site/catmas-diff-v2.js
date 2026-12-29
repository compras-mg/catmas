/* Shared by the History page and the Tracker worker. No dependency on old DBs. */
(() => {
  const hash = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
  const root = () => new URL(typeof document==='undefined'?'../':'./',self.location.href).href;
  const url = path => new URL(path,root().replace(/\/?$/,'/')).href;
  async function object(ref) {
    if (!ref || !/^objects\/[a-f0-9]{64}\.json\.gz$/.test(ref.path) || !/^[a-f0-9]{64}$/.test(ref.sha256)) throw Error('Referencia de historico invalida.');
    const response=await fetch(url(ref.path),{cache:'force-cache'});
    if(!response.ok)throw Error('Bloco de historico indisponivel.');
    const bytes=await response.arrayBuffer();
    if(bytes.byteLength!==ref.bytes || await hash(bytes)!==ref.sha256)throw Error('Historico de outra versao. Recarregue.');
    let raw;
    if('DecompressionStream' in self)raw=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer();
    else if(self.pako)raw=self.pako.ungzip(new Uint8Array(bytes));
    else throw Error('Atualize o navegador para ler o historico.');
    return JSON.parse(new TextDecoder().decode(raw));
  }
  const date = value => {const p=Object.fromEntries(new Intl.DateTimeFormat('en-CA',{timeZone:'America/Sao_Paulo',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date(value)).map(x=>[x.type,x.value]));return `${p.year}-${p.month}-${p.day}`;};
  async function bucket(publication, bucket8, options={}) {
    if(publication.content_differences?.schema!==2)throw Error('Manifesto v2 ausente.');
    const manifest=await object(publication.content_differences.manifest);
    if(manifest.schema!==2 || manifest.buckets!==8)throw Error('Formato de historico desconhecido.');
    const sources=[],items={};
    for(const year of Object.keys(manifest.years).sort()) {
      if(options.from && year<options.from.slice(0,4) || options.to && year>options.to.slice(0,4))continue;
      for(const pageRef of manifest.years[year]) {
        const page=await object(pageRef);
        for(const interval of page.intervals) {
          const day=date(interval.source.published_after);
          if(options.from && day<options.from || options.to && day>options.to)continue;
          const sourceIndex=sources.length;sources.push(interval.source);
          for(const ref of interval.blocks) {
            if(ref.bucket%8!==bucket8 || options.item!==undefined && Number(options.item)%manifest.buckets!==ref.bucket)continue;
            const block=await object(ref);
            for(const row of block.rows) {
              const [id,code,field,oldValue,newValue,kind,legacyId]=row;
              if(options.item!==undefined && Number(options.item)!==id)continue;
              if(id%manifest.buckets!==ref.bucket)throw Error('Particao de historico divergente.');
              const recordId=legacyId || `${interval.key}:${id}:${field}`;
              (items[id] ||= []).push([recordId,code,field,oldValue,newValue,kind,sourceIndex]);
            }
          }
        }
      }
    }
    return {schema:1,sources,items};
  }
  function dataURL(path, publication) {
    const name=path.split('?')[0];
    return url(path);
  }
  async function baseBytes(publication, kind) {
    const parts=publication[kind+'_parts'];
    if(!Array.isArray(parts) || !parts.length)throw Error('Partes da base ausentes.');
    const chunks=[];let size=0;
    for(const part of parts) {
      if(!/^current\/[a-f0-9]{64}\.part$/.test(part.path))throw Error('Parte invalida.');
      const response=await fetch(url(part.path));if(!response.ok)throw Error('Base indisponivel.');
      const bytes=new Uint8Array(await response.arrayBuffer());
      if(bytes.length!==part.bytes || await hash(bytes)!==part.sha256)throw Error('Parte da base divergente.');
      chunks.push(bytes);size+=bytes.length;
    }
    const bytes=new Uint8Array(size);let offset=0;
    for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.length;}
    if(await hash(bytes)!==publication[kind+'_sha256'])throw Error('Base de outra carga.');
    return bytes;
  }
  self.CatmasDiffV2={bucket,object,url,dataURL,baseBytes};
})();
