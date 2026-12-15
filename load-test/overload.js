// S6: overload behaviour of the public read workload (Phase 2, E3; docs/phase-2/ke-hoach-thuc-nghiem.md section 7).
// PROFILE=steady keeps one rate above the saturation point; PROFILE=spike goes normal -> spike -> normal
// and measures how long latency needs to recover. 429 is a valid answer (the E3 throttling filter sheds load with it),
// so goodput and latency are reported for accepted (2xx) requests only.
import exec from 'k6/execution';
import { fail } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import { BASE, fixture, request } from './lib/common.js';

const saved = fixture();
const PROFILE = __ENV.PROFILE || 'steady';
const num = (name, fallback) => Number(__ENV[name] || fallback);
const RATE = num('RATE', 1500);
const WARMUP = num('WARMUP_SECONDS', 30);
const WARMUP_RATE = num('WARMUP_RATE', 300);
const DURATION = num('DURATION_SECONDS', 120);
const BASE_RATE = num('BASE_RATE', 500);
const SPIKE_RATE = num('SPIKE_RATE', 2000);
const BEFORE_SECONDS = num('BEFORE_SECONDS', 60);
const SPIKE_SECONDS = num('SPIKE_SECONDS', 60);
const AFTER_SECONDS = num('AFTER_SECONDS', 120);
const WINDOW_SECONDS = num('WINDOW_SECONDS', 10);
const RECOVERY_FACTOR = num('RECOVERY_FACTOR', 2);
const MAX_VUS = num('MAX_VUS', 1500);
const READ_P95_MS = num('READ_P95_MS', 500);

if (!['steady', 'spike'].includes(PROFILE)) throw new Error('PROFILE must be steady or spike');
for (const [name, value] of Object.entries({ RATE, WARMUP_RATE, DURATION, BASE_RATE, SPIKE_RATE, BEFORE_SECONDS,
    SPIKE_SECONDS, AFTER_SECONDS, WINDOW_SECONDS, RECOVERY_FACTOR, MAX_VUS }))
    if (!(value > 0)) throw new Error(name + ' must be positive');
if (!(WARMUP >= 0)) throw new Error('WARMUP_SECONDS must not be negative');
if (AFTER_SECONDS % WINDOW_SECONDS !== 0) throw new Error('AFTER_SECONDS must be a multiple of WINDOW_SECONDS');

const requests = new Counter('overload_requests');
const accepted = new Counter('overload_accepted');
const rejected = new Counter('overload_rejected');
const failed = new Counter('overload_failed');
const acceptedLatency = new Trend('overload_accepted_latency', true);

// Spike windows: before, spike, then after-0, after-10, ... so recovery can be read per window.
const afterWindows = Array.from({ length: AFTER_SECONDS / WINDOW_SECONDS }, (_, index) => 'after-' + index * WINDOW_SECONDS);
const windows = PROFILE === 'spike' ? ['before', 'spike', ...afterWindows] : ['steady'];
function windowAt(elapsed) {
    if (PROFILE === 'steady') return 'steady';
    if (elapsed < BEFORE_SECONDS) return 'before';
    if (elapsed < BEFORE_SECONDS + SPIKE_SECONDS) return 'spike';
    const after = elapsed - BEFORE_SECONDS - SPIKE_SECONDS;
    return 'after-' + Math.min(AFTER_SECONDS - WINDOW_SECONDS, Math.floor(after / WINDOW_SECONDS) * WINDOW_SECONDS);
}

const scenarios = {};
if (WARMUP > 0) scenarios.warmup = { executor: 'constant-arrival-rate', rate: WARMUP_RATE, timeUnit: '1s',
    duration: WARMUP + 's', preAllocatedVUs: 50, maxVUs: Math.min(MAX_VUS, 300), exec: 'traffic', gracefulStop: '0s' };
