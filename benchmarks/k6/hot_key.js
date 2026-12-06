import { arrival, hit, num, thresholds } from './common.js';

export const options = { scenarios: { hot_key: arrival(num('RATE', '5000')) }, thresholds };
export default () => hit('hot-key');
