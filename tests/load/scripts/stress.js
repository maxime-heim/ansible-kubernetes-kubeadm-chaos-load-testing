// Stress: the arrival rate grows until PetClinic degrades, from 5 to MAX_RATE (60)
// sessions per second over 10 minutes. Unlike VUs, an arrival rate does not slow down
// when the responses do: the latency and the dropped iterations show the saturation.
// The thresholds are expected to fail at the top: the point is to find where.
import { ownersForSetup, session, thresholds } from './journeys.js';

const MAX_RATE = parseInt(__ENV.MAX_RATE || '60', 10);

export const options = {
  scenarios: {
    stress: {
      executor: 'ramping-arrival-rate',
      startRate: 5,
      timeUnit: '1s',
      preAllocatedVUs: 20,
      maxVUs: 300,
      stages: [
        { duration: '2m', target: Math.ceil(MAX_RATE / 4) },
        { duration: '2m', target: Math.ceil(MAX_RATE / 2) },
        { duration: '2m', target: Math.ceil((3 * MAX_RATE) / 4) },
        { duration: '2m', target: MAX_RATE },
        { duration: '2m', target: MAX_RATE },
      ],
    },
  },
  thresholds: Object.assign(thresholds(2000, 0.05), {
    // Sessions that k6 could not start: the VUs were all waiting for answers
    dropped_iterations: ['count<100'],
  }),
};

// Once, before the test: the owners known by every VU
export function setup() {
  return ownersForSetup();
}

export default function (data) {
  session(data);
}
