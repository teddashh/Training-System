"""Compile a bounded, deterministic activity order and enforce it at each launch."""

import re
from itertools import pairwise
from secrets import SystemRandom

from django.db.models.fields.json import KeyTextTransform
from rest_framework.exceptions import PermissionDenied, ValidationError

from .i18n import translate
from .models import ScormRun, ScormState
from .scorm_rollup import leaf_outcome, post_action, rollup


def invalid_sequence():
    raise ValidationError(translate('The SCORM activity order or sequencing rules are unsupported.'))


def tag(node):
    return node.tag.rsplit('}', 1)[-1].lower()


def child(node, name):
    if node is not None:
        return next((e for e in node if tag(e) == name), None)
    return None


def text(node):
    return ''.join(node.itertext()).strip() if node is not None else ''


def _flag(node, key, default):
    value = node.get(key) if node is not None else None
    if value is None:
        return default
    if value not in ('true', 'false', '0', '1'):
        invalid_sequence()
    return value in ('true', '1')


def _barriers(sequence, identifier, writers):
    """Resolve local satisfied-status reads to a preceding global objective writer."""
    objectives = child(sequence, 'objectives')
    reads = {}
    publishes = set()
    if objectives is not None:
        for objective in objectives:
            local = objective.get('objectiveID')
            for link in objective:
                if tag(link) != 'mapinfo':
                    continue
                target = link.get('targetObjectiveID')
                if not target or _flag(link, 'writeNormalizedMeasure', False):
                    invalid_sequence()
                if _flag(link, 'writeSatisfiedStatus', False):
                    if tag(objective) != 'primaryobjective' or target in writers:
                        invalid_sequence()
                    publishes.add(target)
                if local and _flag(link, 'readSatisfiedStatus', True) and target in writers:
                    if local in reads:
                        invalid_sequence()
                    reads[local] = writers[target]

    required = []
    rules = child(sequence, 'sequencingrules')
    if rules is not None:
        for rule in rules:
            if tag(rule) == 'postconditionrule':
                continue
            action = child(rule, 'ruleaction')
            conditions = child(rule, 'ruleconditions')
            if (tag(rule) != 'preconditionrule' or len(rule) != 2 or action is None or action.get('action') != 'disabled'
                    or conditions is None or not len(conditions)
                    or (len(conditions) > 1 and conditions.get('conditionCombination') != 'any')):
                invalid_sequence()
            for condition in conditions:
                source = reads.get(condition.get('referencedObjective'))
                if (not source or tag(condition) != 'rulecondition'
                        or condition.get('operator') != 'not' or condition.get('condition') != 'satisfied'):
                    invalid_sequence()
                required.append(source)
    writers.update(dict.fromkeys(publishes, identifier))
    return required


def _fraction(value, *, signed=False):
    if not re.fullmatch(r'[+-]?(?:\d{1,2}\.?\d{0,7}|\.\d{1,7})', value, re.ASCII):
        invalid_sequence()
    if not (-1 if signed else 0) <= float(value) <= 1:
        invalid_sequence()
    return value


