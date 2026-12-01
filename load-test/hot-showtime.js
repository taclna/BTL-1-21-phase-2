// S2: booking throughput on one hot showtime (Phase 2, E1; docs/phase-2/e1-tranh-ghe.md section 5).
// Open model at a fixed booking rate. Every iteration books the VU's own seat and then cancels it,
// so requests never compete for a seat; they only queue on the showtime lock being compared in E1.
import exec from 'k6/execution';
import { fail } from 'k6';
import { Counter, Trend } from 'k6/metrics';
import { BASE, fixture, request, parse, cleanupUsers } from './lib/common.js';

const saved = fixture(true);
const RATE = Number(__ENV.RATE || 50);
const WARMUP = Number(__ENV.WARMUP_SECONDS || 30);
const DURATION = Number(__ENV.DURATION_SECONDS || 120);
const MAX_VUS = Number(__ENV.MAX_VUS || 300);
const WARMUP_VUS = Number(__ENV.WARMUP_MAX_VUS || 50);
const BOOKING_P95_MS = Number(__ENV.BOOKING_P95_MS || 1000);
const MAX_ERROR_RATE = Number(__ENV.MAX_ERROR_RATE || 0.01);
const MAX_MISSING_RATE = Number(__ENV.MAX_MISSING_RATE || 0.01);

if (!Number.isInteger(RATE) || RATE < 1 || !(DURATION > 0) || !(WARMUP >= 0) || !(MAX_VUS >= 1) || !(WARMUP_VUS >= 1))
    throw new Error('Invalid RATE, DURATION_SECONDS, WARMUP_SECONDS, MAX_VUS or WARMUP_MAX_VUS');

const iterations = new Counter('hot_iterations');
const created = new Counter('hot_bookings_created');
const conflicts = new Counter('hot_seat_conflicts');
const cancelLatency = new Trend('hot_cancel_latency', true);

const scenarios = {};
if (WARMUP > 0) scenarios.warmup = { executor: 'constant-arrival-rate', rate: RATE, timeUnit: '1s', duration: WARMUP + 's',
    preAllocatedVUs: Math.min(WARMUP_VUS, 20), maxVUs: WARMUP_VUS, exec: 'traffic', gracefulStop: '10s' };
scenarios.measure = { executor: 'constant-arrival-rate', rate: RATE, timeUnit: '1s', duration: DURATION + 's',
    startTime: WARMUP + 's', preAllocatedVUs: Math.min(MAX_VUS, 50), maxVUs: MAX_VUS, exec: 'traffic', gracefulStop: '10s' };

// Always-passing thresholds: they only make k6 report the tagged sub-metrics. A rate above the
// saturation point is an expected result, so handleSummary decides whether this rate was sustainable.
export const options = { scenarios: scenarios, summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'], thresholds: {
    'measured_booking_latency{half:h1}': ['max>=0'], 'measured_booking_latency{half:h2}': ['max>=0'],
    'dropped_iterations{scenario:measure}': ['count>=0'], 'hot_iterations': ['count>=0'],
    'hot_bookings_created': ['count>=0'], 'hot_seat_conflicts': ['count>=0'], 'hot_cancel_latency': ['max>=0'] } };

function hotUsers() {
    const hot = saved && saved.hot;
    if (!hot || !hot.showtimeId || !Array.isArray(hot.users) || !hot.users.length)
        fail('Use fixtures from seed.mjs with SEED_SCOPE=hot');
    return hot;
}

export function setup() {
    const hot = hotUsers();
    // k6 VU ids are unique across scenarios; each VU must map to its own user and seat.
    if ((WARMUP > 0 ? WARMUP_VUS : 0) + MAX_VUS > hot.users.length)
        fail('WARMUP_MAX_VUS + MAX_VUS (' + ((WARMUP > 0 ? WARMUP_VUS : 0) + MAX_VUS) + ') exceeds hot users (' +
            hot.users.length + '); seed more with HOT_SEATS or lower MAX_VUS');
    if (new Set(hot.users.map(user => user.seatId)).size !== hot.users.length) fail('Hot users must own distinct seats');
    cleanupUsers(hot.users);
}

let pendingBooking = null; // per VU: booking whose cancel failed, released before the next booking

