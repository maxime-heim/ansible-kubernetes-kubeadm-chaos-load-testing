// Smoke: 2 users for 1 minute. Checks that every journey answers before a real test.
import { browse, ownersForSetup, register, thresholds } from './journeys.js';
import { sleep } from 'k6';

export const options = {
  scenarios: {
    smoke: {
      executor: 'constant-vus',
      vus: 2,
      duration: __ENV.DURATION || '1m',
    },
  },
  // No error is expected without load
  thresholds: thresholds(1000, 0.01),
};

// Once, before the test: also checks the list of owners
export function setup() {
  return ownersForSetup();
}

// Both journeys at each iteration: they are all covered, even in a short run
export default function (data) {
  browse(data);
  register();
  sleep(1);
}
