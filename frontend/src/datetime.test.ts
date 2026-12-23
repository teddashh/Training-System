import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatDate, formatDateTime, formatTimeRange, toLocalDateTime, localDateTimeToIso } from './datetime.ts';
test('schedule formats omit seconds in each supported locale and include a changed end date only once', () => {
  const start = '2026-11-12T09:30:57', same = '2026-11-12T11:15:59', next = '2026-11-13T11:15:59';
  for(const locale of ['en','zh-TW','es']) {
    assert.ok(!formatDateTime(start,locale).includes(':57'));
    assert.ok(!formatTimeRange(start,same,locale).includes(':59'));
    assert.ok(!formatTimeRange(start,same,locale).includes(formatDate(same,locale)));
    assert.ok(formatTimeRange(start,next,locale).includes(formatDate(next,locale)));
    assert.ok(formatDateTime(start,locale,{zone:true,weekday:true}));
  }
});

test('local editor values use the instant offset across both New York DST changes', () => {
  const old = process.env.TZ; process.env.TZ = 'America/New_York';
  try {
    for (const [instant, expected] of [
      ['2026-03-08T06:59:00Z', '2026-03-08T01:59'], ['2026-03-08T07:00:00Z', '2026-03-08T03:00'],
      ['2026-11-01T05:59:00Z', '2026-11-01T01:59'], ['2026-11-01T06:00:00Z', '2026-11-01T01:00'],
    ]) assert.equal(toLocalDateTime(instant), expected);
    assert.equal(localDateTimeToIso('2026-11-01T01:00', '2026-11-01T06:00:00Z'), '2026-11-01T06:00:00Z');
  } finally { if (old === undefined) delete process.env.TZ; else process.env.TZ = old; }
});

test('the same session follows the device zone in Central and Eastern time', async () => {
  const { browserTimeZone, zoneName } = await import('./datetime.ts');
  const previous = process.env.TZ;
  try {
    for (const [zone, name, expected] of [
      ['America/Chicago', 'Central Time', '9:00 AM – 12:30 PM'],
      ['America/New_York', 'Eastern Time', '10:00 AM – 1:30 PM'],
    ]) {
      process.env.TZ = zone;
      assert.equal(browserTimeZone(), zone);
      assert.equal(zoneName('en-US'), name);
      assert.equal(formatTimeRange('2026-12-07T15:00:00Z', '2026-12-07T18:30:00Z', 'en-US'), expected);
    }
  } finally { if (previous === undefined) delete process.env.TZ; else process.env.TZ = previous; }
});

test('venue first, conditional device row, aliases, seasons and date boundaries', async () => {
  const {timeRows} = await import('./datetime.ts');
  const old = process.env.TZ;
  try {
    for (const device of ['America/Chicago', 'America/Indiana/Knox', 'America/New_York', 'Asia/Taipei']) {
      process.env.TZ = device;
      const rows = timeRows('2026-12-07T14:00:00Z', 'en-US', '2026-12-07T17:30:00Z', 'America/Chicago');
      assert.equal(rows[0].value, 'Dec 7, 2026, 8:00 AM – 11:30 AM (CST)');
      assert.equal(rows.length, ['America/Chicago', 'America/Indiana/Knox'].includes(device) ? 1 : 2);
      if (device === 'America/New_York') assert.equal(rows[1].value, 'Dec 7, 2026, 9:00 AM – 12:30 PM (EST)');
      if (device === 'Asia/Taipei') assert.equal(rows[1].value, 'Dec 7, 2026, 10:00 PM – Dec 8, 2026, 1:30 AM (GMT+8)');
      assert.doesNotMatch(JSON.stringify(rows), /Venue time|System time|Central Time|Eastern Time/);
      assert.equal(timeRows('2026-12-07T14:00:00Z', 'en-US').length, 1);
      assert.equal(timeRows('2026-12-07T14:00:00Z', 'en-US', undefined, 'invalid/zone').length, 1);
    }
    process.env.TZ = 'America/New_York';
    const summer = timeRows('2026-07-07T14:00:00Z', 'en-US', undefined, 'America/Chicago');
    assert.deepEqual(summer.map(r => r.value), ['Jul 7, 2026, 9:00 AM (CDT)', 'Jul 7, 2026, 10:00 AM (EDT)']);
    const midnight = timeRows('2026-12-08T05:30:00Z', 'en-US', '2026-12-08T06:30:00Z', 'America/Chicago');
    assert.equal(midnight[0].value, 'Dec 7, 2026, 11:30 PM – Dec 8, 2026, 12:30 AM (CST)');
    assert.equal(midnight[1].value, 'Dec 8, 2026, 12:30 AM – 1:30 AM (EST)');
    process.env.TZ = 'America/Phoenix';
    assert.equal(timeRows('2026-01-07T14:00:00Z', 'en-US', undefined, 'America/Denver').length, 1);
    assert.equal(timeRows('2026-07-07T14:00:00Z', 'en-US', undefined, 'America/Denver').length, 2);
    // Same at the start, different at the end: retain the extra line and both offset labels.
    const transition = timeRows('2026-03-08T08:30:00Z', 'en-US', '2026-03-08T09:30:00Z', 'America/Denver');
    assert.equal(transition.length, 2);
    assert.equal(transition[0].value, 'Mar 8, 2026, 1:30 AM (MST) – 3:30 AM (MDT)');
  } finally {if (old === undefined) delete process.env.TZ; else process.env.TZ = old;}
});

test('a pinned display zone changes readouts while editor inputs retain device-local instants', async () => {
  const {setDisplayTimeZone,timeRows,calendarDay} = await import('./datetime.ts');
  const day = '2027-05-28T19:05:00Z';
  const local = toLocalDateTime(day);
  try {
    setDisplayTimeZone('Asia/Taipei');
    assert.equal(timeRows(day,'en-US')[0].zone,'Asia/Taipei');
    assert.deepEqual(timeRows(day,'en-US',undefined,'America/Denver').map(item=>item.zone),['America/Denver','Asia/Taipei']);
    assert.equal(calendarDay(+new Date(day)).getDate(),29);
    assert.equal(toLocalDateTime(day),local);
    setDisplayTimeZone('Invalid/Time');
    assert.notEqual(timeRows(day,'en-US')[0].zone,'Invalid/Time');
  } finally { setDisplayTimeZone(); }
});
