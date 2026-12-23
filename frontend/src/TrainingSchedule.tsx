import { CalendarDays, ChevronLeft, ChevronRight, MapPin } from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import type { Course } from './types';
import { Badge, Modal } from './ui';
import { SessionEditor, SessionEnrollment, sessionLabel } from './CourseSessions';
import TimeDisplay from './TimeDisplay';
import { calendarDay, toLocalDateTime, zoneName } from './datetime';
import { courseNow } from './sessionBoundary';
import { countLabel, t, useLocale } from './i18n';
import { calendarEvents, calendarPeriod, moveDate, type CalendarView, type ScheduleScope } from './trainingCalendar';
import './trainingCalendar.css';

type Props = { courses: Course[]; scope: ScheduleScope; onSaved: () => void; go: (path: string) => void };
const dateKey = (day: Date) => toLocalDateTime(day.toISOString()).slice(0, 10);
const sessionCount = (count: number) => countLabel(count, '{count} session', '{count} sessions');

export default function TrainingCalendar(props: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn" onClick={() => setOpen(true)}>
      <CalendarDays size={17} aria-hidden="true"/>{t('Training calendar')}
    </button>
    {open && <Schedule {...props} close={() => setOpen(false)}/>}
  </>;
}

function Schedule({ courses, scope, onSaved, go, close }: Props & { close: () => void }) {
  const locale = useLocale();
  const events = useMemo(() => calendarEvents(courses, scope), [courses, scope]);
  const now = courses.length ? courseNow(courses[0]) : Date.now();
  const today = calendarDay(now);
  const [date, setDate] = useState(() => {
    const next = events.find(event => event.end > now);
    return calendarDay(next ? Math.max(now, next.start) : events.at(-1)?.start ?? now);
  });
  const [view, setView] = useState<CalendarView>('month');
  const dayButton = useRef<HTMLButtonElement>(null);
  const [selected, setSelected] = useState<number>();
  const selectedEvent = events.find(event => event.session.id === selected);
  const [limit, setLimit] = useState(20);
  const weekStart = locale === 'es' ? 1 : 0;
  const { days, events: visible } = calendarPeriod(events, date, view, weekStart, calendarDay);
  const first = days[0], last = days[days.length - 1];
  const weekday = new Intl.DateTimeFormat(locale, { weekday: 'short' });
  const full = new Intl.DateTimeFormat(locale, { dateStyle: 'full' });
  const range = new Intl.DateTimeFormat(locale, { year: 'numeric', month: 'long', ...(view === 'month' ? {} : { day: 'numeric' }) });
  const title = range.formatRange(first.date, last.date);
  const previous = moveDate(date, view, -1), next = moveDate(date, view, 1);
  const shift = (day: Date, mode = view) => {
    setDate(day);
    setView(mode);
    setLimit(20);
  };

  return <Modal title={t('Training calendar')} onClose={close} wide className="training-calendar">
    <div className="calendar-body">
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
          aria-label={full.format(day) + ', ' + sessionCount(count)}
          onClick={() => { shift(day, 'day'); dayButton.current?.focus(); }}>
          <span>{day.getDate()}</span>
          {count > 0 && <strong>{count}</strong>}
        </button>)}
      </div>}
      <h3 className="calendar-summary" role="status">{visible.length ? sessionCount(visible.length) : t('No sessions in this period.')}</h3>
      {visible.slice(0, limit).map(({course, session, own}) => <article key={session.id} className="calendar-event">
        <div>
          <h4>{course.title}</h4>
          {session.title !== course.title && <p>{session.title}</p>}
          <TimeDisplay start={session.starts_at} end={session.ends_at} venueZone={session.time_zone}/>
          {session.location && <p className="session-location"><MapPin size={15} aria-hidden="true"/>{session.location}</p>}
        </div>
        <div className="calendar-action">
          {!course.published && <Badge tone="amber">{t('Draft')}</Badge>}
          <Badge tone={session.cancelled ? 'amber' : 'neutral'}>
            {own && !session.cancelled && scope !== 'manage'
              ? t(course.enrollment?.status === 'pending' ? 'Pending approval' : 'Registered') : sessionLabel(session.state)}
          </Badge>
          <button type="button" className="btn" onClick={() => setSelected(session.id)}>
            {t(scope === 'manage' ? 'Edit session' : 'View sessions')}
          </button>
        </div>
      </article>)}
      {visible.length > limit && <button className="btn" type="button" onClick={() => setLimit(limit + 20)}>{t('Show more sessions')}</button>}
    </div>
    {selectedEvent && (scope === 'manage'
      ? <SessionEditor course={selectedEvent.course} session={selectedEvent.session} onSaved={onSaved} onClose={() => setSelected(undefined)}/>
      : <SessionEnrollment course={selectedEvent.course} initialSessionId={selectedEvent.session.id}
          onClose={() => setSelected(undefined)} onSaved={onSaved}
          onReady={course => { close(); go('/courses?course=' + course.id + '&action=learn&from=my-training'); }}/>)}
  </Modal>;
}
