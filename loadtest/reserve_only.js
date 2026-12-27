// Hot-row check: every request reserves the same product at the same store.
// docker run --rm -i -e BASE_URL=http://host.docker.internal:8080 grafana/k6 run - < loadtest/reserve_only.js
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';
import exec from 'k6/execution';

const BASE = __ENV.BASE_URL || 'http://localhost:8080';
const STOCK = Number(__ENV.STOCK || 2500);
const ITERATIONS = Number(__ENV.ITERATIONS || 20000);
const reserved = new Counter('reserved');
const soldOut = new Counter('sold_out');
const failed = new Counter('failed');

export const options = {
  scenarios: {
    hammer: { executor: 'shared-iterations', vus: Number(__ENV.VUS || 200), iterations: ITERATIONS },
  },
  thresholds: { reserved: [`count<=${STOCK}`], failed: ['count==0'] },
};

export function setup() {
  const body = JSON.stringify({ store_id: 'load', product_id: 'hot', stock: STOCK, users: 100 });
  const res = http.post(`${BASE}/api/eval/setup`, body, {
    headers: { 'Content-Type': 'application/json' },
  });
  check(res, { seeded: (r) => r.status === 200 });
  return { tokens: res.json('users').map((u) => u.token) };
}

export default function (data) {
  const token = data.tokens[exec.scenario.iterationInTest % data.tokens.length];
  const res = http.post(
    `${BASE}/api/cart/reserve`,
    JSON.stringify({ store_id: 'load', product_id: 'hot', qty: 1 }),
    {
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
      responseCallback: http.expectedStatuses(200, 409),
    },
  );
  if (res.status === 200) reserved.add(1);
  else if (res.status === 409) soldOut.add(1);
  else failed.add(1);
}
