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

test('the Graphite login shows password fields before Google regardless of service availability', () => {
  const password = html.indexOf('id="login-password"');
  const google = html.indexOf('id="login-google"');
  assert.ok(password > 0 && google > password);
  assert.match(html, /<form id="login-password" method="post">/);
  assert.match(html, /<fieldset id="password-fields" disabled/);
  assert.doesNotMatch(workspace, /passwordPanel\.hidden\s*=/);
  assert.match(workspace, /passwordFields\.disabled = !enabled/);
  assert.match(workspace, /if\(!passwordProbeDone \|\| !canUsePassword\(\)/);
  assert.match(html, /href="\.\/product-skin\.css"/);
  assert.match(html, /class="login-skin__globe" src="\.\/login-globe\.svg"/);
  const graphite = readFileSync(new URL('./product-skin.css', import.meta.url), 'utf8');
  assert.match(graphite, /html\.dark \.login-screen\.login-skin/);
  assert.match(graphite, /\.login-skin__brand\{color:var\(--login-text\)\}/);
  const globe = readFileSync(new URL('./login-globe.svg', import.meta.url), 'utf8');
  assert.match(globe, /including Crimea/);
  assert.match(globe, /id="ukraine-including-crimea"/);
});

test('workspace polish is scoped to existing controls and keeps motion and touch alternatives', () => {
  const graphite = readFileSync(new URL('./product-skin.css', import.meta.url), 'utf8');
  assert.match(graphite, /body\.cloud-authenticated #app-root\s*\{/);
  assert.match(graphite, /#app-root \.source-tabs__pill\{min-height:44px/);
  assert.match(graphite, /@media\(prefers-reduced-motion:reduce\)[\s\S]*post-skeleton__line/);
  assert.match(graphite, /@media\(forced-colors:active\)[\s\S]*solid Highlight/);
  assert.doesNotMatch(graphite, /\.source-tabs[^{}]*\{[^{}]*display\s*:\s*none/);
});


test('login discloses actual state of recovery and DSNS signup without an outbound form',()=>{
  const help=html.slice(html.indexOf('class="login-skin__account-help"'),html.indexOf('id="login-google"'));
  assert.match(help,/<summary>Забули пароль\?<\/summary>/);
  assert.match(help,/<summary>Зареєструватися<\/summary>/);
  assert.match(help,/@dsns\.gov\.ua/);
  assert.match(help,/Лист не надсилатиметься/);
  assert.doesNotMatch(help,/<form|<input|type="submit"/);
});
test('periodic comments refresh is not gated by post archive hydration',()=>{
  const refresh=workspace.slice(workspace.indexOf('async function refresh()'),workspace.indexOf('async function openAuthenticatedSession'));
  assert(refresh.indexOf('comments.refresh()')>0);
  assert(refresh.indexOf('comments.refresh()')<refresh.indexOf('if(busy || hydrating) return;'));
});