def _post_rules(sequence):
    rules = child(sequence, 'sequencingrules')
    if rules is None:
        return []
    primary = child(child(sequence, 'objectives'), 'primaryobjective')
    local = primary.get('objectiveID') if primary is not None else None
    result = []
    for rule in rules:
        if tag(rule) != 'postconditionrule':
            continue
        conditions = child(rule, 'ruleconditions')
        target = child(rule, 'ruleaction')
        if (len(rule) != 2 or conditions is None or target is None or len(target) or set(target.attrib) != {'action'}
                or set(conditions.attrib) - {'conditionCombination'} or not 1 <= len(conditions) <= 16
                or len(result) >= 16):
            invalid_sequence()
        combine = conditions.get('conditionCombination', 'all')
        action = target.get('action')
        if combine not in ('all', 'any') or action not in ('retry', 'previous', 'continue'):
            invalid_sequence()
        tests = []
        for element in conditions:
            name = element.get('condition')
            operator = element.get('operator', 'noOp')
            if (tag(element) != 'rulecondition' or len(element) or operator not in ('noOp', 'not')
                    or element.get('referencedObjective') not in (None, local)
                    or set(element.attrib) - {'condition', 'operator', 'referencedObjective', 'measureThreshold'}):
                invalid_sequence()
            threshold = None
            if name in ('objectiveMeasureLessThan', 'objectiveMeasureGreaterThan'):
                threshold = _fraction(element.get('measureThreshold', ''), signed=True)
            elif ('measureThreshold' in element.attrib or name not in ('satisfied', 'completed', 'always')
                  or (name == 'always' and (action != 'continue' or operator == 'not'))):
                invalid_sequence()
            tests.append([name, operator == 'not', threshold])
        result.append({'action': action, 'combine': combine, 'tests': tests})
    return result


def _check_post_rules(lessons, variable):
    for index, item in enumerate(lessons):
        for rule in item.get('post', []):
            if (not item['flow'] or item['id'] in variable
                    or rule['action'] == 'continue' and index + 1 == len(lessons)):
                invalid_sequence()
            if rule['action'] == 'previous':
                previous = lessons[index - 1]
                if (not index or item['forward_only'] or previous['forward_only'] or not previous['flow']
                        or previous['id'] in variable or previous.get('post') or previous['requires_pass']
                        or previous['requires_completion']):
                    invalid_sequence()


def _rollup_rule(node):
    conditions, action = child(node, 'rollupconditions'), child(node, 'rollupaction')
    if (tag(node) != 'rolluprule' or len(node) != 2 or action is None or conditions is None
            or not 1 <= len(conditions) <= 16 or set(action.attrib) != {'action'} or len(action)
            or set(conditions.attrib) - {'conditionCombination'}):
        invalid_sequence()
    target = action.get('action')
    combine = conditions.get('conditionCombination', 'any')
    mode = node.get('childActivitySet', 'all')
    if (target not in ('completed', 'incomplete', 'satisfied', 'notSatisfied') or combine not in ('any', 'all')
            or mode not in ('all', 'any', 'none', 'atLeastCount', 'atLeastPercent')):
        invalid_sequence()
    minimum = None
    attrs = {'childActivitySet'}
    if mode == 'atLeastCount':
        attrs.add('minimumCount')
        value = node.get('minimumCount', '')
        if not re.fullmatch('[0-9]{1,3}', value) or int(value) < 1:
            invalid_sequence()
        minimum = int(value)
    if mode == 'atLeastPercent':
        attrs.add('minimumPercent')
        minimum = _fraction(node.get('minimumPercent', ''))
        if float(minimum) <= 0:
            invalid_sequence()
    if set(node.attrib) - attrs:
        invalid_sequence()
    tests = []
    for entry in conditions:
        test = entry.get('condition')
        op = entry.get('operator', 'noOp')
        if (tag(entry) != 'rollupcondition' or len(entry) or set(entry.attrib) - {'condition', 'operator'}
                or op not in ('noOp', 'not') or test not in (
                    'satisfied', 'completed', 'objectiveStatusKnown', 'activityProgressKnown', 'attempted', 'objectiveMeasureKnown',
                )):
            invalid_sequence()
        tests.append([test, op == 'not'])
    return {'action': target, 'set': mode, 'minimum': minimum, 'combine': combine, 'tests': tests}


