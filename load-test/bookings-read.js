// E4: paged booking lists on the large dataset (Phase 2, docs/phase-2/ke-hoach-thuc-nghiem.md section 8).
// TARGET=user reads GET /bookings as the heavy users (200-500 bookings each); TARGET=admin reads
// GET /admin/bookings. They are separate runs so the cost of sorting and counting the whole table for
// the admin list does not hide the cost of loading seats per booking (N+1) in the user list.
import exec from 'k6/execution';
import { check, fail, sleep } from 'k6';
import { adminToken, constantOptions, fixture, parse, request, summary } from './lib/common.js';

const saved = fixture(true);
const TARGET = __ENV.TARGET || 'user';
const PAGE_SIZE = Number(__ENV.PAGE_SIZE || 20);
// Admins read recent bookings; a random page of the whole table would mostly measure deep OFFSET.
const ADMIN_PAGES = Number(__ENV.ADMIN_PAGES || 10);

if (!['user', 'admin'].includes(TARGET)) throw new Error('TARGET must be user or admin');
if (!Number.isInteger(PAGE_SIZE) || PAGE_SIZE < 1 || PAGE_SIZE > 100) throw new Error('PAGE_SIZE must be from 1 to 100');
if (!Number.isInteger(ADMIN_PAGES) || ADMIN_PAGES < 1) throw new Error('ADMIN_PAGES must be a positive integer');

const path = TARGET === 'admin' ? '/api/v1/admin/bookings' : '/api/v1/bookings';
export const options = constantOptions();

function listPage(token, page, phase) {
    return request('GET', path + '?page=' + page + '&pageSize=' + PAGE_SIZE, null, token, [200], phase || 'read', phase);
}

// One reader per account with its real number of bookings, so every response can be checked for its exact size.
function reader(token, label) {
    const body = parse(listPage(token, 1, 'setup'));
    const total = body && body.meta && body.meta.totalItems;
    if (!total) fail('No bookings for ' + label + '; seed with SEED_SCOPE=large or refresh the tokens');
    const pages = Math.ceil(total / PAGE_SIZE);
    return { token: token, total: total, pages: TARGET === 'admin' ? Math.min(pages, ADMIN_PAGES) : pages };
}

export function setup() {
    if (!Array.isArray(saved.heavyUsers) || !saved.heavyUsers.length) fail('Use fixtures from seed.mjs with SEED_SCOPE=large');
    if (TARGET === 'admin') return { readers: [reader(adminToken(), 'admin')] };
    return { readers: saved.heavyUsers.map(user => reader(user.token, user.username)) };
}

export function traffic(context) {
    const account = context.readers[Math.floor(Math.random() * context.readers.length)];
    const page = 1 + Math.floor(Math.random() * account.pages);
    const response = listPage(account.token, page);
    const expected = Math.min(PAGE_SIZE, account.total - (page - 1) * PAGE_SIZE);
    check(response, { 'Booking page matches contract': r => {
        const body = parse(r);
        return !!body && Array.isArray(body.data) && body.data.length === expected
            && !!body.meta && body.meta.page === page && body.meta.totalItems === account.total;
    } }, { phase: exec.scenario.name });
    sleep(0.1);
}

export function handleSummary(result) {
    return summary(TARGET === 'admin' ? 'admin-bookings-read' : 'bookings-read', result,
        { target: TARGET, pageSize: PAGE_SIZE, adminPages: TARGET === 'admin' ? ADMIN_PAGES : null });
}
