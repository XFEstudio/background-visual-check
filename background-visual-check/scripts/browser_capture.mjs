// Background browser capture, with Node's built-in WebSocket and no npm dependencies.
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { validateRequirements, evaluateRequirements } from './web_assertions.mjs';

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const hash = data => createHash('sha256').update(data).digest('hex');
const timestamp = () => new Date().toISOString();
const jsonFile = async (name, value) => writeFile(name, JSON.stringify(value, null, 2), 'utf8');
const allowed = new Set(['endpoint', 'target', 'url-match', 'url', 'out', 'width', 'height', 'timeout', 'wait-selector', 'wait-text', 'browser', 'full-page', 'checks']);
function parse(argv) {
  const [command, ...rest] = argv;
  const options = {};
  for (let i = 0; i < rest.length; i++) {
    if (!rest[i].startsWith('--') || !allowed.has(rest[i].slice(2))) throw new Error(`Unknown option ${rest[i]}`);
    const key = rest[i].slice(2);
    if (key === 'full-page') options[key] = true;
    else {
      if (rest[i + 1] === undefined || rest[i + 1].startsWith('--')) throw new Error(`Missing value for --${key}`);
      options[key] = rest[++i];
    }
  }
  return { command, options };
}
function localUrl(value, protocols = ['http:', 'ws:']) {
  const url = new URL(value);
  if (!protocols.includes(url.protocol) || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) || url.username || url.password) {
    throw new Error('CDP endpoint must be a loopback URL without credentials');
  }
  return url;
}
async function targets(endpoint) {
  const url = localUrl(endpoint, ['http:']);
  url.pathname = '/json/list';
  const response = await fetch(url, { signal: AbortSignal.timeout(5000), redirect: 'error' });
  if (!response.ok) throw new Error(`CDP target listing returned ${response.status}`);
  const list = await response.json();
  return list.filter(target => target.type === 'page' && target.webSocketDebuggerUrl);
}

class CDP {
  constructor(socket) {
    this.socket = socket;
    this.sequence = 0;
    this.pending = new Map();
    socket.addEventListener('message', event => {
      let message;
      try { message = JSON.parse(String(event.data)); } catch { return; }
      const pending = this.pending.get(message.id);
      if (!pending) return;
      this.pending.delete(message.id);
      clearTimeout(pending.timer);
      if (message.error) pending.reject(new Error(message.error.message));
      else pending.resolve(message.result);
    });
    socket.addEventListener('close', () => {
      for (const item of this.pending.values()) { clearTimeout(item.timer); item.reject(new Error('CDP connection closed')); }
      this.pending.clear();
    });
  }
  static async open(url) {
    localUrl(url);
    const socket = new WebSocket(url);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => { socket.close(); reject(new Error('CDP connection timeout')); }, 5000);
      socket.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
      socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('CDP WebSocket failed')); }, { once: true });
    });
    return new CDP(socket);
  }
  call(method, params = {}, timeout = 15000) {
    const id = ++this.sequence;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error(`${method} timeout`)); }, timeout);
      this.pending.set(id, { resolve, reject, timer });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression) {
    const result = await this.call('Runtime.evaluate', { expression, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text || 'Page evaluation failed');
    return result.result?.value;
  }
  close() { this.socket.close(); }
}

const domExpression = `(() => {
  const viewport = { width: innerWidth, height: innerHeight, dpr: devicePixelRatio, scrollX, scrollY };
  const nodes = [...document.querySelectorAll('h1,h2,h3,button,input,a,img,table,main,nav,[role]')];
  return { url: location.href, title: document.title, readyState: document.readyState, viewport,
    documentSize: {width:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight},
    text: (document.body?.innerText || '').slice(0, 60000),
    elements: nodes.slice(0, 800).map(e => {
      const r = e.getBoundingClientRect(), s = getComputedStyle(e);
      return {tag:e.tagName,id:e.id,role:e.getAttribute('role'),text:(e.innerText||e.getAttribute('alt')||'').slice(0,500),
        rect:{x:r.x,y:r.y,width:r.width,height:r.height},display:s.display,visibility:s.visibility,opacity:s.opacity,
        withinViewport:r.right>0&&r.bottom>0&&r.left<innerWidth&&r.top<innerHeight};
    }), elementsTruncated:nodes.length>800,
    notice:'DOM presence/bounds are corroborating data; they do not prove pixels are unobstructed.' };
})()`;

