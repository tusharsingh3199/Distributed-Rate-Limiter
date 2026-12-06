import { hit, num, randomKey, thresholds } from './common.js';

const peak = num('RATE', '20000');
const stages = [{ target: Math.floor(peak / 10), duration: '30s' }, { target: peak, duration: '10s' }, { target: peak, duration: '30s' }, { target: Math.floor(peak / 10), duration: '20s' }];
export const options = {
  scenarios: { spike: { executor: 'ramping-arrival-rate', startRate: 100, timeUnit: '1s', preAllocatedVUs: num('VUS', '1000'), maxVUs: num('MAX_VUS', '10000'), stages } },
  thresholds,
};
export default () => hit(randomKey('key'));
