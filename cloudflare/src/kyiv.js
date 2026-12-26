// Kyiv calendar days, so daily limits and counts roll over at Kyiv midnight (the visitors' midnight).

const DAY_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv', year: 'numeric', month: '2-digit', day: '2-digit' });

/** YYYY-MM-DD of `now` in Kyiv. */
export function kyivDay(now = Date.now()) {
  return DAY_FORMAT.format(new Date(now));
}

/** Kyiv's UTC offset in minutes at `now` (120 in winter, 180 in summer). */
function offsetMinutes(now) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
    timeZone: 'Europe/Kyiv', hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric',
  }).formatToParts(new Date(now)).map((p) => [p.type, p.value]));
  const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute);
  return Math.round((asUtc - Math.floor(now / 60_000) * 60_000) / 60_000);
}

/** The ISO time (UTC) at which the Kyiv day containing `now` began (right on clock-change days too). */
export function kyivDayStart(now = Date.now()) {
  const midnight = Date.parse(`${kyivDay(now)}T00:00:00Z`);
  const guess = midnight - offsetMinutes(now) * 60_000;
  return new Date(midnight - offsetMinutes(guess) * 60_000).toISOString(); // the offset in force at midnight
}
