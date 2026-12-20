import http from 'k6/http';
import { check } from 'k6';

export const options = {
  scenarios: {
    read: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE),
      timeUnit: '1s',
      duration: __ENV.DURATION,
      preAllocatedVUs: 20,
      maxVUs: 50,
    },
  },
  thresholds: { dropped_iterations: ['count==0'] },
};

export default function () {
  const result = http.get('http://app:8080/data', {timeout: '3s'});
  check(result, {'read succeeded': r => r.status === 200});
}