async function capture(target, options, owned) {
  if (!options.out) throw new Error('--out is required');
  const out = path.resolve(options.out);
  let checksBytes, checksConfig;
  if (options.checks) {
    checksBytes = await readFile(path.resolve(options.checks));
    checksConfig = JSON.parse(checksBytes.toString('utf8').replace(/^\uFEFF/, ''));
    validateRequirements(checksConfig);
    if (owned && checksConfig.viewport && (checksConfig.viewport.width !== options.width || checksConfig.viewport.height !== options.height)) {
      throw new Error('Requested viewport differs from --checks requirements');
    }
  }
  await mkdir(out, { recursive: true });
  const client = await CDP.open(target.webSocketDebuggerUrl);
  const warnings = [];
  try {
    if (owned) {
      await client.call('Page.enable');
      await client.call('Emulation.setDeviceMetricsOverride', {
        width: options.width, height: options.height, deviceScaleFactor: 1, mobile: false,
      });
      const navigation = await client.call('Page.navigate', { url: options.url });
      if (navigation.errorText) warnings.push(`Navigation failed: ${navigation.errorText}`);
    }
    const deadline = Date.now() + Number(options.timeout || 15) * 1000;
    let ready = false;
    while (Date.now() < deadline) {
      ready = await client.evaluate(`(() => {
        const selector = ${JSON.stringify(options['wait-selector'] || null)};
        const text = ${JSON.stringify(options['wait-text'] || null)};
        const e = selector ? document.querySelector(selector) : document.documentElement;
        const r = e?.getBoundingClientRect();
        return document.readyState === 'complete' && (!document.fonts || document.fonts.status === 'loaded') &&
          !!e && r.width > 0 && r.height > 0 && getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden' &&
          (!text || (document.body?.innerText || '').includes(text));
      })()`);
      if (ready) break;
      await sleep(200);
    }
    if (!ready) warnings.push('Requested readiness condition timed out; resulting screenshot is unconfirmed.');
    const domBefore = await client.evaluate(domExpression);
    const params = { format: 'png', fromSurface: true, captureBeyondViewport: false };
    if (options['full-page']) {
      if (!owned) throw new Error('--full-page is only supported for an isolated headless page');
      const layout = await client.call('Page.getLayoutMetrics');
      const size = layout.cssContentSize;
      if (size.width * size.height > 40_000_000) throw new Error('Full-page capture exceeds 40 million pixels; use bounded page regions.');
      params.captureBeyondViewport = true;
      params.clip = { x: 0, y: 0, width: Math.ceil(Math.max(size.width, domBefore.viewport.width)),
        height: Math.ceil(Math.max(size.height, domBefore.viewport.height)), scale: 1 };
    }
    const screenshot = await client.call('Page.captureScreenshot', params);
    const bytes = Buffer.from(screenshot.data, 'base64');
    if (bytes.length < 24 || bytes.toString('hex', 0, 8) !== '89504e470d0a1a0a') throw new Error('Capture is not a valid PNG');
    const dom = await client.evaluate(domExpression);
    let assertions;
    if (checksConfig) {
      const report = await client.evaluate(`(${evaluateRequirements.toString()})(${JSON.stringify(checksConfig)})`);
      if (checksConfig.viewport && (report.viewport.width !== checksConfig.viewport.width || report.viewport.height !== checksConfig.viewport.height)) {
        warnings.push('Actual viewport differs from assertion requirements.');
      }
      if (report.url !== dom.url || JSON.stringify(report.viewport) !== JSON.stringify(dom.viewport)) warnings.push('Assertion context changed after screenshot.');
      const bound = { ...report, created_at: timestamp(), image: { path: path.join(out, 'capture.png'), sha256: hash(bytes) },
        requirements: { path: path.resolve(options.checks), sha256: hash(checksBytes) } };
      await jsonFile(path.join(out, 'web-assertions.json'), bound);
      assertions = { path: path.join(out, 'web-assertions.json'), sha256: hash(await readFile(path.join(out, 'web-assertions.json'))),
        summary: { pass: report.results.filter(r => r.status === 'pass').length, fail: report.results.filter(r => r.status === 'fail').length,
          uncertain: report.results.filter(r => r.status === 'uncertain').length } };
    }
    if (dom.url !== domBefore.url || JSON.stringify(dom.viewport) !== JSON.stringify(domBefore.viewport) || dom.text !== domBefore.text) {
      warnings.push('Page URL, text, scroll position or viewport changed during capture; recheck state.');
    }
    await writeFile(path.join(out, 'capture.png'), bytes);
    await jsonFile(path.join(out, 'dom.json'), dom);
    const domBytes = await readFile(path.join(out, 'dom.json'));
    const record = {
      schema_version: 1, kind: 'capture', status: warnings.length ? 'uncertain' : 'captured', captured_at: timestamp(),
      source: { backend: 'CDP.Page.captureScreenshot', target: { id: target.id, url: dom.url, title: dom.title }, isolated_headless: owned },
      image: { path: path.join(out, 'capture.png'), sha256: hash(bytes), width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) },
      dom: { path: path.join(out, 'dom.json'), sha256: hash(domBytes) }, viewport: dom.viewport, warnings,
      ...(assertions ? { web_assertions: assertions } : {}),
      no_activation_commands_used: true,
      notice: 'A capture is not a visual pass. Inspect the PNG and verify the target, final build and required state.',
    };
    await jsonFile(path.join(out, 'capture.json'), record);
    return record;
  } finally { client.close(); }
}

