import { describe, expect, it } from 'vitest';

import { accountFreshness } from './accountFreshness';

const now = new Date(2026, 7, 20, 12);

describe('accountFreshness', () => {
  it('uses natural day and week labels for recent updates', () => {
    expect(accountFreshness('2026-08-20', now)).toMatchObject({
      label: 'Last updated today',
      stale: false,
    });
    expect(accountFreshness('2026-08-19', now).label).toBe('Last updated 1 day ago');
    expect(accountFreshness('2026-08-06', now).label).toBe('Last updated 2 weeks ago');
  });

  it('marks an account stale at the 30-day boundary', () => {
    expect(accountFreshness('2026-07-22', now).stale).toBe(false);
    expect(accountFreshness('2026-07-21', now)).toMatchObject({
      ageInDays: 30,
      label: 'Last updated 1 month ago',
      stale: true,
    });
  });

  it('handles missing and future snapshot dates safely', () => {
    expect(accountFreshness(null, now)).toEqual({
      ageInDays: null,
      label: 'Not updated yet',
      stale: false,
    });
    expect(accountFreshness('2026-08-21', now).label).toBe('Last updated today');
  });
});
