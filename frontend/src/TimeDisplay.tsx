import {timeRows} from './datetime';
import {useLocale} from './i18n';

/** Spans are safe inside a paragraph, table cell, label, or compact status line. */
export default function TimeDisplay({start, end, venueZone}: {start: string; end?: string; venueZone?: string}) {
  const locale = useLocale();
  return <span className="time-zones">{' '}{timeRows(start, locale, end, venueZone).map(row =>
    <span className="time-zone-row" key={row.zone || "local"}>
      <span>{row.value}</span>{' '}
    </span>)}</span>;
}
