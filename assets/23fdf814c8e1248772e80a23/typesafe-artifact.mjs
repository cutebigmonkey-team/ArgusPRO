import {validateAnalysis} from './analysis.mjs';
import {fileId} from './catalog.mjs';
import {parseJson} from './json-parse.mjs';

export const TYPESAFE_LEGACY_MAX = 20 * 1024**2;
export const TYPESAFE_PART_MAX = 8 * 1024**2;
export const TYPESAFE_MAX_PARTS = 16;
const digest = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);

export function validateAnalysisPointer(pointer) {
  const valid = pointer && digest(pointer.sha256) && digest(pointer.snapshot_sha256);
  if (valid && pointer.format === 'argus-typesafe-catalog-v1' && fileId(pointer.id)) return pointer;
  if (valid && pointer.format === 'argus-typesafe-catalog-v2' && Array.isArray(pointer.parts) &&
      pointer.parts.length > 0 && pointer.parts.length <= TYPESAFE_MAX_PARTS &&
      Number.isSafeInteger(pointer.size) &&
      pointer.size > TYPESAFE_LEGACY_MAX && pointer.size <= TYPESAFE_PART_MAX*TYPESAFE_MAX_PARTS &&
      pointer.parts.every(part=>part && fileId(part.id) && digest(part.sha256) &&
        Number.isSafeInteger(part.size) && part.size > 0 && part.size <= TYPESAFE_PART_MAX) &&
      pointer.parts.reduce((n,part)=>n+part.size,0)===pointer.size) return pointer;
  throw new Error('Пошкоджений індекс аналітики.');
}

/** Only analysis transport, never part of archive/workspace startup hydration. */
export async function readAnalysisArtifact(pointer, read, checksum) {
  validateAnalysisPointer(pointer);
  let bytes;
  if (pointer.format==='argus-typesafe-catalog-v1') {
    bytes=await read(pointer.id,TYPESAFE_LEGACY_MAX);
    if (!(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength>TYPESAFE_LEGACY_MAX)
      throw new Error('Некоректний розмір оцінок TypeSafe.');
  } else {
    bytes=new Uint8Array(pointer.size);
    let offset=0;
    for (const part of pointer.parts) {
      const chunk=await read(part.id,part.size);
      if (!(chunk instanceof Uint8Array) || chunk.byteLength!==part.size || await checksum(chunk)!==part.sha256)
        throw new Error('Не збігається контрольна сума частини аналітики.');
      bytes.set(chunk,offset);
      offset+=part.size;
    }
  }
  if (await checksum(bytes)!==pointer.sha256)
    throw new Error('Не збігається контрольна сума аналітики.');
  const result=validateAnalysis(await parseJson(new TextDecoder('utf-8',{fatal:true}).decode(bytes)));
  if (result.snapshot_sha256!==pointer.snapshot_sha256)
    throw new Error('Індекс аналітики посилається на іншу версію архіву.');
  return result;
}
