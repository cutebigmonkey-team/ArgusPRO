import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const html = readFileSync(new URL('./workspace.html', import.meta.url), 'utf8');
const css = readFileSync(new URL('./workspace.css', import.meta.url), 'utf8');
const ai = readFileSync(new URL('./argus-ai.mjs', import.meta.url), 'utf8');
const workspace = readFileSync(new URL('./workspace.mjs', import.meta.url), 'utf8');

test('legacy toolbar hooks are hidden and mobile navigation stays available', () => {
  assert.match(html, /<header id="cloud-toolbar"/);
  assert.match(html, /id="cloud-menu"[^>]*>☰<\/button>/);
  assert.match(html, /<a href="\.\/#\/">ARGUS<\/a>/);
  assert.match(html, /id="cloud-status" role="status"/);
  assert.match(html, /id="cloud-refresh">Оновити<\/button>/);
  assert.match(html, /id="cloud-logout">Вийти<\/button>/);
  assert.match(css, /#cloud-toolbar\{display:none!important/);
  assert.match(css, /#app-root>\.argus-menu-btn\{display:grid/);
  assert.doesNotMatch(workspace, /toolbar\.hidden\s*=\s*false/);
  assert.doesNotMatch(workspace, /readArchiveCache/);
});

test('ARGUS AI paints before the Drive archive resolves', () => {
  const mount = ai.slice(ai.indexOf('window.ArgusCloud.mountAi'));
  const mountCall = mount.indexOf('chat.mount(main)');
  const archiveCall = mount.indexOf('drive.readArchive');
  assert.ok(mountCall > 0);
  assert.equal(archiveCall, -1);
  assert.match(ai, /dataset\.state='loading'/);
  assert.match(ai, /dataset\.state='empty'/);
  assert.match(ai, /dataset\.state='error'/);
  assert.match(ai, /dataset\.state='ready'/);
  assert.match(workspace, /archivePhase=pendingArchive\?'loading':'ready'/);
  assert.match(workspace, /syncAiArchive\?\.\(snapshot\)/);
  assert.doesNotMatch(workspace, /analysisWarning=pendingArchive/);
});

test('login does not download maps, television, AI styles, or the WASM shell', () => {
  assert.match(html, /viewport-fit=cover/);
  assert.match(html, /manifest\.webmanifest/);
  assert.match(html, /manifest-src 'self'/);
  assert.match(html, /href="\.\/mobile\.css"/);
  assert.doesNotMatch(html, /href="\.\/maps\.css"/);
  assert.doesNotMatch(html, /href="\.\/television\.css"/);
  assert.doesNotMatch(html, /href="\.\/rag-chat\.css"/);
  assert.doesNotMatch(html, /href="\.\/control-center\.css"/);
  assert.doesNotMatch(html, /src="\.\/app\.js"/);
  assert.match(workspace, /ensureApp\(/);
  assert.match(workspace, /ensureStyles\('\.\/maps\.css'\)/);
  assert.match(workspace, /retainArchive:true/);
});

test('the assistant cannot collapse to an empty box', () => {
  assert.match(css, /#app-root \.rag-chat\{[^}]*min-height:min\(640px,calc\(100dvh - 120px\)\)/);
  assert.match(ai, /min-height:min\(640px,calc\(100dvh - 120px\)\)/);
});
