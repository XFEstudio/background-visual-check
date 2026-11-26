// Background clicks and owned headless sessions. No OS cursor, focus or keyboard APIs.
import { randomUUID, createHash } from 'node:crypto';
import { open, mkdir, readFile, readdir, stat, writeFile, rename } from 'node:fs/promises';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { CDP, capture, headless, targets, domExpression } from './browser_capture.mjs';

const here = fileURLToPath(import.meta.url);
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const hash = data => createHash('sha256').update(data).digest('hex');
const now = () => new Date().toISOString();
const readJson = async name => JSON.parse((await readFile(name, 'utf8')).replace(/^\uFEFF/, ''));
const writeJson = async (name, value) => {
  const temporary=`${name}.${randomUUID()}.tmp`;
  await writeFile(temporary, JSON.stringify(value,null,2), {encoding:'utf8',flag:'wx'});
  // Windows readers and scanners can briefly hold the destination without
  // FILE_SHARE_DELETE. Keep the old JSON intact and retry the atomic replace.
  for (let attempt=0;;attempt++) {
    try { await rename(temporary,name); return; }
    catch (error) {
      if (process.platform!=='win32' || !['EPERM','EACCES','EBUSY'].includes(error.code) || attempt>=19) throw error;
      await sleep(Math.min(50+attempt*10,200));
    }
  }
};
class Blocked extends Error {}
const values = new Set(['url','session','width','height','browser','ttl','endpoint','target','url-match','capture','out','selector','text','x','y','target-text','expect-selector','expect-text','expect-url','timeout','max-age']);
function parse(argv) {
  const [command, ...rest] = argv; const options = {};
  for (let i = 0; i < rest.length; i++) {
    const name = rest[i].slice(2);
    if (!rest[i].startsWith('--') || !values.has(name) || rest[i + 1] === undefined || rest[i + 1].startsWith('--')) throw new Error(`Invalid option: ${rest[i]}`);
    if (Object.hasOwn(options, name)) throw new Error(`Duplicate option: --${name}`);
    options[name] = rest[++i];
  }
  return { command, options };
}
function numeric(value, fallback, minimum, maximum, name) {
  const number = value === undefined ? fallback : Number(value);
  if (!Number.isFinite(number) || number < minimum || number > maximum) throw new Error(`${name} must be ${minimum}..${maximum}`);
  return number;
}
async function sessionFile(options, running = true) {
  if (!options.session) throw new Error('--session is required');
  const dir = path.resolve(options.session), owner = await readJson(path.join(dir, 'owner.json'));
  const state = await readJson(path.join(dir, 'session.json'));
  if (owner.kind !== 'background-visual-owned-session' || owner.nonce !== state.nonce) throw new Error('Not an owned headless session');
  if (running && state.status !== 'running') throw new Error(`Session is ${state.status}`);
  return { dir, owner, state };
}
async function worker(options) {
  const dir = path.resolve(options.session), owner = await readJson(path.join(dir, 'owner.json'));
  const ttl = numeric(options.ttl, 900, 20, 1800, 'ttl');
  let state = { kind: 'background-visual-owned-session', nonce: owner.nonce, status: 'starting', worker_pid: process.pid };
  try {
    await headless({ ...options, out: path.join(dir, 'initial') }, async ({ endpoint, target, initialCapture }) => {
      if (initialCapture.status !== 'captured') throw new Error('Initial page capture did not become ready');
      // Device emulation belongs to its CDP connection. Keep that connection
      // alive so later CLI calls see the same viewport as the inspected image.
      const controller=await CDP.open(target.webSocketDebuggerUrl);
      try {
      await controller.call('Emulation.setDeviceMetricsOverride',{width:Number(options.width||1440),height:Number(options.height||1000),deviceScaleFactor:1,mobile:false});
      initialCapture=await capture(target,{out:path.join(dir,'initial')},false);
      if (initialCapture.status!=='captured') throw new Error('Stable session capture is unconfirmed');
      initialCapture.source.isolated_headless=true;await writeJson(path.join(dir,'initial','capture.json'),initialCapture);
      state = { ...state, status: 'running', created_at: now(), endpoint, target: target.id, url: initialCapture.source.target.url,
        initial_capture: path.join(dir, 'initial', 'capture.json'), idle_timeout_seconds: ttl, isolated_headless: true };
      await writeFile(path.join(dir, 'activity'), now()); await writeJson(path.join(dir, 'session.json'), state);
      while (true) {
        try { if ((await readJson(path.join(dir, 'stop.json'))).nonce === owner.nonce) break; } catch {}
        if (Date.now() - (await stat(path.join(dir, 'activity'))).mtimeMs > ttl * 1000) { state.stop_reason = 'idle_timeout'; break; }
        await sleep(200);
      }
      } finally { controller.close(); }
    });
    state.status = 'stopped'; state.stopped_at = now();
  } catch (error) { state.status = 'error'; state.error = error.message; }
  await writeJson(path.join(dir, 'session.json'), state);
  return state;
}
async function start(options) {
  if (!options.session || !options.url) throw new Error('start requires --session and --url');
  const dir = path.resolve(options.session); await mkdir(dir, { recursive: true });
  if ((await readdir(dir)).length) throw new Error('Use a new empty session directory');
  const owner = { kind: 'background-visual-owned-session', nonce: randomUUID(), created_at: now() };
  await writeFile(path.join(dir, 'owner.json'), JSON.stringify(owner, null, 2), { flag: 'wx' });
  const stdout = await open(path.join(dir, 'worker.stdout.log'), 'a'), stderr = await open(path.join(dir, 'worker.stderr.log'), 'a');
  const args = [here, '_worker', '--session', dir, '--url', options.url];
  for (const name of ['width','height','browser','ttl']) if (options[name]) args.push(`--${name}`, options[name]);
  const child = spawn(process.execPath, args, { detached: true, windowsHide: true, stdio: ['ignore', stdout.fd, stderr.fd] });
  let launchError; child.on('error', error => { launchError = error; }); child.unref(); await stdout.close(); await stderr.close();
  const deadline = Date.now() + 25000;
  while (Date.now() < deadline) {
    if (launchError) throw launchError;
    try {
      const state = await readJson(path.join(dir, 'session.json'));
      if (state.status === 'running') return state;
      if (state.status === 'error') throw new Error(state.error);
    } catch (error) { if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) throw error; }
    await sleep(100);
  }
  await writeJson(path.join(dir, 'stop.json'), { nonce: owner.nonce });
  throw new Error('Session startup timed out; stop requested. Inspect the session logs before retrying.');
}
async function stop(options) {
  const { dir, owner, state } = await sessionFile(options, false);
  if (state.status === 'stopped' || state.status === 'error') return state;
  await writeJson(path.join(dir, 'stop.json'), { nonce: owner.nonce });
  for (let i = 0; i < 100; i++) {
    const result = await readJson(path.join(dir, 'session.json'));
    if (result.status !== 'running') return result;
    await sleep(100);
  }
  return { ...state, status: 'uncertain', reason: 'Stop requested; worker has not yet confirmed browser cleanup.' };
}