function browserExecutable(explicit) {
  const candidates = explicit ? [explicit] : [
    path.join(process.env['PROGRAMFILES(X86)'] || 'C:/Program Files (x86)', 'Microsoft/Edge/Application/msedge.exe'),
    path.join(process.env.PROGRAMFILES || 'C:/Program Files', 'Microsoft/Edge/Application/msedge.exe'),
    path.join(process.env.PROGRAMFILES || 'C:/Program Files', 'Google/Chrome/Application/chrome.exe'),
    path.join(process.env.LOCALAPPDATA || '', 'Google/Chrome/Application/chrome.exe'),
    '/usr/bin/chromium', '/usr/bin/chromium-browser', '/usr/bin/google-chrome',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ];
  const found = candidates.find(existsSync);
  if (!found) throw new Error('No installed Edge/Chrome found; supply --browser with the executable path.');
  return found;
}

async function headless(options, workflow = null) {
  options.width = Number(options.width || 1440);
  options.height = Number(options.height || 1000);
  if (![options.width, options.height].every(n => Number.isInteger(n) && n >= 240 && n <= 7680)) throw new Error('Width/height must be integers in 240..7680');
  const url = new URL(options.url);
  if (!['http:', 'https:', 'file:'].includes(url.protocol)) throw new Error('Preview URL must use http, https or file');
  const profile = await mkdtemp(path.join(os.tmpdir(), 'background-visual-'));
  let child, rootUrl, exitPromise;
  try {
    child = spawn(browserExecutable(options.browser), [
      '--headless=new', '--edge-skip-compat-layer-relaunch', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0',
      `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check',
      `--window-size=${options.width},${options.height}`, '--force-device-scale-factor=1', 'about:blank',
    ], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'] });
    let launchError, log = '';
    child.on('error', error => { launchError = error; });
    exitPromise = new Promise(resolve => child.once('exit', resolve));
    child.stderr.on('data', data => { log = (log + String(data)).slice(-4000); });
    const deadline = Date.now() + 15000;
    let port;
    while (Date.now() < deadline) {
      if (launchError) throw launchError;
      try {
        const [number, root] = (await readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')).trim().split(/\r?\n/);
        if (/^\d+$/.test(number) && root?.startsWith('/devtools/browser/')) {
          port = Number(number); rootUrl = `ws://127.0.0.1:${port}${root}`; break;
        }
      } catch {}
      // Some browser launchers hand off to a child. The dedicated profile/port
      // is the authority, so allow startup time even if the launcher exits.
      await sleep(100);
    }
    if (!port) throw new Error(`Headless browser startup timeout: ${log}`);
    const list = await targets(`http://127.0.0.1:${port}`);
    if (list.length !== 1) throw new Error(`Expected one isolated page, found ${list.length}`);
    const initialCapture = await capture(list[0], options, true);
    if (workflow) return await workflow({ endpoint: `http://127.0.0.1:${port}`, target: list[0], rootUrl, initialCapture });
    return initialCapture;
  } finally {
    if (rootUrl) {
      try {
        const root = await CDP.open(rootUrl);
        try { await root.call('Browser.close', {}, 2000); } catch {}
        root.close();
      } catch {}
    }
    if (child && child.exitCode === null) {
      await Promise.race([exitPromise, sleep(3000)]);
      if (child.exitCode === null) {
        if (process.platform === 'win32' && child.pid) {
          const killer = spawn('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
          await new Promise(resolve => { killer.once('exit', resolve); killer.once('error', resolve); });
        } else child.kill('SIGTERM');
      }
    }
    // Verify the resolved deletion target is the dedicated mkdtemp child.
    if (path.dirname(path.resolve(profile)) !== path.resolve(os.tmpdir()) || !path.basename(profile).startsWith('background-visual-')) {
      throw new Error('Refusing cleanup outside the dedicated temporary profile');
    }
    try { await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); }
    catch { console.error('Temporary headless profile could not be removed:', profile); }
  }
}

