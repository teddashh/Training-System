"""Owned launch context and per-launch SCORM time. Package values are untrusted."""
import re

from django.db.models import Sum
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .i18n import translate
from .models import ScormSession, ScormState
from .scorm_progress import progress_percent

_DURATION = re.compile(
    r'P(?=\d|T\d)(?:(\d{1,4})Y)?(?:(\d{1,6})M)?(?:(\d{1,7})D)?'
    r'(?:T(?=\d)(?:(\d{1,8})H)?(?:(\d{1,9})M)?(?:(\d{1,10})(?:\.(\d{1,2}))?S)?)?', re.ASCII,
)
_CLOCK = re.compile(r'(\d{2,4}):([0-5]\d):([0-5]\d)(?:\.(\d{1,2}))?', re.ASCII)
_CONTEXT = {
    'cmi._version', 'cmi.total_time', 'cmi.core.total_time', 'cmi.credit', 'cmi.mode',
    'cmi.core.credit', 'cmi.core.lesson_mode', 'cmi.learner_name', 'cmi.learner_id',
    'cmi.core.student_name', 'cmi.core.student_id', 'cmi.entry', 'cmi.core.entry',
    'cmi.scaled_passing_score', 'cmi.completion_threshold', 'cmi.launch_data',
    'cmi.time_limit_action', 'cmi.max_time_allowed', 'cmi.comments_from_lms',
}
_RESULTS = (
    'cmi.score.', 'cmi.core.score.', 'cmi.core.lesson_status', 'cmi.completion_status',
    'cmi.success_status', 'cmi.progress_measure', 'cmi.interactions.', 'cmi.objectives.',
    'cmi.comments_from_learner.', 'cmi.comments', 'cmi.core.lesson_location', 'cmi.location',
)


def _saved(cmi):
    return {
        k: v for k, v in cmi.items() if k not in _CONTEXT
        and not k.startswith(('cmi.student_data.', 'cmi.comments_from_lms.'))
    }


def duration(value, modern):
    match = (_DURATION if modern else _CLOCK).fullmatch(value)
    if not match:
        raise ValidationError(translate('Invalid SCORM data format.'))
    *parts, fraction = match.groups()
    # SCORM's average Gregorian year and month are 365.25 and 30.4375 days.
    units = (31557600, 2629800, 86400, 3600, 60, 1) if modern else (3600, 60, 1)
    seconds = sum(int(part or 0) * unit for part, unit in zip(parts, units, strict=True))
    return seconds * 100 + int((fraction or '').ljust(2, '0'))


def _times(total):
    seconds, fraction = divmod(total, 100)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    legacy = f'{hours:04}:{minutes:02}:{seconds:02}.{fraction:02}'
    units = (f'{hours}H' if hours else '') + (f'{minutes}M' if minutes else '')
    if seconds or fraction or not units:
        units += f'{seconds}.{fraction:02}S' if fraction else f'{seconds}S'
    return {'cmi.core.total_time': legacy, 'cmi.total_time': 'PT' + units}


def measure(value, lower, upper):
    if re.fullmatch(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)', value):
        number = float(value)
        if lower <= number <= upper:
            return number
    raise ValidationError(translate('Invalid SCORM data format.'))


def _evaluate(cmi, policy):
    # Evaluate against the package, never against read-only values supplied by the browser.
    for threshold, source, status, low, high in [
        ('cmi.completion_threshold', 'cmi.progress_measure', 'cmi.completion_status', 0, 1),
        ('cmi.scaled_passing_score', 'cmi.score.scaled', 'cmi.success_status', -1, 1),
        ('cmi.student_data.mastery_score', 'cmi.core.score.raw', 'cmi.core.lesson_status', 0, 100),
    ]:
        if threshold not in policy or source not in cmi:
            continue
        met = measure(cmi[source], low, high) >= measure(policy[threshold], low, high)
        if status == 'cmi.completion_status':
            cmi[status] = 'completed' if met else 'incomplete'
            cmi.pop('cmi.core.lesson_status', None)
        else:
            cmi[status] = 'passed' if met else 'failed'
            if status == 'cmi.core.lesson_status':
                cmi.pop('cmi.completion_status', None)


def time_budget(package, learner, *, activity='', policy=None):
    # Discarding changes on a timed SCO must not refill its clock. Bounded
    # attempts start a fresh clock only after the server charges the retry.
    launch = package.manifest.get('launch', {}) if policy is None else policy
    modern = package.version != '1.2'
    limit = launch.get('cmi.max_time_allowed' if modern else 'cmi.student_data.max_time_allowed')
    if not limit:
        return None, 0
    maximum = duration(limit, modern)
    if not maximum:
        return None, 0
    previous = ScormSession.objects.filter(
        package=package, user=learner, activity=activity,
    ).order_by('-pk').first()
    used = 0
    if not previous:
        return maximum * 10, 0
    # A reload can arrive before Initialize, or between two background
    # commits. Only an explicit suspend pauses a still-open lesson clock.
    running = previous.saved_at is None or previous.results.get('_running', False)
    reason = previous.results.get('cmi.exit' if modern else 'cmi.core.exit')
    if '_ended' in previous.results:
        carry = '_attempts' not in previous.results
        running = False
    else:
        carry = running or reason == 'suspend' or '_attempts' in previous.results
    if carry:
        # Each score snapshot replaces the current launch; never sum retries.
        end = timezone.now() if running else previous.saved_at
        elapsed = int((end - previous.started_at).total_seconds() * 100)
        used = previous.results.get('_before_cs', 0) + max(elapsed, previous.centiseconds)
    return max(0, maximum - used) * 10, used