function locate(spec) {
  const rect = r => ({ x:r.x,y:r.y,width:r.width,height:r.height });
  const labels = e => [e.innerText,e.getAttribute('aria-label'),e.matches('input[type=button],input[type=submit]')?e.value:null,e.getAttribute('alt')].filter(x=>typeof x==='string').map(x=>x.trim());
  let target, point;
  if (spec.selector) {
    const matches = [...document.querySelectorAll(spec.selector)].filter(e=>spec.targetText===undefined || labels(e).includes(spec.targetText));
    if (matches.length !== 1) return { blocked: `Selector must match one element, found ${matches.length}` };
    target = matches[0];
    const r = target.getBoundingClientRect();
    point = spec.point || { x:r.left+r.width/2,y:r.top+r.height/2 };
  } else {
    point = spec.point; target = document.elementFromPoint(point.x, point.y);
    if (!target) return { blocked: 'No element at the chosen coordinates' };
  }
  const r = target.getBoundingClientRect(), text = labels(target).find(x=>x) || '';
  for (let element = target; element; element = element.parentElement) {
    const style = getComputedStyle(element);
    if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) <= 0 || element.inert || element.getAttribute('aria-disabled') === 'true') return { blocked: 'Target or ancestor is hidden, inert or aria-disabled' };
  }
  if (target.matches(':disabled') || target.closest('[inert]')) return { blocked:'Target is disabled or inert' };
  if (!r.width || !r.height || point.x < 0 || point.y < 0 || point.x >= innerWidth || point.y >= innerHeight || point.x < r.left || point.x >= r.right || point.y < r.top || point.y >= r.bottom) return { blocked:'Chosen point is outside the visible target/viewport; no automatic scroll performed' };
  if (spec.targetText !== undefined && !labels(target).includes(spec.targetText)) return { blocked:'Target text differs from the expected label',actual_text:text };
  const hit = document.elementFromPoint(point.x, point.y);
  if (!hit || !(target === hit || target.contains(hit))) return { blocked:'Target is covered at the click point',top_element:hit ? {tag:hit.tagName,id:hit.id}:null };
  if (getComputedStyle(target).pointerEvents === 'none') return { blocked:'Target has pointer-events:none' };
  return { point,rect:rect(r),tag:target.tagName,id:target.id,text,href:target.closest('a')?.href || null,url:location.href,
    viewport:{width:innerWidth,height:innerHeight,dpr:devicePixelRatio,scrollX,scrollY} };
}
function condition(spec) {
  const result = { url:location.href, ready:document.readyState, matched:true };
  if (spec.url !== undefined) result.matched &&= location.href === spec.url;
  if (spec.selector) {
    const elements = [...document.querySelectorAll(spec.selector)];
    if (elements.length !== 1) return { ...result,matched:false,matches:elements.length };
    const e = elements[0], r=e.getBoundingClientRect(), s=getComputedStyle(e);
    result.text=(e.innerText ?? e.textContent ?? '').trim();
    result.matched &&= r.width>0 && r.height>0 && s.display!=='none' && s.visibility==='visible' && Number(s.opacity)>0;
    if (spec.text !== undefined) result.matched &&= result.text === spec.text;
  }
  return result;
}
async function evaluate(client, fn, argument) { return client.evaluate(`(${fn.toString()})(${JSON.stringify(argument)})`); }
async function chooseTarget(options) {
  let owned = null;
  if (options.session) {
    if (options.endpoint || options.target || options['url-match']) throw new Error('Use either --session or --endpoint with one target selector');
    owned = await sessionFile(options); options = { ...options, endpoint:owned.state.endpoint,target:owned.state.target };
  }
  if (!options.endpoint || Boolean(options.target) === Boolean(options['url-match'])) throw new Error('Specify --session, or --endpoint plus exactly one --target/--url-match');
  const list = await targets(options.endpoint);
  const matches = list.filter(t => options.target ? t.id===options.target : t.url.includes(options['url-match']));
  if (matches.length !== 1) throw new Blocked(`Target must be unique, found ${matches.length}`);
  return { target:matches[0],owned };
}
async function click(options) {
  if (!options.out || !options.capture) throw new Error('click requires --out and --capture from an inspected recent screenshot');
  const coordinates = options.x !== undefined || options.y !== undefined;
  if ((!options.selector && options.text===undefined && !coordinates) || (coordinates && (options.x===undefined || options.y===undefined))) throw new Error('Specify --selector, --text or both screenshot-pixel --x/--y');
  if (options.text!==undefined && options['target-text']!==undefined) throw new Error('Use either --text or --target-text');
  if (options['expect-text'] !== undefined && !options['expect-selector']) throw new Error('--expect-text needs --expect-selector');
  const timeout = numeric(options.timeout,10,0.1,60,'timeout'), maxAge=numeric(options['max-age'],120,1,300,'max-age');
  const out=path.resolve(options.out); await mkdir(out,{recursive:true});
  // Reserve once, before any input. A reused directory can never replay a click.
  const journal=path.join(out,'action.json'); const claim=await open(journal,'wx'); await claim.close();
  const record={kind:'background-click',backend:'CDP.Input.dispatchMouseEvent',status:'blocked',created_at:now(),action_id:randomUUID(),
    click_attempted:false,no_os_input_or_activation_apis_used:true,warnings:[]};
  await writeJson(journal,record);
  let client,owned,target;
  try {
    const previousPath=path.resolve(options.capture), previous=await readJson(previousPath);
    if (previous.status!=='captured' || !previous.image || !previous.dom) throw new Blocked('Previous capture is not a valid browser capture');
    const age=(Date.now()-Date.parse(previous.captured_at))/1000;
    if (!Number.isFinite(age) || age< -5 || age>maxAge) throw new Blocked('Screenshot is stale; recapture and inspect before clicking');
    const resolveEvidence=name=>path.isAbsolute(name)?name:path.resolve(path.dirname(previousPath),name);
    if (hash(await readFile(resolveEvidence(previous.image.path)))!==previous.image.sha256 || hash(await readFile(resolveEvidence(previous.dom.path)))!==previous.dom.sha256) throw new Blocked('Previous screenshot/DOM evidence changed');
    ({target,owned}=await chooseTarget(options));
    if (target.id!==previous.source?.target?.id) throw new Blocked('Capture belongs to a different target');
    record.target={id:target.id,url:target.url}; record.prior_capture={path:previousPath,sha256:hash(await readFile(previousPath))};
    const before=await capture(target,{out:path.join(out,'before')},false);
    record.before={path:path.join(out,'before','capture.json'),sha256:hash(await readFile(path.join(out,'before','capture.json')))};
    if (before.status!=='captured' || before.source.target.url!==previous.source.target.url || JSON.stringify(before.viewport)!==JSON.stringify(previous.viewport)) throw new Blocked('Page URL, viewport or scroll changed since inspection');
    const oldDom=await readJson(resolveEvidence(previous.dom.path)), currentDom=await readJson(before.dom.path);
    if (oldDom.text!==currentDom.text) throw new Blocked('Page text/state changed since inspection; no click sent');
    if (coordinates && (previous.image.width!==previous.viewport.width*previous.viewport.dpr || previous.image.height!==previous.viewport.height*previous.viewport.dpr)) throw new Blocked('Coordinate clicks require a viewport screenshot, never a full-page image');
    if (coordinates && previous.image.sha256!==before.image.sha256) throw new Blocked('Pixels changed since inspection; coordinate click refused');
    const spec={selector:options.selector || (options.text!==undefined?'button,a,input[type=button],input[type=submit],[role=button]':undefined),
      targetText:options.text ?? options['target-text']};
    if (coordinates) spec.point={x:numeric(options.x,0,0,previous.image.width-1,'x')*previous.viewport.width/previous.image.width,
      y:numeric(options.y,0,0,previous.image.height-1,'y')*previous.viewport.height/previous.image.height};
    client=await CDP.open(target.webSocketDebuggerUrl);
    const expected={selector:options['expect-selector'],text:options['expect-text'],url:options['expect-url']};
    const hasExpectation=!!(expected.selector || expected.url);
    if (hasExpectation) {
      record.expected_before=await evaluate(client,condition,expected);
      if (record.expected_before.matched) throw new Blocked('Expected result already exists; refusing a potentially duplicate action');
    }
    const first=await evaluate(client,locate,spec);
    if (first.blocked) throw new Blocked(first.blocked);
    await sleep(100);
    const second=await evaluate(client,locate,spec);
    if (second.blocked || JSON.stringify(first)!==JSON.stringify(second)) throw new Blocked(second.blocked || 'Target moved during preflight');
    await client.call('Input.dispatchMouseEvent',{type:'mouseMoved',...second.point,button:'none',buttons:0});
    const final=await evaluate(client,locate,spec);
    if (final.blocked || JSON.stringify(final)!==JSON.stringify(second)) throw new Blocked(final.blocked || 'Hover changed the target before press');
    record.resolved_target=final; record.status='uncertain';record.click_attempted=true;record.stage='press_may_be_delivered';
    await writeJson(journal,record);
    await client.call('Input.dispatchMouseEvent',{type:'mousePressed',...final.point,button:'left',buttons:1,clickCount:1});
    record.stage='release_may_be_delivered';await writeJson(journal,record);
    await client.call('Input.dispatchMouseEvent',{type:'mouseReleased',...final.point,button:'left',buttons:0,clickCount:1});
    record.stage='dispatched_once';
    if (hasExpectation) {
      const deadline=Date.now()+timeout*1000;
      while (Date.now()<deadline) {
        try { record.observed_after=await evaluate(client,condition,expected); if (record.observed_after.matched) break; } catch (error) { record.last_observation_error=error.message; }
        await sleep(100);
      }
      record.status=record.observed_after?.matched?'verified':'uncertain';
      if (record.status==='uncertain') record.warnings.push('Click sent once, expected result unconfirmed. Do not retry automatically.');
    } else record.warnings.push('Click sent once without a postcondition; success is unconfirmed.');
  } catch (error) {
    record.status=record.click_attempted?'uncertain':error instanceof Blocked?'blocked':'error'; record.reason=error.message;
  } finally {
    client?.close();
    if (target && record.click_attempted) {
      try {
        const after=await capture(target,{out:path.join(out,'after')},false);
        record.after={path:path.join(out,'after','capture.json'),sha256:hash(await readFile(path.join(out,'after','capture.json')))};
        if (after.status!=='captured') { record.status='uncertain';record.warnings.push('After-click screenshot is unconfirmed'); }
      } catch (error) { record.status='uncertain';record.warnings.push(`After-click capture failed: ${error.message}`); }
    }
    if (owned) {
      try { await writeFile(path.join(owned.dir,'activity'),now()); }
      catch (error) { record.warnings.push(`Session activity timestamp could not be updated: ${error.message}`); }
    }
    record.finished_at=now(); await writeJson(journal,record);
  }
  return record;
}

try {
  const {command,options}=parse(process.argv.slice(2)); let result;
  if (command==='start') result=await start(options);
  else if (command==='_worker') result=await worker(options);
  else if (command==='stop') result=await stop(options);
  else if (command==='status') result=(await sessionFile(options,false)).state;
  else if (command==='click') result=await click(options);
  else throw new Error('Usage: browser_click.mjs start|status|click|stop [options]');
  console.log(JSON.stringify(result,null,2));
  process.exitCode=result.status==='blocked'?2:result.status==='uncertain'?3:result.status==='error'?1:0;
} catch (error) { console.error(JSON.stringify({status:'error',error:error.message}));process.exitCode=1; }