def _rollup(sequence, cluster):
    node = child(sequence, 'rolluprules')
    objectives = child(sequence, 'objectives') if cluster else None
    if node is None and objectives is None:
        return None
    config = {}
    if node is not None:
        attrs = {'rollupProgressCompletion', 'rollupObjectiveSatisfied', 'objectiveMeasureWeight'}
        if (set(node.attrib) - attrs or len(node) > 32 or (not cluster and (len(node) or not node.attrib))):
            invalid_sequence()
        config.update(completion=_flag(node, 'rollupProgressCompletion', True),
                      objective=_flag(node, 'rollupObjectiveSatisfied', True),
                      weight=_fraction(node.get('objectiveMeasureWeight', '1')),
                      rules=[_rollup_rule(rule) for rule in node])
    if objectives is not None:
        primary = child(objectives, 'primaryobjective')
        minimum = child(primary, 'minnormalizedmeasure')
        if (len(objectives) != 1 or primary is None or len(primary) != int(minimum is not None)
                or not _flag(primary, 'satisfiedByMeasure', False)
                or set(primary.attrib) - {'objectiveID', 'satisfiedByMeasure'}
                or any(rule['action'] in ('satisfied', 'notSatisfied') for rule in config.get('rules', []))):
            invalid_sequence()
        config['threshold'] = _fraction(text(minimum) or '1', signed=True)
    return config


def _check_participation(clusters, lessons):
    nodes = {node['id']: node for node in [*clusters, *lessons]}
    for group in clusters:
        children = [nodes[key].get('rollup', {}) for key in group['members']]
        draw = group.get('selection', {}).get('count', len(children))
        for dimension in ('completion', 'objective'):
            minimum = draw - sum(not item.get(dimension, True) for item in children)
            if (dimension == 'completion' and minimum <= 0
                    and (group is clusters[0] or group.get('rollup', {}).get('completion', True))):
                invalid_sequence()
            for rule in group.get('rollup', {}).get('rules', []):
                target = 'completion' if rule['action'] in ('completed', 'incomplete') else 'objective'
                if target == dimension and (minimum <= 0 or rule['set'] == 'atLeastCount' and rule['minimum'] > minimum):
                    invalid_sequence()


def _selection(node, size):
    if node is None:
        return None
    keys = {'selectionTiming', 'randomizationTiming', 'reorderChildren', 'selectCount'}
    if len(node) or set(node.attrib) - keys:
        invalid_sequence()
    selection = node.get('selectionTiming', 'never')
    shuffle = node.get('randomizationTiming', 'never')
    reorder = _flag(node, 'reorderChildren', False)
    timings = {'never', 'once', 'onEachNewAttempt'}
    count = node.get('selectCount')
    if (selection not in timings or shuffle not in timings
            or (selection != 'never') != (count is not None)
            or (shuffle != 'never') != reorder):
        invalid_sequence()
    if count is not None and (not re.fullmatch('[0-9]{1,3}', count) or not 1 <= int(count) <= size):
        invalid_sequence()
    return {'count': int(count or size), 'shuffle': reorder}


def _draw(groups):
    """Select before reordering. Retrying a leaf never starts a new cluster attempt."""
    rng = SystemRandom()
    by_id = {group['id']: group for group in groups}

    def visit(key):
        if key not in by_id:
            return [key]
        group = by_id[key]
        members = group['members']
        selection = group.get('selection')
        if selection:
            indexes = rng.sample(range(len(members)), selection['count'])
            if not selection['shuffle']:
                indexes.sort()
            members = [members[i] for i in indexes]
        return [leaf for item in members for leaf in visit(item)]

    return visit(groups[0]['id'])


def _valid_draw(clusters, ids, entries):
    """A persisted draw must describe contiguous, complete selected branches."""
    if (not isinstance(ids, list) or not 0 < len(ids) <= len(entries)
            or any(not isinstance(key, str) or key not in entries for key in ids) or len(set(ids)) != len(ids)):
        return False
    # Each selected child occupies an interval in the stored leaf order.
    spans = {key: (i, i) for i, key in enumerate(ids)}
    for group in reversed(clusters):
        members = group['members']
        chosen = [spans[key] for key in members if key in spans]
        if not chosen:
            continue
        config = group.get('selection', {})
        if len(chosen) != config.get('count', len(members)):
            return False
        if config.get('shuffle'):
            chosen.sort()
        if any(left[1] + 1 != right[0] for left, right in pairwise(chosen)):
            return False
        spans[group['id']] = chosen[0][0], chosen[-1][1]
    return spans.get(clusters[0]['id']) == (0, len(ids) - 1)


