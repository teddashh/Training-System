import {useRef} from 'react';
import {ChevronLeft, ChevronRight} from 'lucide-react';
import {toLocalDateTime, zoneName} from './datetime';
import {t, useLocale} from './i18n';
import {moveDate, type CalendarView, type calendarPeriod} from './trainingCalendar';
import './trainingCalendar.css';

const dateKey = (day: Date) => toLocalDateTime(day.toISOString()).slice(0, 10);

export default function CalendarControls({date,today,days,view,weekStart,shift,countText}:{
  date:Date; today:Date; days:ReturnType<typeof calendarPeriod>['days']; view:CalendarView; weekStart:number;
  shift:(day:Date, mode?:CalendarView)=>void; countText:(count:number)=>string;
}) {
  const locale = useLocale();
  const dayButton = useRef<HTMLButtonElement>(null);
  const first = days[0], last = days[days.length - 1];
  const weekday = new Intl.DateTimeFormat(locale, { weekday: 'short' });
  const full = new Intl.DateTimeFormat(locale, { dateStyle: 'full' });
  const range = new Intl.DateTimeFormat(locale, { year: 'numeric', month: 'long', ...(view === 'month' ? {} : { day: 'numeric' }) });
  const title = range.formatRange(first.date, last.date);
  const previous = moveDate(date, view, -1), next = moveDate(date, view, 1);
  return <>
    <div className="calendar-tools">
      <div className="tabs">
        {(['month', 'week', 'day'] as const).map(mode => <button key={mode} type="button" ref={mode === 'day' ? dayButton : undefined}
          className={view === mode ? 'active' : ''} aria-pressed={view === mode}
          onClick={() => shift(date, mode)}>{t({month: 'Month', week: 'Week', day: 'Day'}[mode])}</button>)}
      </div>
      <div className="calendar-jump">
        <button type="button" className="btn" onClick={() => shift(today)}>{t('Today')}</button>
        <input type="date" aria-label={t('Date')} min="1000-01-01" max="9999-12-31" value={dateKey(date)}
          onChange={event => {
            const { value, validity } = event.currentTarget;
            if (value && validity.valid) shift(new Date(value + 'T00:00:00'), 'day');
          }}/>
      </div>
    </div>
    <div className="calendar-period">
      <button type="button" className="icon-btn" aria-label={t('Previous')} disabled={previous.getFullYear() < 1000} onClick={() => shift(previous)}>
        <ChevronLeft size={20}/>
      </button>
      <div aria-live="polite"><h3>{title}</h3><span className="muted">{zoneName(locale,true)}</span></div>
      <button type="button" className="icon-btn" aria-label={t('Next')} disabled={next.getFullYear() > 9999} onClick={() => shift(next)}>
        <ChevronRight size={20}/>
      </button>
    </div>
    {view !== 'day' && <div className="calendar-grid">
      {Array.from({length: 7}, (_, i) => <span key={i}>{weekday.format(moveDate(first.date, 'day', i + weekStart - first.date.getDay()))}</span>)}
      {days.map(({date: day, start, end, count}, i) => <button key={start} type="button"
        className="calendar-day" data-date={dateKey(day)} aria-current={start <= +today && +today < end ? 'date' : undefined}
        style={i === 0 ? {gridColumnStart: (day.getDay() - weekStart + 7) % 7 + 1} : undefined}
        aria-label={full.format(day) + ', ' + countText(count)}
        onClick={() => { shift(day, 'day'); dayButton.current?.focus(); }}>
        <span>{day.getDate()}</span>
        {count > 0 && <strong>{count}</strong>}
      </button>)}
    </div>}
  </>;
}