export { CDP, capture, headless, targets, localUrl, domExpression };

async function main() {
try {
  const { command, options } = parse(process.argv.slice(2));
  if (!['targets', 'capture', 'url'].includes(command)) throw new Error('Usage: browser_capture.mjs targets|capture|url --out DIR [options]');
  if (options.timeout && (!Number.isFinite(Number(options.timeout)) || Number(options.timeout) <= 0 || Number(options.timeout) > 60)) throw new Error('--timeout must be 0..60 seconds');
  if (command !== 'targets' && options.out) {
    // Invalidate old metadata before an attempt, including launch/connection failures.
    const out = path.resolve(options.out);
    await mkdir(out, { recursive: true });
    await jsonFile(path.join(out, 'capture.json'), { kind: 'capture', status: 'uncertain', captured_at: timestamp(),
      source: { backend: 'CDP.Page.captureScreenshot', target: options.url || options.target || options['url-match'] || null },
      warnings: ['This capture attempt has not completed. Do not reuse a previous screenshot as the new result.'] });
  }
  let result;
  if (command === 'url') {
    if (!options.url || !options.out) throw new Error('url requires --url and --out');
    result = await headless(options);
  } else {
    if (!options.endpoint) throw new Error('--endpoint is required; no port scanning is performed');
    if (options['full-page'] || options.width || options.height || options.url) throw new Error('Existing targets cannot be navigated, resized or captured full-page by this script');
    const list = await targets(options.endpoint);
    if (command === 'targets') result = { targets: list.map(({ id, title, url }) => ({ id, title, url })) };
    else {
      if (Boolean(options.target) === Boolean(options['url-match'])) throw new Error('Specify exactly one of --target or --url-match');
      const matches = list.filter(t => options.target ? t.id === options.target : t.url.includes(options['url-match']));
      if (matches.length !== 1) throw new Error(`Expected exactly one target, found ${matches.length}`);
      result = await capture(matches[0], options, false);
    }
  }
  console.log(JSON.stringify(result, null, 2));
  if (result.status === 'uncertain') process.exitCode = 3;
} catch (error) {
  console.error(JSON.stringify({ status: 'error', error: error.message }));
  process.exitCode = 1;
}
}
const isMain = process.argv[1] && path.resolve(process.argv[1]).toLowerCase() === fileURLToPath(import.meta.url).toLowerCase();
if (isMain) await main();
