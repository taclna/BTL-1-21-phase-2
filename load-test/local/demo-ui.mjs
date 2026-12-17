// Local control page for demo-load.ps1. Run: node load-test/local/demo-ui.mjs (or double-click demo-ui.cmd).
// It binds to 127.0.0.1 only and can start nothing but the fixed actions below.
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const results = path.resolve(here, '../results');
const port = Number(process.env.DEMO_UI_PORT || 7070);
const origins = ['http://127.0.0.1:' + port, 'http://localhost:' + port];
const env = (name, fallback) => process.env[name] || fallback;
const grafana = 'http://127.0.0.1:' + env('GRAFANA_PORT', '3000');
const services = {
    nginx: 'http://127.0.0.1:' + env('SCALE_NGINX_PORT', '8080') + '/nginx-health',
    api1: 'http://127.0.0.1:' + env('SCALE_API1_PORT', '8081') + '/actuator/health/readiness',
    api2: 'http://127.0.0.1:' + env('SCALE_API2_PORT', '8082') + '/actuator/health/readiness',
    grafana: grafana + '/api/health'
};
const actions = ['prepare', 'contention', 'spike', 'failover', 'stop'];
const spikeRates = [3000, 2000]; // the first one is the default
const loadSeconds = { spike: 100, failover: 75 }; // must match demo-load.ps1
const binSeconds = 2.5; // one column of the charts
const version = 3; // change it together with the one in demo-ui.html when the events change

const clients = new Set();
let child = null;
let run = null; // { id, action, rate, startedAt, loadStartedAt, killedAt, endedAt, state: running | done | failed | cancelled }
let lines = [];
let series = null; // { id, bins: [{ from, to, ok: [api1, api2], rejected, failed }] } of the current or last load run
const finished = {}; // last finished run of each action: { run, lines, series }, so a page reload loses nothing
let status = null;

function send(type, value) {
    for (const client of clients) client.write('event: ' + type + '\ndata: ' + JSON.stringify(value) + '\n\n');
}

async function readStatus() {
    const up = {};
    await Promise.all(Object.entries(services).map(async ([name, url]) => {
        try { up[name] = (await fetch(url, { signal: AbortSignal.timeout(1500) })).ok; } catch { up[name] = false; }
    }));
    let expiresAt = null, seatsLeft = 0;
    try {
        expiresAt = Date.parse(JSON.parse(fs.readFileSync(path.join(results, 'demo-fixtures.json'), 'utf8')).createdAt) + 3600000;
        seatsLeft = 9 - Number(fs.readFileSync(path.join(results, 'demo-contention-index.txt'), 'utf8'));
    } catch { /* not prepared yet */ }
    return { up, expiresAt, seatsLeft };
}
async function pollStatus() {
    status = await readStatus();
    send('status', status);
    setTimeout(pollStatus, 1500);
}

