import http from 'k6/http';
import exec from 'k6/execution';
import { check, fail } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

export const BASE = (__ENV.BASE_URL || 'http://127.0.0.1:8080').replace(/\/$/, '');
export const VUS = Number(__ENV.VUS || 10);
export const WARMUP = Number(__ENV.WARMUP_SECONDS || 30);
export const DURATION = Number(__ENV.DURATION_SECONDS || 120);
const measuredRequests = new Counter('measured_requests');
const technicalErrors = new Rate('measured_technical_error');
const businessErrors = new Rate('measured_business_error');
const unexpected = new Counter('measured_unexpected');
const readLatency = new Trend('measured_read_latency', true);
const bookingLatency = new Trend('measured_booking_latency', true);

export function uuidv4() {
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
        const r = (Math.random() * 16) | 0;
        const v = c === 'x' ? r : (r & 0x3) | 0x8;
        return v.toString(16);
    });
}

export function parse(response) {
    try { const value = response.json(); return value; } catch (_) { return null; }
}
export function data(response) { const value = parse(response); return value && (value.data === undefined ? value : value.data); }
export function request(method, path, payload, token, expected = [200], kind = 'read', phaseOverride, extraHeaders = null) {
    const phase = phaseOverride || (exec.scenario.name === 'measure' ? 'measure' : 'warmup');
    const route = path.split('?')[0].replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/g, ':id');
    const headers = Object.assign(
        { 'Content-Type': 'application/json' },
        token ? { Authorization: 'Bearer ' + token } : {},
        extraHeaders || {}
    );
    if (method === 'POST' && path.startsWith('/api/v1/bookings') && !headers['Idempotency-Key']) {
        headers['Idempotency-Key'] = uuidv4();
    }
    const response = http.request(method, BASE + path, payload == null ? null : JSON.stringify(payload), {
        headers: headers,
        tags: { name: method + ' ' + route, phase: phase },
        responseCallback: http.expectedStatuses(...expected)
    });
    check(response, { 'HTTP status matches contract': r => expected.includes(r.status) }, { phase: phase });
    if (phase === 'measure') {
        measuredRequests.add(1);
        technicalErrors.add(response.status === 0 || response.status >= 500);
        businessErrors.add(response.status >= 400 && response.status < 500);
        unexpected.add(expected.includes(response.status) ? 0 : 1);
        if (kind === 'read') readLatency.add(response.timings.duration);
        if (kind === 'booking') bookingLatency.add(response.timings.duration);
    }
    return response;
}
export function constantOptions(includeBooking = false) {
    if (!Number.isInteger(VUS) || VUS < 1 || WARMUP < 0 || DURATION <= 0) fail('Invalid VUS or duration');
    const scenarios = {};
    if (WARMUP > 0) scenarios.warmup = { executor: 'constant-vus', vus: VUS, duration: WARMUP + 's', exec: 'traffic', gracefulStop: '0s' };
    scenarios.measure = { executor: 'constant-vus', vus: VUS, startTime: WARMUP + 's', duration: DURATION + 's', exec: 'traffic', gracefulStop: '5s' };
    const thresholds = {
        measured_technical_error: ['rate<0.01'],
        measured_business_error: ['rate<0.01'],
        measured_unexpected: ['count==0'],
        measured_read_latency: ['p(95)<' + (__ENV.READ_P95_MS || 500)],
        'checks{phase:measure}': ['rate==1']
    };
    if (includeBooking) thresholds.measured_booking_latency = ['p(95)<' + (__ENV.BOOKING_P95_MS || 1000)];
    return { scenarios: scenarios, thresholds: thresholds, summaryTrendStats: ['avg','med','p(95)','p(99)','max'] };
}
export function fixture(required = false) {
    if (!__ENV.FIXTURES) {
        if (required) fail('Set FIXTURES to the absolute path of generated fixtures.local.json');
        return null;
    }
    return JSON.parse(open(__ENV.FIXTURES));
}
export function adminToken() {
    if (__ENV.ADMIN_TOKEN) return __ENV.ADMIN_TOKEN;
    if (!__ENV.ADMIN_USERNAME || !__ENV.ADMIN_PASSWORD) fail('Set ADMIN_TOKEN or ADMIN_USERNAME and ADMIN_PASSWORD');
    const response = request('POST', '/api/v1/auth/login', { username: __ENV.ADMIN_USERNAME, password: __ENV.ADMIN_PASSWORD }, null, [200], 'setup', 'setup');
    const result = data(response);
    if (response.status !== 200 || !result || !result.accessToken) fail('Admin login failed');
    return result.accessToken;
}
export function cleanupUsers(users) {
    for (const user of users) {
        const response = request('GET', '/api/v1/bookings', null, user.token, [200], 'cleanup', 'cleanup');
        const result = parse(response);
        const bookings = Array.isArray(result) ? result : result && result.data;
        if (response.status !== 200 || !Array.isArray(bookings)) fail('Cannot list bookings for cleanup');
        for (const booking of bookings) {
            if (!booking.bookingId) fail('Booking list did not return bookingId');
            if (booking.status !== 'CONFIRMED') continue;
            const cancelled = request('DELETE', '/api/v1/bookings/' + booking.bookingId, null,
                user.token, [204], 'cleanup', 'cleanup');
            if (cancelled.status !== 204) fail('Fixture booking cleanup failed');
        }
    }
}
export function summary(name, result, extraMetadata = {}) {
    const metric = key => result.metrics[key] ? result.metrics[key].values : {};
    const bookingsRead = name === 'bookings-read' || name === 'admin-bookings-read';
    const sustained = name === 'movie-read' || name === 'booking' || bookingsRead;
    const overlap = name === 'overlap';
    const measureSeconds = sustained ? DURATION : overlap ? Number(__ENV.DURATION_SECONDS || 60) : null;
    const metadata = { script: name, measuredAt: new Date().toISOString(), baseUrl: BASE,
        gitCommit: __ENV.GIT_COMMIT || 'not recorded', vus: name === 'smoke' ? 1 : VUS, warmupSeconds: sustained ? WARMUP : 0,
        durationSeconds: measureSeconds, measuredThroughput: measureSeconds ? (metric('measured_requests').count || 0) / measureSeconds : null,
        model: name === 'movie-read' ? 'closed loop; one Movie request per iteration; think time 100ms'
            : name === 'booking' ? 'closed loop; one business request per iteration; think time 100ms'
                : bookingsRead ? 'closed loop; one booking list page per iteration; think time 100ms'
                : overlap ? 'closed loop; 2-4 overlapping seats per iteration in shuffled order; think time 100ms'
                    : 'functional or one-shot contention check',
        resources: 'collect separately; not included in k6 metrics' };
    Object.assign(metadata, extraMetadata);
    const files = { stdout: name + ': measured requests=' + (metric('measured_requests').count || 0) +
        ', GET p95=' + (metric('measured_read_latency')['p(95)'] || 0).toFixed(2) + 'ms' +
        ', booking p95=' + (metric('measured_booking_latency')['p(95)'] || 0).toFixed(2) + 'ms' +
        ', business errors=' + ((metric('measured_business_error').rate || 0) * 100).toFixed(2) + '%\n' };
    files[__ENV.SUMMARY_PATH || 'load-test/results/' + name + '-' + Date.now() + '.json'] = JSON.stringify({ metadata: metadata, summary: result }, null, 2);
    return files;
}
