import fs from 'node:fs';
import crypto from 'node:crypto';
import assert from 'node:assert/strict';
const manifest=JSON.parse(fs.readFileSync('manifest.json','utf8'));
assert.match(manifest.source_commit,/^[a-f0-9]{40}$/);
for(const [path,sha] of Object.entries(manifest.files)) {
  assert.match(path,/^frontend\/cloud\/[\w.-]+$/);
  assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path)).digest('hex'),sha,path);
}
assert.ok(manifest.files['frontend/cloud/comments.test.mjs']);
assert.ok(manifest.files['frontend/cloud/workspace.mjs']);
console.log('Verified frontend snapshot '+manifest.source_commit);