export function traffic() {
    const hot = saved.hot;
    const user = hot.users[exec.vu.idInTest - 1];
    if (!user) fail('VU ' + exec.vu.idInTest + ' has no hot user; raise HOT_SEATS');
    const measuring = exec.scenario.name === 'measure';
    if (measuring) {
        const elapsed = (exec.instance.currentTestRunDuration - WARMUP * 1000) / 1000;
        exec.vu.metrics.tags.half = elapsed < DURATION / 2 ? 'h1' : 'h2';
        iterations.add(1);
    } else exec.vu.metrics.tags.half = 'warmup';
    if (pendingBooking) {
        const released = request('DELETE', '/api/v1/bookings/' + pendingBooking, null, user.token, [204], 'cleanup', 'cleanup');
        if (released.status !== 204) return;
        pendingBooking = null;
    }
    const response = request('POST', '/api/v1/bookings', { showtimeId: hot.showtimeId, seatIds: [user.seatId] },
        user.token, [201], 'booking');
    if (response.status === 409) { if (measuring) conflicts.add(1); return; }
    if (response.status !== 201) return;
    const body = parse(response);
    const bookingId = body && body.data && body.data.bookingId;
    if (!bookingId) fail('Booking response did not return data.bookingId');
    if (measuring) created.add(1);
    const cancelled = request('DELETE', '/api/v1/bookings/' + bookingId, null, user.token, [204], 'cancel');
    if (measuring) cancelLatency.add(cancelled.timings.duration);
    if (cancelled.status !== 204) pendingBooking = bookingId;
}

export function teardown() { cleanupUsers(hotUsers().users); }

export function handleSummary(result) {
    const metric = key => result.metrics[key] ? result.metrics[key].values : {};
    const valueOrNull = value => value === undefined ? null : value;
    const post = metric('measured_booking_latency');
    const firstHalf = metric('measured_booking_latency{half:h1}');
    const secondHalf = metric('measured_booking_latency{half:h2}');
    const iterationCount = metric('hot_iterations').count || 0;
    const createdCount = metric('hot_bookings_created').count || 0;
    const outcome = {
        targetRate: RATE,
        achievedRate: createdCount / DURATION,
        bookingsCreated: createdCount,
        iterationsStarted: iterationCount,
        droppedIterations: metric('dropped_iterations{scenario:measure}').count || 0,
        missingRate: Math.max(0, 1 - iterationCount / (RATE * DURATION)),
        postP50Ms: valueOrNull(post.med), postP95Ms: valueOrNull(post['p(95)']), postP99Ms: valueOrNull(post['p(99)']),
        postP95FirstHalfMs: valueOrNull(firstHalf['p(95)']), postP95SecondHalfMs: valueOrNull(secondHalf['p(95)']),
        cancelP95Ms: valueOrNull(metric('hot_cancel_latency')['p(95)']),
        seatConflicts: metric('hot_seat_conflicts').count || 0,
        technicalErrorRate: metric('measured_technical_error').rate || 0,
        unexpectedStatuses: metric('measured_unexpected').count || 0
    };
    outcome.sustainable = createdCount > 0 && outcome.postP95Ms !== null && outcome.postP95Ms < BOOKING_P95_MS
        && outcome.technicalErrorRate < MAX_ERROR_RATE && outcome.missingRate < MAX_MISSING_RATE
        && outcome.unexpectedStatuses === 0 && outcome.seatConflicts === 0;
    const metadata = { script: 'hot-showtime', measuredAt: new Date().toISOString(), baseUrl: BASE,
        gitCommit: __ENV.GIT_COMMIT || 'not recorded', showtimeId: saved.hot.showtimeId, hotUsers: saved.hot.users.length,
        model: 'open model; constant-arrival-rate; one booking per iteration (POST own seat, then DELETE it)',
        targetRate: RATE, warmupSeconds: WARMUP, durationSeconds: DURATION, maxVUs: MAX_VUS, warmupMaxVUs: WARMUP_VUS,
        slo: { bookingP95Ms: BOOKING_P95_MS, maxTechnicalErrorRate: MAX_ERROR_RATE, maxMissingRate: MAX_MISSING_RATE },
        note: 'missingRate = 1 - iterationsStarted / (targetRate x durationSeconds); seatConflicts must be 0 because each VU owns its seat',
        resources: 'collect separately; not included in k6 metrics' };
    const fmt = value => value === null ? '-' : value.toFixed(2);
    const stdout = 'hot-showtime: target ' + RATE + '/s, achieved ' + fmt(outcome.achievedRate) + '/s, POST p50/p95/p99 ' +
        fmt(outcome.postP50Ms) + '/' + fmt(outcome.postP95Ms) + '/' + fmt(outcome.postP99Ms) + 'ms (p95 halves ' +
        fmt(outcome.postP95FirstHalfMs) + ' -> ' + fmt(outcome.postP95SecondHalfMs) + 'ms), missing ' +
        (outcome.missingRate * 100).toFixed(2) + '%, conflicts ' + outcome.seatConflicts + ', sustainable ' +
        (outcome.sustainable ? 'yes' : 'no') + '\n';
    const files = { stdout: stdout };
    files[__ENV.SUMMARY_PATH || 'load-test/results/hot-showtime-' + RATE + 'rps-' + Date.now() + '.json'] =
        JSON.stringify({ metadata: metadata, result: outcome, summary: result }, null, 2);
    return files;
}