def player_run(package, user, session_id=None, *, launch=False):
    if not package.manifest.get('managed_sequence'):
        return None
    qs = ScormRun.objects.filter(package=package, user=user)
    if launch:
        return ScormRun.objects.get_or_create(
            package=package, user=user, defaults={'activity_ids': lambda: _draw(package.manifest['clusters'])},
        )[0]
    run = qs.filter(session_id=session_id).first() if session_id else None
    if run is None:
        raise PermissionDenied(translate('Invalid player session.'))
    return run


def ordered_items(organization):
    """A leaf may depend only on earlier leaves. This also prevents cycles."""
    leaves, clusters = [], []
    variable = set()
    seen, prior, writers = set(), set(), {}

    def visit(node, trail, choice=True, flow=True, forward=False):
        identifier = node.get('identifier', '')
        if (not re.fullmatch(r'[\w.:-]{1,200}', identifier) or identifier in seen
                or len(trail) > 24 or len(seen) >= 512):
            invalid_sequence()
        seen.add(identifier)
        sequence = child(node, 'sequencing')
        children = [item for item in node if tag(item) == 'item']
        title = text(child(node, 'title'))[:200] or identifier
        if sequence is not None:
            supported = {'controlmode', 'objectives', 'rolluprules'}
            supported.update({'randomizationcontrols'} if children else {'sequencingrules', 'limitconditions'})
            kinds = [tag(element) for element in sequence]
            if (sequence.get('IDRef') or len(set(kinds)) != len(kinds) or set(kinds) - supported
                    or sum(tag(element) == 'sequencing' for element in node) != 1):
                invalid_sequence()
            limit = child(sequence, 'limitconditions')
            if limit is not None and set(limit.attrib) - {'attemptAbsoluteDurationLimit'}:
                invalid_sequence()
        controls = child(sequence, 'controlmode')
        choice = choice and _flag(controls, 'choice', True) and _flag(node, 'isvisible', True)
        flow = flow and _flag(controls, 'flow', True)
        forward = forward or _flag(controls, 'forwardOnly', False)
        if (not choice and not flow) or not _flag(controls, 'choiceExit', True):
            invalid_sequence()
        policy = _rollup(sequence, bool(children))
        prerequisites = child(node, 'prerequisites')
        if children:
            if node.get('identifierref') or prerequisites is not None:
                invalid_sequence()
            path = trail + [title] if node is not organization else trail
            group = {'id': identifier, 'members': [entry.get('identifier') for entry in children]}
            if policy is not None:
                group['rollup'] = policy
            clusters.append(group)
            selection = _selection(child(sequence, 'randomizationcontrols'), len(children))
            if selection:
                group['selection'] = selection
            start = len(leaves)
            for nested in children:
                visit(nested, path, choice, flow, forward)
            if selection:
                variable.update(details['id'] for _, details in leaves[start:])
            return
        if not node.get('identifierref') or len(leaves) >= 200:
            invalid_sequence()
        required = []
        if prerequisites is not None:
            if prerequisites.get('type', 'aicc_script') != 'aicc_script':
                invalid_sequence()
            required = [part.strip() for part in text(prerequisites).split('&')]
            if not all(item in prior for item in required):
                invalid_sequence()
        leaves.append((node, {
            'id': identifier, 'title': title, 'trail': trail, 'resource': node.get('identifierref'),
            'choice': choice, 'flow': flow, 'forward_only': forward,
            'requires_completion': required, 'requires_pass': _barriers(sequence, identifier, writers),
        }))
        if policy is not None:
            leaves[-1][1]['rollup'] = policy
        post = _post_rules(sequence)
        if post:
            leaves[-1][1]['post'] = post
        prior.add(identifier)

    visit(organization, [])
    if len(leaves) < 2:
        invalid_sequence()
    # Never draw a subset that can omit a prerequisite or reverse its order.
    for _, item in leaves:
        if variable.intersection(item['requires_completion'] + item['requires_pass']):
            invalid_sequence()
    lessons = [item for _, item in leaves]
    _check_post_rules(lessons, variable)
    if any('rollup' in node or 'post' in node for node in [*lessons, *clusters]):
        _check_participation(clusters, lessons)
        return leaves, clusters
    return leaves, clusters if variable else []