def save_session(session, incoming, sequence, policy, *, delivery=None, terminated=True):
    """Each commit replaces this launch's duration, never adds a retried payload."""
    cmi = _saved(incoming)
    _evaluate(cmi, policy)
    # Only explicitly declared delivery controls opt a package into inference.
    # Preserve content reports, measured grades and unfinished attempts.
    if delivery and cmi.get('cmi.exit', '') in ('', 'normal'):
        for flag, field, threshold, result in (
            ('infer_completion', 'cmi.completion_status', 'cmi.completion_threshold', 'completed'),
            ('infer_success', 'cmi.success_status', 'cmi.scaled_passing_score', 'passed'),
        ):
            if delivery[flag] and threshold not in policy and cmi.get(field, 'unknown') == 'unknown':
                cmi[field] = result
    for field, modern in [('cmi.core.session_time', False), ('cmi.session_time', True)]:
        if field in cmi:
            session.centiseconds = duration(cmi[field], modern)
    results = {k: v for k, v in cmi.items() if k.startswith(_RESULTS) or k in ('cmi.exit', 'cmi.core.exit')}
    for field in ('_before_cs', '_attempts', '_history'):
        if field in session.results:
            results[field] = session.results[field]
    if not terminated and ('cmi.max_time_allowed' in policy or 'cmi.student_data.max_time_allowed' in policy):
        results['_running'] = True
    session.results = results
    session.saved_at = timezone.now()
    session.sequence = sequence
    session.save(update_fields=['sequence', 'centiseconds', 'results', 'saved_at'])
    state, _ = ScormState.objects.select_for_update().get_or_create(
        user_id=session.user_id, package_id=session.package_id, activity=session.activity,
    )
    state.cmi = cmi
    if session.activity:
        legacy = cmi.get('cmi.core.lesson_status')
        completed = legacy in ('completed', 'passed') or cmi.get('cmi.completion_status') == 'completed'
        amount = 100 if completed else min(99, progress_percent(cmi) or 0)
        passed = legacy == 'passed' or cmi.get('cmi.success_status') == 'passed'
        if '_attempts' in results:
            state.progress = amount
            state.satisfied = passed
        else:
            state.progress = max(state.progress, amount)
            state.satisfied = state.satisfied or passed
    state.save(update_fields=['cmi', 'progress', 'satisfied', 'updated_at'])
    return cmi


def launch_context(package, learner, language, *, activity='', policy=None):
    state = ScormState.objects.filter(package=package, user=learner, activity=activity).first()
    cmi = _saved(state.cmi) if state else {}
    launch = package.manifest.get('launch', {}) if policy is None else policy
    # Only opted-in standalone practice packages start over after a normal completion.
    # Keep the original session report and learner settings. Suspended work still resumes.
    retry = (not activity and package.version == '2004'
             and launch.get('cmi.launch_data') == 'training:retry-on-completion'
             and cmi.get('cmi.exit') == 'normal' and cmi.get('cmi.completion_status') == 'completed')
    if retry:
        cmi = {key: value for key, value in cmi.items() if key.startswith('cmi.learner_preference.')}
    total = ScormSession.objects.filter(user=learner, package=package, activity=activity).aggregate(
        value=Sum('centiseconds', default=0),
    )['value']
    cmi.update(_times(total))
    previous_exit = cmi.pop('cmi.exit', None) or cmi.pop('cmi.core.exit', None)
    cmi.pop('cmi.core.exit', None)
    cmi.pop('cmi.core.session_time', None)
    cmi.pop('cmi.session_time', None)
    entry = 'ab-initio' if retry or not state or (activity and not state.cmi) else ('resume' if previous_exit == 'suspend' else '')
    learner_name = learner.display_name or learner.get_full_name() or learner.username
    cmi.update({
        'cmi.core.student_id': str(learner.pk),
        'cmi.learner_id': str(learner.pk),
        'cmi.core.student_name': learner_name,
        'cmi.learner_name': learner_name,
        'cmi.core.entry': entry,
        'cmi.entry': entry,
        'cmi.launch_data': '',
        'cmi.comments_from_lms': state.feedback if state else '',
        **launch,
    })
    if state and state.feedback:
        cmi['cmi.comments_from_lms.0.comment'] = state.feedback
        if state.feedback_at:
            cmi['cmi.comments_from_lms.0.timestamp'] = state.feedback_at.isoformat(timespec='seconds')
    cmi.setdefault('cmi.student_preference.language', language)
    cmi.setdefault('cmi.learner_preference.language', language)
    return cmi
