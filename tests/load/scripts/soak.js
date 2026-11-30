// Soak: a moderate constant load for a long time (DURATION, 30 minutes by default), to
// see what only time shows: memory of the JVMs, growth of the database, connection pools.
// Also the steady load of the chaos demo ("make demo"), with a shorter DURATION.
import { ownersForSetup, session, thresholds } from './journeys.js';

export const options = {
  scenarios: {
    soak: {
      executor: 'constant-arrival-rate',
      rate: parseInt(__ENV.RATE || '5', 10),
      timeUnit: '1s',
      duration: __ENV.DURATION || '30m',
      preAllocatedVUs: 20,
      maxVUs: 100,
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