def activity_data(package, key):
    if not key and not package.manifest.get('activities'):
        return {'path': package.launch_path, 'launch': package.manifest.get('launch', {})}
    for activity in package.manifest.get('activities', []):
        if key == activity['id']:
            return activity
    raise PermissionDenied(translate('Invalid player session.'))


def record_post_condition(package, run, session, cmi):
    """Pin remediation within the same transaction as the assessment result."""
    if not run:
        return
    complete = cmi.get('cmi.completion_status') == 'completed'
    passed = cmi.get('cmi.success_status') == 'passed'
    if run.retry:
        if run.review == session.activity and complete:
            retry = activity_data(package, run.retry)
            if session.activity not in retry['requires_pass'] or passed:
                run.review = ''
                run.save(update_fields=['review'])
        return
    item = activity_data(package, session.activity)
    rules = item.get('post')
    if not rules or not (complete or cmi.get('cmi.success_status') == 'failed'):
        return
    result = leaf_outcome(100 if complete else 0, passed, cmi.get('cmi.completion_status'),
                          cmi.get('cmi.success_status'), cmi.get('cmi.score.scaled'), attempted=True)
    action = post_action(rules, result)
    if action in ('retry', 'previous'):
        run.retry = session.activity
        if action == 'previous':
            run.review = run.activity_ids[run.activity_ids.index(session.activity) - 1]
        run.save(update_fields=['retry', 'review'])


def _enter(package, user, run, target=None):
    if run and run.retry:
        required = run.review or run.retry
        if target is not None and target != required:
            raise PermissionDenied(translate('Invalid player session.'))
        target = required
        # A fresh attempt has no old answer or bookmark. Keep instructor
        # feedback and cumulative time in their own immutable launch records.
        if not run.review or not run.session_id or run.session.activity != target:
            ScormState.objects.filter(package=package, user=user, activity=target).update(
                cmi={}, progress=0, satisfied=False,
            )
        if not run.review:
            run.retry = ''
            run.save(update_fields=['retry'])
    return navigation(package, user, target, run=run)


