// Load: the nominal load, in steps of VUS/3 users, each held for STEP (3 minutes).
// About 15 minutes with the defaults. The latency must hold at every step.
import { ownersForSetup, session, thresholds } from './journeys.js';

const VUS = parseInt(__ENV.VUS || '15', 10);
const STEP = __ENV.STEP || '3m';

export const options = {
  scenarios: {
    load: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '1m', target: Math.ceil(VUS / 3) },
        { duration: STEP, target: Math.ceil(VUS / 3) },
        { duration: '1m', target: Math.ceil((2 * VUS) / 3) },
        { duration: STEP, target: Math.ceil((2 * VUS) / 3) },
        { duration: '1m', target: VUS },
        { duration: STEP, target: VUS },
        { duration: '30s', target: 0 },
      ],
      gracefulRampDown: '30s',
    },
  },
  thresholds: thresholds(800, 0.01),
};

// Once, before the test: the owners known by every VU
export function setup() {
  return ownersForSetup();
}

export default function (data) {
  session(data);
}