// The counters are read from the APIs every second; Prometheus scrapes too rarely for a live chart.
let samples = { api1: [], api2: [] }; // { time, ok, rejected, failed } of the current load run
async function readCounters(name) {
    const asked = Date.now();
    const response = await fetch(services[name].replace('health/readiness', 'prometheus'), { signal: AbortSignal.timeout(3000) });
    const sample = { ok: 0, rejected: 0, failed: 0 };
    for (const line of (await response.text()).split('\n')) {
        const value = Number(line.slice(line.lastIndexOf(' ') + 1));
        if (line.startsWith('cinema_rate_limit_rejected_total')) sample.rejected += value;
        else if (line.startsWith('http_server_requests_seconds_count{') && line.includes('uri="/api/v1/')) sample[line.includes('status="5') ? 'failed' : 'ok'] += value;
    }
    return { time: (asked + Date.now()) / 2, ...sample };
}
async function pollCounters(name) {
    const of = run, end = of && of.loadStartedAt ? of.loadStartedAt + loadSeconds[of.action] * 1000 : Infinity;
    if (of && loadSeconds[of.action] && samples[name].every(sample => sample.time < end) && (of.state === 'running' || Date.now() < end + 5000)) {
        try {
            const sample = await readCounters(name);
            if (run.id === of.id && !(name === 'api2' && run.killedAt)) {
                samples[name].push(sample);
                sendSeries();
            }
        } catch { /* stopped or too busy to answer; the gap is filled between the neighbouring samples */ }
        if (name === 'api2' && run.killedAt) sendSeries();
    }
    setTimeout(pollCounters, 1000, name);
}
function readBins() {
    const start = run.loadStartedAt, end = start + loadSeconds[run.action] * 1000, kinds = ['ok', 'rejected', 'failed'], bins = [];
    const apis = ['api1', 'api2'].map(name => {
        const list = [...samples[name]], last = list.at(-1), previous = list.at(-2);
        // API 2 takes the counts after its last sample with it, so its last known rate is kept up to the kill.
        if (name === 'api2' && run.killedAt && previous) {
            const factor = Math.max(0, run.killedAt - last.time) / (last.time - previous.time), extended = { time: run.killedAt };
            for (const kind of kinds) extended[kind] = last[kind] + (last[kind] - previous[kind]) * factor;
            list.push(extended, { ...extended, time: end + 60000 });
        }
        // Counters stand still outside the run, so pin them at its edges instead of spreading the load past them.
        const before = list.filter(sample => sample.time < start).at(-1), after = list.find(sample => sample.time >= end);
        if (before) list.push({ ...before, time: start });
        if (after) list.push({ ...after, time: end });
        return list.sort((a, b) => a.time - b.time);
    });
    if (apis.some(list => list.length < 2)) return bins;
    const valueAt = (list, time, kind) => {
        const next = list.findIndex(sample => sample.time >= time);
        if (next <= 0) return list[0][kind];
        const a = list[next - 1], b = list[next];
        return a[kind] + (b[kind] - a[kind]) * (time - a.time) / (b.time - a.time);
    };
    for (let from = 0; from < loadSeconds[run.action]; from += binSeconds) {
        const left = start + from * 1000, right = left + binSeconds * 1000;
        if (apis.some(list => list.at(-1).time < right)) break;
        const rate = (list, kind) => Math.max(0, valueAt(list, right, kind) - valueAt(list, left, kind)) / binSeconds;
        const total = kind => rate(apis[0], kind) + rate(apis[1], kind);
        bins.push({ from, to: from + binSeconds, ok: apis.map(list => rate(list, 'ok')), rejected: total('rejected'), failed: total('failed') });
    }
    return bins;
}
function sendSeries() {
    if (!run.loadStartedAt) return;
    const bins = readBins();
    if (series && series.bins.length === bins.length) return;
    series = { id: run.id, bins };
    if (finished[run.action] && finished[run.action].run.id === run.id) finished[run.action].series = series;
    send('series', series);
}

function addLine(line) {
    lines.push(line);
    send('line', line);
    const progress = line.match(/^measure.*\[\s*(\d+)%/);
    let changed = false;
    if (progress && loadSeconds[run.action] && !run.loadStartedAt) {
        run.loadStartedAt = Date.now() - Number(progress[1]) * 10 * loadSeconds[run.action];
        changed = true;
    }
    if (/Killing API 2/.test(line)) { run.killedAt = Date.now(); changed = true; }
    if (changed) send('run', run);
}
function launch(action, extra = []) {
    const started = spawn('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
        path.join(here, 'demo-load.ps1'), action, ...extra], { windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    for (const stream of [started.stdout, started.stderr]) {
        let rest = '';
        stream.setEncoding('utf8');
        stream.on('data', chunk => {
            const parts = (rest + chunk).split(/\r\n|\n|\r/);
            rest = parts.pop();
            for (const line of parts) if (line.trim()) addLine(line);
        });
        stream.on('end', () => { if (rest.trim()) addLine(rest); });
    }
    return started;
}
function finish(state) {
    child = null;
    run = { ...run, state, endedAt: Date.now() };
    // New fixtures or a stopped stack make the earlier results out of date.
    if (['prepare', 'stop'].includes(run.action) && state === 'done') for (const key in finished) delete finished[key];
    if (run.action !== 'stop' || state === 'failed') finished[run.action] = { run, lines, series };
    send('run', run);
}
function start(action, extra = [], rate = null) {
    lines = [];
    series = null;
    samples = { api1: [], api2: [] };
    run = { id: Date.now(), action, rate, startedAt: Date.now(), endedAt: null, state: 'running' };
    send('run', run);
    child = launch(action, extra);
    child.on('error', error => { addLine(error.message); finish('failed'); });
    child.on('close', code => {
        if (run.state !== 'running') return;
        if (!run.cancelling) return finish(code === 0 ? 'done' : 'failed');
        if (run.action !== 'failover') return finish('cancelled');
        // The script was killed before it could bring API 2 back.
        child = launch('restore');
        child.on('close', restored => finish(restored === 0 ? 'cancelled' : 'failed'));
    });
}
function killTree() { if (child && child.pid) spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true }); }

