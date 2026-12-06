import { arrival, hit, num, randomKey, thresholds } from './common.js';

export const options = { scenarios: { many_keys: arrival(num('RATE', '5000')) }, thresholds };
export default () => hit(randomKey('key'));
