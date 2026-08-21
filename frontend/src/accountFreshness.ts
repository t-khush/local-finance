export type AccountFreshness = {
  ageInDays: number | null;
  label: string;
  stale: boolean;
};

const DAY_IN_MS = 24 * 60 * 60 * 1000;

function calendarDayTimestamp(value: Date): number {
  return Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
}

export function accountFreshness(
  asOfDate: string | null,
  now = new Date(),
): AccountFreshness {
  if (!asOfDate) {
    return { ageInDays: null, label: 'Not updated yet', stale: false };
  }

  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(asOfDate);
  if (!match) {
    return { ageInDays: null, label: 'Update date unavailable', stale: false };
  }

  const snapshotTimestamp = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const ageInDays = Math.max(0, Math.floor((calendarDayTimestamp(now) - snapshotTimestamp) / DAY_IN_MS));

  if (ageInDays === 0) {
    return { ageInDays, label: 'Last updated today', stale: false };
  }
  if (ageInDays < 7) {
    return {
      ageInDays,
      label: `Last updated ${ageInDays} day${ageInDays === 1 ? '' : 's'} ago`,
      stale: false,
    };
  }
  if (ageInDays < 30) {
    const weeks = Math.floor(ageInDays / 7);
    return {
      ageInDays,
      label: `Last updated ${weeks} week${weeks === 1 ? '' : 's'} ago`,
      stale: false,
    };
  }

  const months = Math.floor(ageInDays / 30);
  return {
    ageInDays,
    label: `Last updated ${months} month${months === 1 ? '' : 's'} ago`,
    stale: true,
  };
}