function reply(response, code, value) {
    response.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
    response.end(JSON.stringify(value));
}
const server = http.createServer(async (request, response) => {
    // Other sites open in the same browser must not be able to drive the demo.
    if (!origins.includes('http://' + request.headers.host)) return reply(response, 403, { error: 'Host not allowed' });
    const url = new URL(request.url, origins[0]);
    if (request.method === 'GET' && url.pathname === '/') {
        response.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
        return response.end(fs.readFileSync(path.join(here, 'demo-ui.html')));
    }
    if (request.method === 'GET' && /^\/fonts\/[a-z0-9-]+\.woff2$/.test(url.pathname)) {
        const font = path.join(here, url.pathname);
        if (!fs.existsSync(font)) return reply(response, 404, { error: 'Not found' });
        response.writeHead(200, { 'Content-Type': 'font/woff2', 'Cache-Control': 'max-age=86400' });
        return response.end(fs.readFileSync(font));
    }
    if (request.method === 'GET' && url.pathname === '/events') {
        response.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store' });
        response.write('event: hello\ndata: ' + JSON.stringify({ version, grafana, run, lines, status, series, finished }) + '\n\n');
        clients.add(response);
        request.on('close', () => clients.delete(response));
        return;
    }
    if (request.method === 'POST') {
        if (!origins.includes(request.headers.origin)) return reply(response, 403, { error: 'Origin not allowed' });
        if (url.pathname === '/cancel') {
            if (!child || run.cancelling) return reply(response, 409, { error: 'Không có gì để dừng.' });
            run.cancelling = true;
            send('run', run);
            killTree();
            return reply(response, 202, {});
        }
        const action = url.pathname.replace('/run/', '');
        if (actions.includes(action)) {
            if (child) return reply(response, 409, { error: 'Đang chạy một bước khác.' });
            const asked = Number(url.searchParams.get('rate')), rate = spikeRates.includes(asked) ? asked : spikeRates[0];
            if (action === 'spike') start(action, ['-SpikeRate', String(rate)], rate); else start(action);
            return reply(response, 202, {});
        }
    }
    reply(response, 404, { error: 'Not found' });
});
server.on('error', error => {
    console.error(error.code === 'EADDRINUSE' ? 'Port ' + port + ' is busy. The page may already be open: ' + origins[0]
        : error.message);
    process.exit(1);
});
server.listen(port, '127.0.0.1', () => {
    console.log('Load demo page: ' + origins[0] + '\nPress Ctrl+C to stop the page. The Docker stack keeps running until you press "Tắt hệ thống".');
    if (!process.argv.includes('--no-open')) spawn('cmd.exe', ['/c', 'start', '', origins[0]], { windowsHide: true, stdio: 'ignore' });
    pollStatus();
    pollCounters('api1');
    pollCounters('api2');
});
for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, () => { killTree(); process.exit(0); });
