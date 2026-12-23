/** Schedules use minute precision; evidence timestamps retain their existing format. */
export function browserTimeZone(): string | undefined {
  try { return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined; }
  catch { return undefined; }
}
export function validTimeZone(value?: string): string | undefined {
  if (!value) return undefined;
  try { new Intl.DateTimeFormat('en', {timeZone: value}); return value; }
  catch { return undefined; }
}

// A profile preference affects readouts and calendar membership. Editing still
// uses device-local datetime-local controls, with the device zone named explicitly.
let displayZone: string | undefined;
let dateParts: Intl.DateTimeFormat | undefined;
export function setDisplayTimeZone(value?: string) {
  const zone = validTimeZone(value);
  if (displayZone === zone) return;
  displayZone = zone;
  dateParts = zone ? new Intl.DateTimeFormat('en-US', {timeZone:zone,year:'numeric',month:'numeric',day:'numeric'}) : undefined;
}

export function calendarDay(instant: number) {
  if (dateParts) {
    const parts = Object.fromEntries(dateParts.formatToParts(instant).map(item => [item.type, item.value]));
    return new Date(Number(parts.year), Number(parts.month)-1, Number(parts.day));
  }
  const day = new Date(instant);
  return new Date(day.getFullYear(),day.getMonth(),day.getDate());
}

export function zonedDateTime(value: string, locale: string, timeZone?: string, weekday = false) {
  return new Intl.DateTimeFormat(locale, {timeZone, year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
    ...(weekday ? {weekday: 'short' as const} : {})}).format(new Date(value));
}

/** Short names use the event date, so winter CST/EST become CDT/EDT in summer. */
function abbreviation(value: string, timeZone?: string) {
  return new Intl.DateTimeFormat('en-US', {timeZone, timeZoneName: 'short'}).formatToParts(new Date(value))
    .find(part => part.type === 'timeZoneName')?.value || timeZone || 'UTC';
}

/** Venue first; add the device only when either endpoint has a different local date/time. */
export function timeRows(start: string, locale: string, end?: string, venueZone?: string, weekday = false) {
  const venue = validTimeZone(venueZone), device = displayZone || browserTimeZone();
  const zones = [venue || device];
  if (venue && [start, ...(end ? [end] : [])].some(value =>
    zonedDateTime(value, 'en-US', venue) !== zonedDateTime(value, 'en-US', device))) zones.push(device);
  return zones.map(zone => {
    let value = zonedDateTime(start, locale, zone, weekday);
    const startZone = abbreviation(start, zone), endZone = end ? abbreviation(end, zone) : startZone;
    if (end) {
      const day = new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit'});
      const sameDay = day.format(new Date(start)) === day.format(new Date(end));
      const finish = sameDay ? new Intl.DateTimeFormat(locale, {timeZone: zone, hour: 'numeric', minute: '2-digit'}).format(new Date(end)) : zonedDateTime(end, locale, zone, weekday);
      if (startZone !== endZone) value += ` (${startZone})`;
      value += ` – ${finish}`;
    }
    value += ` (${endZone})`;
    return {zone, value};
  });
}

export function formatDateTime(value: string, locale: string, {weekday = false, venueZone}: {zone?: boolean; weekday?: boolean; venueZone?: string} = {}) {
  return timeRows(value, locale, undefined, venueZone, weekday).map(row => row.value).join(' · ');
}
export function formatDate(value: string, locale: string, weekday = false) {
  return new Intl.DateTimeFormat(locale, {timeZone:displayZone, year: 'numeric', month: 'short', day: 'numeric', ...(weekday ? {weekday: 'short' as const} : {})}).format(new Date(value));
}
export function formatTimeRange(start: string, end: string, locale: string) {
  const a = new Date(start), b = new Date(end);
  const time = new Intl.DateTimeFormat(locale, {timeZone:displayZone, hour: 'numeric', minute: '2-digit'});
  const sameDay = +calendarDay(+a) === +calendarDay(+b);
  return `${time.format(a)} – ${sameDay ? '' : formatDate(end, locale) + ' '}${time.format(b)}`;
}
/** The reader's own time zone in words ("Central Time"), never an identifier such as America/Chicago. */
export function zoneName(locale: string, readout = false) {
  try {
    return new Intl.DateTimeFormat(locale, {timeZone:readout ? displayZone : undefined, timeZoneName: 'longGeneric'}).formatToParts(new Date())
      .find(part => part.type === 'timeZoneName')?.value || Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch { return Intl.DateTimeFormat().resolvedOptions().timeZone; }
}

export function toLocalDateTime(value: string) {
  const date = new Date(value), pad = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function localDateTimeToIso(value: string, original?: string | null) {
  return value ? original && toLocalDateTime(original) === value ? original : new Date(value).toISOString() : null;
}
