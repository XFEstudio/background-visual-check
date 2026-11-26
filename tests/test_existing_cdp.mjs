// Only creates and closes its own headless fixture; never attaches a user browser.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const script = path.join(root, 'background-visual-check/scripts/browser_capture.mjs');
const profile = await mkdtemp(path.join(os.tmpdir(), 'background-visual-test-'));
const browserCandidates = process.env.BVC_TEST_BROWSER ? [process.env.BVC_TEST_BROWSER] : [
  path.join(process.env['PROGRAMFILES(X86)'] || 'C:/Program Files (x86)', 'Microsoft/Edge/Application/msedge.exe'),
  path.join(process.env.PROGRAMFILES || 'C:/Program Files', 'Microsoft/Edge/Application/msedge.exe'),
  path.join(process.env.PROGRAMFILES || 'C:/Program Files', 'Google/Chrome/Application/chrome.exe'),
  '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
];
const browser = browserCandidates.find(existsSync);
assert.ok(browser, 'Install Edge/Chrome or set BVC_TEST_BROWSER');
const child = spawn(browser, [
  '--headless=new', '--edge-skip-compat-layer-relaunch', '--remote-debugging-port=0',
  `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check', 'about:blank',
], { windowsHide: true, stdio: 'ignore' });
let ws;
const pending = new Map();
let next = 0;
const pause = ms => new Promise(r => setTimeout(r, ms));
async function call(method, params = {}, sessionId) {
  const id = ++next;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pending.delete(id); reject(new Error(`${method} timeout`)); }, 5000);
    pending.set(id, { resolve, reject, timer });
    ws.send(JSON.stringify({ id, method, params, sessionId }));
  });
}
function run(args, expected) {
  const result = spawnSync(process.execPath, [script, ...args], { cwd: root, windowsHide: true, encoding: 'utf8', timeout: 30000 });
  assert.equal(result.status, expected, result.stdout + result.stderr);
  return JSON.parse(expected === 1 ? result.stderr : result.stdout);
}
try {
  let port, rootSocket;
  for (let i = 0; i < 150; i++) {
    try { [port, rootSocket] = (await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')).trim().split(/\r?\n/); break; } catch {}
    await pause(100);
  }
  assert.ok(port, 'Own headless fixture must expose its debug port');
  ws = new WebSocket(`ws://127.0.0.1:${port}${rootSocket}`);
  await new Promise((resolve, reject) => { ws.addEventListener('open', resolve, { once: true }); ws.addEventListener('error', reject, { once: true }); });
  ws.addEventListener('message', event => {
    const message = JSON.parse(String(event.data)), item = pending.get(message.id);
    if (!item) return;
    clearTimeout(item.timer); pending.delete(message.id);
    if (message.error) item.reject(new Error(message.error.message)); else item.resolve(message.result);
  });
  const initial = (await call('Target.getTargets')).targetInfos.find(t => t.type === 'page');
  const session = (await call('Target.attachToTarget', { targetId: initial.targetId, flatten: true })).sessionId;
  const before = await call('Runtime.evaluate', { expression: 'document.visibilityState', returnByValue: true }, session);
  const url = pathToFileURL(path.join(root, 'tests/preview.html')).href;
  const target = (await call('Target.createTarget', { url, background: true })).targetId;
  const endpoint = `http://127.0.0.1:${port}`;
  const listing = run(['targets', '--endpoint', endpoint], 0);
  assert.equal(listing.targets.length, 2);
  const result = run(['capture', '--endpoint', endpoint, '--target', target, '--out', 'work/test/existing', '--wait-text', 'TEST-2026'], 0);
  assert.equal(result.source.isolated_headless, false);
  assert.equal(result.source.target.id, target);
  assert.equal(result.source.target.url, url);
  run(['capture', '--endpoint', endpoint, '--target', target, '--out', 'work/test/stale-regression'], 0);
  run(['capture', '--endpoint', endpoint, '--target', 'missing-target-92ab', '--out', 'work/test/stale-regression'], 1);
  const invalidated = JSON.parse(await readFile(path.join(root, 'work/test/stale-regression/capture.json'), 'utf8'));
  assert.equal(invalidated.status, 'uncertain');
  assert.equal(invalidated.image, undefined);
  const after = await call('Runtime.evaluate', { expression: 'document.visibilityState', returnByValue: true }, session);
  assert.equal(after.result.value, before.result.value, 'Capturing another page must not change the original page visibility');
  await call('Target.createTarget', { url, background: true });
  run(['capture', '--endpoint', endpoint, '--url-match', 'preview.html', '--out', 'work/test/ambiguous'], 1);
  run(['capture', '--endpoint', endpoint, '--target', target, '--out', 'work/test/forbidden-resize', '--width', '500'], 1);
  run(['targets', '--endpoint', 'http://example.com:9222'], 1);
  const ready = run(['url', '--url', url, '--out', 'work/test/readiness-regression', '--wait-text', 'nonexistent-marker-83ad', '--timeout', '0.5'], 3);
  assert.equal(ready.status, 'uncertain');
  console.log(JSON.stringify({ status: 'passed', checks: ['existing target screenshot', 'target identity', 'original page visibility unchanged',
    'ambiguous target refused', 'existing page resize refused', 'remote endpoint refused', 'readiness timeout stays uncertain',
    'failed recapture invalidates old metadata'] }, null, 2));
} finally {
  if (ws?.readyState === WebSocket.OPEN) { try { await call('Browser.close'); } catch {} ws.close(); }
  await pause(600);
  if (child.exitCode === null) child.kill();
  if (path.dirname(path.resolve(profile)) !== path.resolve(os.tmpdir()) || !path.basename(profile).startsWith('background-visual-test-')) throw new Error('Unsafe fixture cleanup target');
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
