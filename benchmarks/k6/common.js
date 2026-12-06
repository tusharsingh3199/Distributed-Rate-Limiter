import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const allowed = new Counter('drl_allowed');
const denied = new Counter('drl_denied');
http.setResponseCallback(http.expectedStatuses(200, 429));

export const base = __ENV.BASE_URL || 'http://localhost:8080';
export const num = (name, fallback) => parseInt(__ENV[name] || fallback);
export const duration = __ENV.DURATION || '60s';
export const thresholds = { http_req_duration: ['p(95)<50', 'p(99)<100'], http_req_failed: ['rate<0.001'] };
export const arrival = (rate) => ({ executor: 'constant-arrival-rate', rate, timeUnit: '1s', duration, preAllocatedVUs: num('VUS', '500'), maxVUs: num('MAX_VUS', '5000') });
export const randomKey = (prefix) => `${prefix}-${Math.floor(Math.random() * num('KEYS', '10000'))}`;

export function hit(key) {
  const res = http.get(`${base}/api/items`, { headers: { 'X-API-Key': key } });
  (res.status === 200 ? allowed : denied).add(1);
  check(res, { 'status is 200 or 429': (r) => r.status === 200 || r.status === 429 });
}
