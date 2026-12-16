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
const prometheus = 'http://127.0.0.1:' + env('PROMETHEUS_PORT', '9090');
const services = {
    nginx: 'http://127.0.0.1:' + env('SCALE_NGINX_PORT', '8080') + '/nginx-health',
    api1: 'http://127.0.0.1:' + env('SCALE_API1_PORT', '8081') + '/actuator/health/readiness',
    api2: 'http://127.0.0.1:' + env('SCALE_API2_PORT', '8082') + '/actuator/health/readiness',
    grafana: grafana + '/api/health'
};
const actions = ['prepare', 'contention', 'spike', 'failover', 'stop'];
const spikeRates = [2000, 3000];
const loadSeconds = { spike: 100, failover: 75 }; // must match demo-load.ps1
const binSeconds = 5; // Prometheus scrapes every 5 seconds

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

// Raw counters are read instead of rate() so that every bin shows its own five seconds without delay.
async function readSeries(of) {
    const start = of.loadStartedAt / 1000, end = start + loadSeconds[of.action];
    const at = Math.min(Date.now() / 1000, end + 2 * binSeconds), range = Math.ceil(at - start + 3 * binSeconds);
    const read = async selector => {
        const query = new URLSearchParams({ query: selector + '[' + range + 's]', time: at.toFixed(3) });
        const response = await fetch(prometheus + '/api/v1/query?' + query, { signal: AbortSignal.timeout(2000) });
        return (await response.json()).data.result;
    };
    const [requests, limited] = await Promise.all([
        read('http_server_requests_seconds_count{job="cinema-api",uri=~"/api/v1/.*"}'),
        read('cinema_rate_limit_rejected_total{job="cinema-api"}')]);
    const killed = (of.killedAt || Infinity) / 1000;
    const apis = ['api1', 'api2'].map(name => {
        const samples = new Map(); // scrape time -> { ok, rejected, failed }
        const add = (list, kind) => list.filter(item => item.metric.instance === name).forEach(item => item.values.forEach(([time, value]) => {
            if (name === 'api2' && time > killed) return;
            if (!samples.has(time)) samples.set(time, { time, ok: 0, rejected: 0, failed: 0 });
            samples.get(time)[kind(item.metric)] += Number(value);
        }));
        add(requests, metric => metric.status.startsWith('5') ? 'failed' : 'ok');
        add(limited, () => 'rejected');
        const sorted = [...samples.values()].sort((a, b) => a.time - b.time), last = sorted.at(-1), previous = sorted.at(-2);
        // API 2 takes the counts after its last scrape with it, so its last known rate is kept up to the kill.
        if (name === 'api2' && killed < Infinity && previous) {
            const factor = (killed - last.time) / (last.time - previous.time), extended = { time: killed };
            for (const kind of ['ok', 'rejected', 'failed']) extended[kind] = last[kind] + (last[kind] - previous[kind]) * factor;
            sorted.push(extended, { ...extended, time: end + 60 });
        }
        // Counters stand still outside the run, so pin them at its edges instead of spreading the load past them.
        const before = sorted.filter(sample => sample.time < start).at(-1), after = sorted.find(sample => sample.time >= end);
        if (before) sorted.push({ ...before, time: start });
        if (after) sorted.push({ ...after, time: end });
        return sorted.sort((a, b) => a.time - b.time);
    });
    const valueAt = (samples, time, kind) => {
        const next = samples.findIndex(sample => sample.time >= time);
        if (next <= 0) return samples[0][kind];
        const a = samples[next - 1], b = samples[next];
        return a[kind] + (b[kind] - a[kind]) * (time - a.time) / (b.time - a.time);
    };
    const bins = [];
    if (apis.some(samples => samples.length < 2)) return bins;
    for (let from = 0; from < loadSeconds[of.action]; from += binSeconds) {
        const to = from + binSeconds;
        if (apis.some(samples => samples.at(-1).time < start + to)) break;
        const rate = (samples, kind) => Math.max(0, valueAt(samples, start + to, kind) - valueAt(samples, start + from, kind)) / binSeconds;
        const total = kind => rate(apis[0], kind) + rate(apis[1], kind);
        bins.push({ from, to, ok: apis.map(samples => rate(samples, 'ok')), rejected: total('rejected'), failed: total('failed') });
    }
    return bins;
}
async function pollSeries() {
    const of = run;
    if (of && of.loadStartedAt && loadSeconds[of.action] && Date.now() < of.loadStartedAt + (loadSeconds[of.action] + 15) * 1000) {
        try {
            const next = { id: of.id, bins: await readSeries(of) };
            if (run.id === of.id) {
                series = next;
                if (finished[of.action] && finished[of.action].run.id === of.id) finished[of.action].series = next;
                send('series', next);
            }
        } catch { /* Prometheus is not answering; the next poll tries again */ }
    }
    setTimeout(pollSeries, 1500);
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
        response.write('event: hello\ndata: ' + JSON.stringify({ grafana, run, lines, status, series, finished }) + '\n\n');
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
    pollSeries();
});
for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(signal, () => { killTree(); process.exit(0); });