scenarios.measure = PROFILE === 'steady'
    ? { executor: 'constant-arrival-rate', rate: RATE, timeUnit: '1s', duration: DURATION + 's', startTime: WARMUP + 's',
        preAllocatedVUs: Math.min(MAX_VUS, 200), maxVUs: MAX_VUS, exec: 'traffic', gracefulStop: '30s' }
    : { executor: 'ramping-arrival-rate', startRate: BASE_RATE, timeUnit: '1s', startTime: WARMUP + 's',
        preAllocatedVUs: Math.min(MAX_VUS, 200), maxVUs: MAX_VUS, exec: 'traffic', gracefulStop: '30s',
        stages: [{ target: BASE_RATE, duration: BEFORE_SECONDS + 's' }, { target: SPIKE_RATE, duration: '1s' },
            { target: SPIKE_RATE, duration: (SPIKE_SECONDS - 1) + 's' }, { target: BASE_RATE, duration: '1s' },
            { target: BASE_RATE, duration: (AFTER_SECONDS - 1) + 's' }] };

// Always-passing thresholds only make k6 report the per-window sub-metrics; overload beyond the SLO is the
// behaviour being measured, so handleSummary reports it instead of failing the run.
const thresholds = { 'dropped_iterations{scenario:measure}': ['count>=0'] };
for (const window of windows) {
    const tag = '{window:' + window + '}';
    thresholds['overload_requests' + tag] = ['count>=0'];
    thresholds['overload_accepted' + tag] = ['count>=0'];
    thresholds['overload_rejected' + tag] = ['count>=0'];
    thresholds['overload_failed' + tag] = ['count>=0'];
    thresholds['overload_accepted_latency' + tag] = ['max>=0'];
}
export const options = { scenarios: scenarios, thresholds: thresholds, discardResponseBodies: true,
    summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'] };

export function setup() {
    let showtimes = saved && saved.showtimes;
    if (!showtimes && saved && saved.showtimeId)
        showtimes = [{ id: saved.showtimeId, movieId: saved.movieIds[0], date: saved.showtimeDate }];
    if (!showtimes || !showtimes.length) fail('Use fixtures from seed.mjs with SEED_SCOPE=all or large');
    if (request('GET', '/api/v1/showtimes/' + showtimes[0].id + '/seats', null, null, [200], 'setup', 'setup').status !== 200)
        fail('Seat endpoint is not reachable for the fixture showtime');
    return { showtimes: showtimes.map(value => ({ id: value.id, movieId: value.movieId, date: value.date })) };
}

// Same public read mix as S5 (7:5:5): movie list, showtime list, seat status.
export function traffic(context) {
    const measuring = exec.scenario.name === 'measure';
    if (measuring) exec.vu.metrics.tags.window = windowAt((exec.instance.currentTestRunDuration - WARMUP * 1000) / 1000);
    else exec.vu.metrics.tags.window = 'warmup';
    const showtime = context.showtimes[Math.floor(Math.random() * context.showtimes.length)];
    const pick = Math.random() * 17;
    const path = pick < 7 ? '/api/v1/movies?page=1&pageSize=20'
        : pick < 12 ? '/api/v1/showtimes?movieId=' + showtime.movieId + '&date=' + encodeURIComponent(showtime.date)
            : '/api/v1/showtimes/' + showtime.id + '/seats';
    const response = request('GET', path, null, null, [200, 429]);
    if (!measuring) return;
    requests.add(1);
    if (response.status >= 200 && response.status < 300) {
        accepted.add(1);
        acceptedLatency.add(response.timings.duration);
    } else if (response.status === 429) rejected.add(1);
    else failed.add(1);
}

function windowSeconds(window) {
    if (window === 'steady') return DURATION;
    if (window === 'before') return BEFORE_SECONDS;
    if (window === 'spike') return SPIKE_SECONDS;
    return WINDOW_SECONDS;
}
function windowTarget(window) {
    if (window === 'steady') return RATE;
    return window === 'spike' ? SPIKE_RATE : BASE_RATE;
}

export function handleSummary(result) {
    const metric = key => result.metrics[key] ? result.metrics[key].values : {};
    const orNull = value => value === undefined ? null : value;
    const rows = windows.map(window => {
        const tag = '{window:' + window + '}';
        const sent = metric('overload_requests' + tag).count || 0;
        const ok = metric('overload_accepted' + tag).count || 0;
        const latency = metric('overload_accepted_latency' + tag);
        const seconds = windowSeconds(window);
        return { window: window, targetRate: windowTarget(window), seconds: seconds,
            offeredRate: sent / seconds, goodput: ok / seconds,
            rejectedRate: sent ? (metric('overload_rejected' + tag).count || 0) / sent : 0,
            failedRate: sent ? (metric('overload_failed' + tag).count || 0) / sent : 0,
            missingRate: Math.max(0, 1 - sent / (windowTarget(window) * seconds)),
            acceptedP50Ms: orNull(latency.med), acceptedP95Ms: orNull(latency['p(95)']), acceptedP99Ms: orNull(latency['p(99)']) };
    });
    const outcome = { profile: PROFILE, windows: rows, droppedIterations: metric('dropped_iterations{scenario:measure}').count || 0 };
    if (PROFILE === 'spike') {
        // Recovered from the first after-window whose accepted p95 is within RECOVERY_FACTOR x the pre-spike p95
        // and below the SLO, with no failed requests, as long as every later window stays that way.
        const before = rows[0].acceptedP95Ms;
        const limit = before === null ? READ_P95_MS : Math.min(READ_P95_MS, RECOVERY_FACTOR * before);
        const after = rows.slice(2);
        const healthy = row => row.acceptedP95Ms !== null && row.acceptedP95Ms <= limit && row.failedRate === 0;
        let recoveredFrom = null;
        for (let index = after.length - 1; index >= 0 && healthy(after[index]); index--) recoveredFrom = index;
        outcome.recoveryLimitMs = limit;
        outcome.recoverySeconds = recoveredFrom === null ? null : recoveredFrom * WINDOW_SECONDS;
        outcome.recoveredWithinRun = recoveredFrom !== null;
    }
    const metadata = { script: 'overload', measuredAt: new Date().toISOString(), baseUrl: BASE, gitCommit: __ENV.GIT_COMMIT || 'not recorded',
        profile: PROFILE, model: 'open model; one public read request per iteration; 2xx = accepted, 429 = rejected, other = failed',
        rate: PROFILE === 'steady' ? RATE : null, warmupSeconds: WARMUP, warmupRate: WARMUP_RATE, durationSeconds: PROFILE === 'steady' ? DURATION : null,
        spike: PROFILE === 'spike' ? { baseRate: BASE_RATE, spikeRate: SPIKE_RATE, beforeSeconds: BEFORE_SECONDS,
            spikeSeconds: SPIKE_SECONDS, afterSeconds: AFTER_SECONDS, windowSeconds: WINDOW_SECONDS, recoveryFactor: RECOVERY_FACTOR } : null,
        maxVUs: MAX_VUS, sloReadP95Ms: READ_P95_MS, resources: 'collect separately; not included in k6 metrics' };
    const fmt = value => value === null ? '-' : value.toFixed(1);
    const lines = ['overload (' + PROFILE + ')' + (PROFILE === 'spike' ? ': recovery ' + (outcome.recoverySeconds === null
        ? 'not reached' : outcome.recoverySeconds + 's') + ' (limit ' + fmt(outcome.recoveryLimitMs) + 'ms)' : ''),
        'window  target  offered  goodput  rejected%  failed%  missing%  p95ms  p99ms'];
    for (const row of rows) lines.push([row.window, row.targetRate, fmt(row.offeredRate), fmt(row.goodput),
        (100 * row.rejectedRate).toFixed(2), (100 * row.failedRate).toFixed(2), (100 * row.missingRate).toFixed(2),
        fmt(row.acceptedP95Ms), fmt(row.acceptedP99Ms)].join('  '));
    const files = { stdout: lines.join('\n') + '\n' };
    files[__ENV.SUMMARY_PATH || 'load-test/results/overload-' + PROFILE + '-' + Date.now() + '.json'] =
        JSON.stringify({ metadata: metadata, result: outcome, summary: result }, null, 2);
    return files;
}
