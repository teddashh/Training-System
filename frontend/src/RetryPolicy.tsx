import { countLabel, t } from './i18n';

type Policy = {
  effective_attempt_limit?: number;
  attempt_reset_minutes: number;
  retry_interval_minutes: number;
  style?: string;
  invitation_remaining?: number | null;
};

function duration(minutes: number) {
  const unit = minutes % 1440 === 0 ? 1440 : minutes % 60 === 0 ? 60 : 1;
  return countLabel(minutes / unit,
    unit === 1440 ? '{count} day' : unit === 60 ? '{count} hour' : '{count} minute',
    unit === 1440 ? '{count} days' : unit === 60 ? '{count} hours' : '{count} minutes');
}

export function retryPolicyText(value: Policy) {
  return [
    `${t(value.attempt_reset_minutes ? 'Attempts per round' : 'Attempts allowed')}: ${value.effective_attempt_limit}`,
    value.attempt_reset_minutes > 0 ? `${t('Renewal wait')}: ${duration(value.attempt_reset_minutes)}` : '',
    value.retry_interval_minutes > 0 ? `${t('Retry wait (minutes)')}: ${value.retry_interval_minutes}` : '',
  ].filter(Boolean).join(' · ');
}

export default function RetryPolicy({value, compact = false}: {value: Policy; compact?: boolean}) {
  const limit = value.effective_attempt_limit;
  return <div className={compact ? "quiz-retry-policy-compact" : "exam-policy-notice quiz-retry-policy"}>
    {limit && <p className={compact ? "muted" : "notice"}>{value.attempt_reset_minutes > 0
      ? countLabel(limit, 'After {count} failed attempt, you must wait {duration} before trying again.', 'After {count} failed attempts, you must wait {duration} before trying again.').replace('{duration}', duration(value.attempt_reset_minutes))
      : t('After all {count} attempts are used, contact the organizer for more attempts.', {count: limit})}</p>}
    {value.retry_interval_minutes > 0 && <p className="muted">{t(value.style === 'standard'
      ? 'Minimum interval between starts: {duration}' : 'Waiting period between submitted attempts: {duration}',
      {duration: duration(value.retry_interval_minutes)})}</p>}
    {value.invitation_remaining != null && <p className="muted">{t('The invitation has its own attempt limit and expiry. If it runs out, ask the organizer for a new link.')}</p>}
  </div>;
}