def navigation(package, user, current=None, *, run=None):
    """Build the same permission set for the API, player and post-save responses."""
    lessons = package.manifest['activities']
    if package.manifest.get('managed_sequence'):
        if not run or run.user_id != user.pk or run.package_id != package.pk:
            raise PermissionDenied(translate('Invalid player session.'))
        entries = {item['id']: item for item in lessons}
        if not _valid_draw(package.manifest['clusters'], run.activity_ids, entries):
            raise PermissionDenied(translate('Invalid player session.'))
        lessons = [entries[key] for key in run.activity_ids]
    states = ScormState.objects.filter(package=package, user=user)
    fields = ['activity', 'progress', 'satisfied']
    clusters = package.manifest.get('clusters', [])
    if clusters:
        states = states.filter(activity__in=run.activity_ids)
        fields.extend(KeyTextTransform(key, 'cmi') for key in (
            'cmi.completion_status', 'cmi.success_status', 'cmi.score.scaled',
        ))
    progress, passed, snapshots = {}, set(), {}
    for key, percent, satisfied, *statuses in states.values_list(*fields):
        progress[key] = percent
        if satisfied:
            passed.add(key)
        if clusters:
            snapshots[key] = leaf_outcome(percent, satisfied, *statuses, attempted=True)
    unlocked = [
        all(progress.get(dep) == 100 for dep in item['requires_completion'])
        and all(dep in passed for dep in item['requires_pass'])
        for item in lessons
    ]
    # Completing a failed quiz need not satisfy an objective used by a later
    # lesson. Never move beyond such an objective in a forward-only sequence.
    required = {dep for item in lessons for dep in item['requires_pass']}
    cleared = [progress.get(item['id']) == 100 and (item['id'] not in required or item['id'] in passed)
               for item in lessons]
    actions = {item['id']: post_action(item['post'], snapshots.get(item['id'])) for item in lessons if item.get('post')}
    gate = False
    for i, item in enumerate(lessons):
        if gate:
            unlocked[i] = False
            cleared[i] = False
        if any(rule['action'] != 'continue' for rule in item.get('post', [])):
            if actions[item['id']] in ('hold', 'retry', 'previous') or run.retry == item['id']:
                cleared[i] = False
            gate = gate or not cleared[i]
    first_pending = next((i for i, ready in enumerate(cleared) if not ready), len(lessons))
    if current:
        index = next((i for i, item in enumerate(lessons) if current == item['id']), None)
        if index is None or not unlocked[index]:
            raise PermissionDenied(translate('Invalid player session.'))
    else:
        # A new review after completing every lesson begins at the start.
        index = first_pending if first_pending < len(lessons) else 0
    active = lessons[index]
    next_id = previous = None
    if active['flow']:
        if index and not (active['forward_only'] or lessons[index - 1]['forward_only']) and unlocked[index - 1]:
            previous = lessons[index - 1]['id']
        if (index + 1 < len(lessons) and unlocked[index + 1] and progress.get(active['id']) == 100
                and (index < first_pending or not (active['forward_only'] or lessons[index + 1]['forward_only']))):
            next_id = lessons[index + 1]['id']

    def available(i, item):
        if i == index:
            return True
        if (run and run.retry) or not unlocked[i] or not item['choice']:
            return False
        return index < i <= first_pending if item['forward_only'] or active['forward_only'] else True

    items = [{
        'id': item['id'], 'title': item['title'], 'trail': item['trail'],
        'completed': progress.get(item['id']) == 100,
        'available': available(i, item),
    } for i, item in enumerate(lessons)]
    result = {'current': active['id'], 'next': next_id, 'previous': previous, 'items': items}
    if clusters:
        result['progress'], result['rollup'] = rollup(clusters, lessons, snapshots)
        if gate or run.retry:
            result['progress'] = min(99, result['progress'])
            result['rollup']['completion_status'] = 'incomplete'
        if run.retry:
            target = run.review or run.retry
            if active['id'] == run.review:
                result.update(next=None, previous=None)
            else:
                result.update(action='previous' if run.review else 'retry', next=target,
                              previous=target if run.review else None)
        elif actions.get(active['id']) == 'continue' and result['next']:
            result['action'] = 'continue'
    else:
        result['progress'] = sum(progress.get(item['id'], 0) for item in lessons) // len(lessons)
    return result


def select_activity(package, request, previous, run):
    requested = request.data.get('activity')
    operation = request.data.get('navigation', 'choice')
    if requested is None and 'navigation' not in request.data:
        return _enter(package, request.user, run)
    if not previous or previous.get('nonce') != request.data.get('nonce') or not previous.get('activity'):
        raise PermissionDenied(translate('Invalid player session.'))
    if run and previous.get('session') != run.session_id:
        raise PermissionDenied(translate('Invalid player session.'))
    source = navigation(package, request.user, previous['activity'], run=run)
    if operation == 'choice':
        allowed = [item['id'] for item in source['items'] if item['available']]
    elif operation in ('continue', 'previous'):
        allowed = [source['next' if operation == 'continue' else 'previous']]
    else:
        allowed = []
    if not isinstance(requested, str) or requested not in allowed:
        raise PermissionDenied(translate('Invalid player session.'))
    return _enter(package, request.user, run, requested)
