export const FORMAT = 'argus-drive-catalog-v1';
export const fileId = value => typeof value === 'string' && /^[A-Za-z0-9_-]{10,200}$/.test(value);
export function captureLabel(item) {
  if (item.capture_mode === 'search_preview') return 'Лише пошукове прев’ю. Повний текст не отримано.';
  return '';
}
export function validateCatalog(value) {
  if (!value || value.format !== FORMAT || !fileId(value.snapshot_id) ||
      !/^[a-f0-9]{64}$/.test(value.snapshot_sha256) ||
      ('snapshot_manifest_sha256' in value && !/^[a-f0-9]{64}$/.test(value.snapshot_manifest_sha256))) throw new Error('Невірний формат каталогу.');
  return value;
}
export async function readSnapshotDocument(catalog, fetchFile, checksum) {
  const decoder=new TextDecoder('utf-8',{fatal:true}), maxPart=8*1024*1024;
  const damaged=()=>new Error('Не збігається контрольна сума або розмір індексу.');
  let bytes=await fetchFile(catalog.snapshot_id,20*1024*1024);
  if (await checksum(bytes)!==(catalog.snapshot_manifest_sha256 || catalog.snapshot_sha256)) throw damaged();
  if (catalog.snapshot_manifest_sha256) {
    const m=JSON.parse(decoder.decode(bytes));
    if (m?.format!=='argus-json-parts-v1' || m.sha256!==catalog.snapshot_sha256 ||
        !Number.isSafeInteger(m.size) || m.size<=0 || m.size>16*maxPart ||
        !Array.isArray(m.parts) || !m.parts.length || m.parts.length>16) throw damaged();
    let total=0;
    for (const part of m.parts) {
      if (!fileId(part?.id) || !/^[a-f0-9]{64}$/.test(part.sha256) ||
          !Number.isSafeInteger(part.size) || part.size<=0 || part.size>maxPart) throw damaged();
      total+=part.size;
    }
    if (total!==m.size) throw damaged();
    bytes=new Uint8Array(total);
    let offset=0;
    for (const part of m.parts) {
      const data=await fetchFile(part.id,part.size);
      if (data.length!==part.size || await checksum(data)!==part.sha256) throw damaged();
      bytes.set(data,offset);
      offset+=data.length;
    }
    if (await checksum(bytes)!==catalog.snapshot_sha256) throw damaged();
  }
  return validateSnapshot(JSON.parse(decoder.decode(bytes)));
}
export function validateSnapshot(value) {
  if (!value || !Array.isArray(value.items) || value.items.length > 50000 || !Array.isArray(value.packages)) throw new Error('Невірний індекс архіву.');
  const ids = new Set();
  for (const item of value.items) {
    if (!item || typeof item.id !== 'string' || ids.has(item.id) || typeof item.text !== 'string' ||
        typeof item.platform !== 'string' || !Array.isArray(item.files)) throw new Error('Пошкоджений запис архіву.');
    ids.add(item.id);
    for (const f of item.files) if (!fileId(f.drive_id) || !/^[a-f0-9]{64}$/.test(f.sha256) ||
        !Number.isSafeInteger(f.size) || f.size < 0 || typeof f.name !== 'string') throw new Error('Пошкоджений опис вкладення.');
  }
  return value;
}
export function filterItems(items, query = '', platform = '', sample = 'all') {
  const search = query.trim().toLocaleLowerCase('uk-UA').slice(0,200);
  return items.filter(p => (!platform || p.platform === platform) &&
    (sample === 'all' || Boolean(p.sample) === (sample === 'demo')) &&
    (!search || [p.text,p.platform,p.id].join(' ').toLocaleLowerCase('uk-UA').includes(search)));
}
export function summarize(items) {
  const platforms = {}, days = {};
  const files = new Map();
  for (const item of items) {
    platforms[item.platform] = (platforms[item.platform] || 0) + 1;
    const date = String(item.published_at || item.observed_at || '').slice(0,10);
    if (/^\d{4}-\d{2}-\d{2}$/.test(date)) days[date] = (days[date] || 0) + 1;
    for (const f of item.files) files.set(f.sha256,f.size);
  }
  return {posts:items.length,sources:Object.keys(platforms).length,media:files.size,
    bytes:[...files.values()].reduce((a,b)=>a+b,0),platforms,days};
}
