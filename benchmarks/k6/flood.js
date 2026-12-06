import { arrival, hit, num, randomKey } from './common.js';

export const options = {
  scenarios: {
    victims: { ...arrival(num('VICTIM_RATE', '2000')), exec: 'victim' },
    attacker: { ...arrival(num('ATTACK_RATE', '5000')), exec: 'attacker' },
  },
  thresholds: { 'http_req_duration{scenario:victims}': ['p(99)<100'], http_req_failed: ['rate<0.001'] },
};
export const victim = () => hit(randomKey('user'));
export const attacker = () => hit('attacker');
