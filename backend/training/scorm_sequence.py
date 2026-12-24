"""Compile a bounded, deterministic activity order and enforce it at each launch."""

import re
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from secrets import SystemRandom

from django.db.models import Exists, OuterRef
from django.db.models.fields.json import KeyTextTransform
from rest_framework.exceptions import PermissionDenied, ValidationError

from .i18n import translate
from .models import ScormRun, ScormSession, ScormState
from .scorm_rollup import (
    Outcome,
    can_finish,
    combine_conditions,
    condition_value,
    leaf_outcome,
    post_action,
    rollup,
)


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


def resolve_sequences(root, organization):
    """Apply shared definitions before detecting single-SCO attempt controls."""
    collections = [node for node in root if tag(node) == 'sequencingcollection']
    if len(collections) > 1:
        invalid_sequence()
    definitions = {}
    for definition in collections[0] if collections else ():
        key = definition.get('ID')
        kinds = {tag(prop) for prop in definition}
        if (tag(definition) != 'sequencing' or not key or len(key) > 200 or key in definitions
                or 'IDRef' in definition.attrib or len(kinds) != len(definition)):
            invalid_sequence()
        definitions[key] = definition, sum(1 for _ in definition.iter())

    # Do not follow references recursively. Limit the total work performed by
    # the compiler if a small manifest reuses a large set of rules many times.
    budget = 32768
    for node in list(organization.iter()):
        if tag(node) != 'sequencing' or 'IDRef' not in node.attrib:
            continue
        key = node.attrib.pop('IDRef')
        if key not in definitions or 'ID' in node.attrib:
            invalid_sequence()
        shared, size = definitions[key]
        budget -= size
        if budget < 0:
            invalid_sequence()
        local = {tag(element) for element in node}
        # Inline properties replace the entire corresponding top-level element.
        node.extend(element for element in shared if tag(element) not in local)

    # Validate the resolved form even for a single SCO. A parent setting
    # must not short-circuit parsing of an invalid override on its child.
    for item in organization.iter():
        if tag(item) not in ('item', 'organization'):
            continue
        sequences = [node for node in item if tag(node) == 'sequencing']
        if not sequences:
            continue
        sequence = sequences[0]
        if len(sequences) != 1 or len({tag(node) for node in sequence}) != len(sequence):
            invalid_sequence()
        controls = child(sequence, 'controlmode')
        if controls is not None:
            flags = {'choice', 'choiceExit', 'flow', 'forwardOnly'}
            current = {'useCurrentAttemptObjectiveInfo', 'useCurrentAttemptProgressInfo'}
            if len(controls) or set(controls.attrib) - flags - current:
                invalid_sequence()
            for key in controls.attrib:
                enabled = _flag(controls, key, True)
                if key in current and not enabled and child(item, 'item') is None:
                    invalid_sequence()
        objectives = child(sequence, 'objectives')
        if objectives is not None:
            names = [obj.get('objectiveID') for obj in objectives if obj.get('objectiveID')]
            if len(names) != len(set(names)) or sum(tag(obj) == 'primaryobjective' for obj in objectives) > 1:
                invalid_sequence()
            for obj in objectives:
                for link in obj:
                    if tag(link) == 'mapinfo' and (len(link) or not link.get('targetObjectiveID') or set(link.attrib) - {
                            'targetObjectiveID', 'readSatisfiedStatus', 'writeSatisfiedStatus',
                            'readNormalizedMeasure', 'writeNormalizedMeasure'}):
                        invalid_sequence()


def delivery_controls(item):
    node = child(child(item, 'sequencing'), 'deliverycontrols')
    if node is None:
        return {}
    if (len(node)
            or set(node.attrib) - {'tracked', 'completionSetByContent', 'objectiveSetByContent'}):
        invalid_sequence()
    delivery = {
        'infer_completion': not _flag(node, 'completionSetByContent', False),
        'infer_success': not _flag(node, 'objectiveSetByContent', False),
    }
    if not _flag(node, 'tracked', True):
        return {'untracked': True}
    return {'delivery': delivery}


def _barriers(sequence, identifier, writers, *, cluster=False):
    """Resolve satisfaction and score channels independently to preceding writers."""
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
                for channel in ('SatisfiedStatus', 'NormalizedMeasure'):
                    key = target, channel
                    if _flag(link, 'write' + channel, False):
                        if tag(objective) != 'primaryobjective' or key in publishes:
                            invalid_sequence()
                        publishes.add(key)
                    if _flag(link, 'read' + channel, True) and local and key in writers:
                        if (local, channel) in reads:
                            invalid_sequence()
                        sources = writers[key]
                        reads[local, channel] = sources[0] if len(sources) == 1 else sources.copy()

    gates = {'requires_pass': []}
    rules = child(sequence, 'sequencingrules')
    for rule in rules if rules is not None else ():
        if tag(rule) == 'postconditionrule' or cluster and tag(rule) == 'exitconditionrule':
            continue
        action = child(rule, 'ruleaction')
        conditions = child(rule, 'ruleconditions')
        if (tag(rule) != 'preconditionrule' or rule.attrib or len(rule) != 2 or action is None
                or len(action) or set(action.attrib) != {'action'}
                or action.get('action') not in ('disabled', 'hiddenFromChoice', 'skip', 'stopForwardTraversal')
                or conditions is None or not 1 <= len(conditions) <= 16 or len(rules) > 32
                or set(conditions.attrib) - {'conditionCombination'}
                or conditions.get('conditionCombination', 'all') not in ('all', 'any')):
            invalid_sequence()
        stop = action.get('action') == 'stopForwardTraversal'
        skip = action.get('action') == 'skip'
        tests = []
        for condition in conditions:
            name = condition.get('condition')
            operator = condition.get('operator', 'noOp')
            if name == 'always' and action.get('action') in ('hiddenFromChoice', 'skip'):
                if (tag(condition) != 'rulecondition' or len(condition) or operator not in ('noOp', 'not')
                        or set(condition.attrib) - {'condition', 'operator'}):
                    invalid_sequence()
                tests.append([None, name, operator == 'not', None])
                continue
            channel = 'SatisfiedStatus' if name in ('satisfied', 'objectiveStatusKnown') else 'NormalizedMeasure'
            reference = condition.get('referencedObjective')
            primary = child(objectives, 'primaryobjective')
            self_progress = (not cluster and action.get('action') == 'hiddenFromChoice' and reference is None
                             and name in ('completed', 'activityProgressKnown', 'attempted'))
            if self_progress or (stop and (reference is None or primary is not None and reference == primary.get('objectiveID'))):
                source = identifier
            else:
                source = reads.get((reference, channel))
            if (not source or tag(condition) != 'rulecondition' or len(condition)
                    or set(condition.attrib) - {'referencedObjective', 'operator', 'condition', 'measureThreshold'}
                    or operator not in ('noOp', 'not')):
                invalid_sequence()
            threshold = None
            if name in ('objectiveMeasureLessThan', 'objectiveMeasureGreaterThan'):
                threshold = _fraction(condition.get('measureThreshold', ''), signed=True)
            elif 'measureThreshold' in condition.attrib or (
                name not in ('satisfied', 'objectiveStatusKnown', 'objectiveMeasureKnown')
                and not self_progress and not (stop and source == identifier and name in ('completed', 'activityProgressKnown', 'attempted'))
            ):
                invalid_sequence()
            tests.append([source, name, operator == 'not', threshold])
        if cluster and stop:
            # Chapter outcomes are evaluated once after child rollup, never
            # against the first or last SCO's private tracking data.
            if any(source != identifier for source, *_ in tests):
                invalid_sequence()
            gates.setdefault('checkpoints', []).append({
                'action': 'stopForwardTraversal', 'combine': conditions.get('conditionCombination', 'all'),
                'tests': [test[1:] for test in tests],
            })
            continue
        # Retain the compact, monotonic barrier format for simple status gates.
        if stop or any(isinstance(source, list) or name != 'satisfied' or negate == skip
                       for source, name, negate, _ in tests):
            gates.setdefault('mapped', []).append({
                'action': action.get('action'), 'combine': conditions.get('conditionCombination', 'all'),
                'tests': tests,
            })
            continue
        sources = [test[0] for test in tests]
        if skip:
            gates.setdefault('skip_if', []).append([conditions.get('conditionCombination', 'all'), sources])
            continue
        hidden = action.get('action') == 'hiddenFromChoice'
        # When ALL negated conditions must hold to disable the reader,
        # satisfying any one writer removes this particular barrier.
        if len(sources) > 1 and conditions.get('conditionCombination', 'all') == 'all':
            gates.setdefault('hide_until_any' if hidden else 'requires_any', []).append(sources)
        else:
            gates.setdefault('hide_until_pass' if hidden else 'requires_pass', []).extend(sources)
    for key in publishes:
        writers.setdefault(key, []).append(identifier)
    return gates


def _routing(lessons, progress, passed, snapshots):
    """Resolve prerequisites once for both direct choices and server-directed flow."""
    blocked, held, hidden, skipped = set(), set(), set(), set()
    order = {item['id']: index for index, item in enumerate(lessons)}
    unknown = Outcome(0, None, None, None, False)
    recency = None

    def evidence(source, name):
        nonlocal recency
        if source is None or isinstance(source, str):
            return snapshots.get(source, unknown)
        # A reader may observe only publications of its requested channel.
        # The state query orders shared writers by update time and stable PK.
        if recency is None:
            recency = {key: index for index, key in enumerate(snapshots)}
        field = 'satisfied' if name in ('satisfied', 'objectiveStatusKnown') else 'measure'
        known = (key for key in source if key in snapshots and getattr(snapshots[key], field) is not None)
        latest = max(known, key=recency.__getitem__, default=None)
        return snapshots.get(latest, unknown)

    for i, item in enumerate(lessons):
        key = item['id']
        for dep in item['requires_completion']:
            if progress.get(dep) != 100:
                blocked.add(key)
                held.add(dep)
        for dep in item['requires_pass']:
            if dep not in passed:
                blocked.add(key)
                held.add(dep)
        for alternatives in item.get('requires_any', ()):
            if passed.isdisjoint(alternatives):
                blocked.add(key)
                held.add(max(alternatives, key=order.__getitem__))
        if (not passed.issuperset(item.get('hide_until_pass', ()))
                or any(passed.isdisjoint(group) for group in item.get('hide_until_any', ()))):
            hidden.add(key)
        for mode, keys in item.get('skip_if', ()):
            if passed.issuperset(keys) if mode == 'all' else not passed.isdisjoint(keys):
                skipped.add(i)
        for rule in item.get('mapped', ()):
            values = [condition_value(evidence(source, test[0]), *test)
                      for source, *test in rule['tests']]
            matched = combine_conditions(rule['combine'], values)
            if matched is False:
                continue
            if rule['action'] == 'skip':
                # Missing evidence cannot exempt an activity.
                if matched:
                    skipped.add(i)
                continue
            if rule['action'] == 'hiddenFromChoice':
                hidden.add(key)
                continue
            if rule['action'] == 'stopForwardTraversal':
                # The checkpoint itself remains launchable, including when
                # there is no score yet. It only blocks later candidates.
                blocked.update(later['id'] for later in lessons[i + 1:])
            else:
                blocked.add(key)
            writers = [source[-1] if isinstance(source, list) else source
                       for (source, *_), value in zip(rule['tests'], values, strict=True) if value is not False]
            # A single false condition can clear an ALL barrier. Wait until
            # the last possible writer so the learner can reach alternatives.
            if rule['combine'] == 'any':
                held.update(writers)
            else:
                held.add(max(writers, key=order.__getitem__))
    return blocked, held, hidden, skipped


def _fraction(value, *, signed=False):
    if not re.fullmatch(r'[+-]?(?:\d{1,2}\.?\d{0,7}|\.\d{1,7})', value, re.ASCII):
        invalid_sequence()
    if not (-1 if signed else 0) <= float(value) <= 1:
        invalid_sequence()
    return value


def _post_rules(sequence, kind='postconditionrule'):
    rules = child(sequence, 'sequencingrules')
    if rules is None:
        return []
    primary = child(child(sequence, 'objectives'), 'primaryobjective')
    local = primary.get('objectiveID') if primary is not None else None
    result = []
    for rule in rules:
        if tag(rule) != kind:
            continue
        conditions = child(rule, 'ruleconditions')
        target = child(rule, 'ruleaction')
        if (len(rule) != 2 or conditions is None or target is None or len(target) or set(target.attrib) != {'action'}
                or set(conditions.attrib) - {'conditionCombination'} or not 1 <= len(conditions) <= 16
                or len(result) >= 16):
            invalid_sequence()
        combine = conditions.get('conditionCombination', 'all')
        action = target.get('action')
        actions = ('exit',) if kind == 'exitconditionrule' else (
            'retry', 'retryAll', 'previous', 'continue', 'exitAll', 'exitParent',
        )
        if rule.attrib or combine not in ('all', 'any') or action not in actions:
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
            elif ('measureThreshold' in element.attrib or name not in (
                'satisfied', 'completed', 'always', 'objectiveMeasureKnown',
                'objectiveStatusKnown', 'activityProgressKnown', 'attempted', 'attemptLimitExceeded',
            )
                  or (name == 'always' and (action not in ('continue', 'exitAll', 'exit', 'exitParent') or operator == 'not'))):
                invalid_sequence()
            tests.append([name, operator == 'not', threshold])
        result.append({'action': action, 'combine': combine, 'tests': tests})
    return result


def _check_post_rules(lessons, variable, bounded):
    for index, item in enumerate(lessons):
        for rule in item.get('post', []):
            if (not item['flow'] or item['id'] in variable and (
                    not bounded or rule['action'] in ('previous', 'continue'))
                    or rule['action'] == 'continue' and index + 1 == len(lessons)):
                invalid_sequence()
            if rule['action'] == 'previous':
                previous = lessons[index - 1]
                if (not index or item['forward_only'] or previous['forward_only'] or not previous['flow']
                        or previous['id'] in variable or previous.get('post') or previous['requires_pass']
                        or previous['requires_completion'] or previous.get('requires_any')):
                    invalid_sequence()


def _check_boundaries(organization, clusters, lessons):
    """Bind retries to their enclosing registration, independently of choice and flow."""
    root = clusters[0]
    bounded = 'limit' in root
    if bounded:
        controls = child(child(organization, 'sequencing'), 'controlmode')
        if not _flag(controls, 'flow', True):
            invalid_sequence()
        if _flag(controls, 'choice', True) or not _flag(controls, 'forwardOnly', False):
            root['interactive'] = True
    for node in [*clusters, *lessons]:
        if not bounded and any(key in node for key in ('limit', 'exit', 'prior_progress', 'prior_objective')):
            invalid_sequence()
        if 'members' in node and 'post' in node:
            policy = {'cmi.scaled_passing_score': node.get('rollup', {}).get('threshold')}
            if (not can_finish(node['post'], policy, limit=node.get('limit'), terminal=node['stop'] == len(lessons))
                    or not can_finish(node['exit'], policy, limit=node.get('limit'))):
                invalid_sequence()
        for rule in [*node.get('post', []), *node.get('exit', [])]:
            action = rule['action']
            if (not bounded and action in ('exitAll', 'exitParent', 'retryAll')
                    or bounded and action == 'previous'
                    or bounded and action == 'retry' and node.get('limit', 0) < 2
                    or action == 'retryAll' and root.get('limit', 0) < 2
                    or action == 'exitParent' and node is root
                    or action == 'continue' and node.get('stop') == len(lessons)
                    or 'limit' not in node and any(name == 'attemptLimitExceeded' for name, _, _ in rule['tests'])):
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
                    'satisfied', 'completed', 'objectiveStatusKnown', 'activityProgressKnown', 'attempted', 'attemptLimitExceeded', 'objectiveMeasureKnown',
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
        for obj in objectives:
            if obj is not primary and (
                tag(obj) != 'objective' or not obj.get('objectiveID') or not len(obj)
                or any(tag(link) != 'mapinfo' or _flag(link, 'writeSatisfiedStatus', False)
                       or _flag(link, 'writeNormalizedMeasure', False) for link in obj)
            ):
                invalid_sequence()
        if primary is None:
            return config
        if (len(primary) != int(minimum is not None)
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
    return {'count': int(count or size), 'shuffle': reorder,
            'select_again': selection == 'onEachNewAttempt', 'shuffle_again': shuffle == 'onEachNewAttempt'}


def _draw(groups, pinned, *, scope=None):
    """Select before reordering. Retrying a leaf never starts a new cluster attempt."""
    rng = SystemRandom()
    by_id = {group['id']: group for group in groups}
    if not isinstance(pinned, dict):
        raise PermissionDenied(translate('Invalid player session.'))
    for key, indexes in pinned.items():
        group = by_id.get(key)
        config = group.get('selection') if group else None
        if not config or not isinstance(indexes, list):
            raise PermissionDenied(translate('Invalid player session.'))
        size = len(group['members'])
        expected = size if config['select_again'] else config['count']
        if (len(indexes) != expected or any(type(i) is not int or not 0 <= i < size for i in indexes)
                or len(set(indexes)) != expected or not config['shuffle'] and indexes != sorted(indexes)):
            raise PermissionDenied(translate('Invalid player session.'))

    def visit(key):
        if key not in by_id:
            return [key]
        group = by_id[key]
        members = group['members']
        selection = group.get('selection')
        if selection:
            size = len(members)
            count = selection['count']
            # Reselecting children can coexist with a permutation fixed for
            # the registration. Keep that permutation over all candidates.
            if selection['select_again'] and selection['shuffle'] and not selection['shuffle_again']:
                if key not in pinned:
                    pinned[key] = rng.sample(range(size), size)
                selected = set(rng.sample(range(size), count))
                indexes = [i for i in pinned[key] if i in selected]
            elif key in pinned:
                indexes = pinned[key]
                if selection['shuffle_again']:
                    indexes = [indexes[i] for i in rng.sample(range(count), count)]
            else:
                indexes = rng.sample(range(size), count)
                if not selection['shuffle']:
                    indexes.sort()
                if not selection['select_again']:
                    pinned[key] = indexes
            members = [members[i] for i in indexes]
        return [leaf for item in members for leaf in visit(item)]

    return visit(scope or groups[0]['id'])


def _selected_clusters(clusters, ids, entries):
    """A persisted draw must describe contiguous, complete selected branches."""
    if (not isinstance(ids, list) or not 0 < len(ids) <= len(entries)
            or any(not isinstance(key, str) or key not in entries for key in ids) or len(set(ids)) != len(ids)):
        raise PermissionDenied(translate('Invalid player session.'))
    # Each selected child occupies an interval in the stored leaf order.
    spans = {key: (i, i) for i, key in enumerate(ids)}
    for group in reversed(clusters):
        members = group['members']
        chosen = [spans[key] for key in members if key in spans]
        if not chosen:
            continue
        config = group.get('selection', {})
        if len(chosen) != config.get('count', len(members)):
            raise PermissionDenied(translate('Invalid player session.'))
        if config.get('shuffle'):
            chosen.sort()
        if any(left[1] + 1 != right[0] for left, right in pairwise(chosen)):
            raise PermissionDenied(translate('Invalid player session.'))
        spans[group['id']] = chosen[0][0], chosen[-1][1]
    if spans.get(clusters[0]['id']) != (0, len(ids) - 1):
        raise PermissionDenied(translate('Invalid player session.'))
    if 'limit' not in clusters[0] and not any(g.get('checkpoints') for g in clusters):
        return clusters
    # Source offsets cannot describe a subset or a shuffled registration.
    return [{**group, 'start': spans[group['id']][0], 'stop': spans[group['id']][1] + 1}
            for group in clusters if group['id'] in spans]


def _valid_history(history, clusters):
    if not isinstance(history, dict):
        return False
    parents = {member: group for group in clusters for member in group['members']}
    for key, entry in history.items():
        group = parents.get(key)
        if (not group or not isinstance(entry, dict) or not entry
                or set(entry) - {'completed', 'progress', 'satisfied', 'measure'}):
            return False
        if ('completed' in entry or 'progress' in entry) and (
                not group.get('prior_progress') or type(entry.get('progress')) is not int
                or not 0 <= entry['progress'] <= 100 or 'completed' not in entry
                or entry['completed'] is not None and type(entry['completed']) is not bool):
            return False
        if 'satisfied' in entry or 'measure' in entry:
            if not group.get('prior_objective') or 'satisfied' in entry and type(entry['satisfied']) is not bool:
                return False
            if 'measure' in entry:
                if not isinstance(entry['measure'], str):
                    return False
                try:
                    value = Decimal(entry['measure'])
                except InvalidOperation:
                    return False
                if not value.is_finite() or not -1 <= value <= 1:
                    return False
    return True


def activity_sessions(package, user):
    # ScormState is keyed by learner, package and activity. Managed sequences
    # instead use ScormRun.session as their single current launch.
    sessions = ScormSession.objects.filter(package=package, user=user)
    if package.manifest.get('managed_sequence'):
        return sessions
    newer = sessions.filter(activity=OuterRef('activity'), pk__gt=OuterRef('pk'))
    return sessions.filter(~Exists(newer))


def player_run(package, user, session_id=None, *, launch=False, content=False):
    if not package.manifest.get('managed_sequence'):
        # Older signed links predate session IDs. New launches can be sealed
        # even when the package does not need a sequencing registration.
        if content and session_id is not None:
            sessions = activity_sessions(package, user)
            if not sessions.filter(pk=session_id).exclude(results__has_key='_ended').exists():
                raise PermissionDenied(translate('Invalid player session.'))
        return None
    qs = ScormRun.objects.filter(package=package, user=user)
    if launch:
        run, created = qs.get_or_create(package=package, user=user, defaults={'activity_ids': list})
        if created:
            run.activity_ids = _draw(package.manifest['clusters'], run.pinned_choices)
    else:
        run = qs.select_related('session').filter(session_id=session_id).first() if session_id else None
        if (run is None or run.session.user_id != user.pk or run.session.package_id != package.pk
                or content and '_ended' in run.session.results):
            raise PermissionDenied(translate('Invalid player session.'))
    if run.session_id and '_history' in run.session.results and not _valid_history(
            run.session.results['_history'], package.manifest['clusters']):
        raise PermissionDenied(translate('Invalid player session.'))
    return run


def ordered_items(organization):
    """A leaf may depend only on earlier leaves. This also prevents cycles."""
    leaves, clusters = [], []
    variable = set()
    optional_members = set()
    remaining_inherited = 8192
    seen, prior, writers = set(), set(), {}

    def visit(node, trail, choice=True, flow=True, forward=False, choice_scopes=()):
        nonlocal remaining_inherited
        identifier = node.get('identifier', '')
        if (not re.fullmatch(r'[\w.:-]{1,200}', identifier) or identifier in seen
                or len(trail) > 24 or len(seen) >= 512):
            invalid_sequence()
        seen.add(identifier)
        sequence = child(node, 'sequencing')
        children = [item for item in node if tag(item) == 'item']
        title = text(child(node, 'title'))[:200] or identifier
        if sequence is not None:
            supported = {'controlmode', 'objectives', 'rolluprules', 'limitconditions', 'sequencingrules'}
            if children:
                supported.add('randomizationcontrols')
            else:
                supported.add('deliverycontrols')
            if any(tag(element) not in supported for element in sequence):
                invalid_sequence()
        limit = child(sequence, 'limitconditions')
        attempts = None
        if limit is not None:
            allowed = {'attemptLimit'} if children else {'attemptLimit', 'attemptAbsoluteDurationLimit'}
            if len(limit) or set(limit.attrib) - allowed:
                invalid_sequence()
            if 'attemptLimit' in limit.attrib:
                value = limit.get('attemptLimit')
                if not re.fullmatch('[1-9][0-9]{0,2}', value):
                    invalid_sequence()
                attempts = int(value)
        controls = child(sequence, 'controlmode')
        choice = choice and _flag(controls, 'choice', True) and _flag(node, 'isvisible', True)
        flow = flow and _flag(controls, 'flow', True)
        forward = forward or _flag(controls, 'forwardOnly', False)
        if node is not organization and not _flag(controls, 'choiceExit', True):
            choice_scopes = (*choice_scopes, identifier)
        if not flow and (not choice or choice_scopes):
            invalid_sequence()
        policy = _rollup(sequence, bool(children))
        prerequisites = child(node, 'prerequisites')
        if children:
            if node.get('identifierref') or prerequisites is not None:
                invalid_sequence()
            path = trail + [title] if node is not organization else trail
            group = {'id': identifier, 'members': [entry.get('identifier') for entry in children]}
            if not _flag(controls, 'useCurrentAttemptObjectiveInfo', True):
                group['prior_objective'] = True
            if not _flag(controls, 'useCurrentAttemptProgressInfo', True):
                group['prior_progress'] = True
            # Resolve the chapter before visiting its children. A lesson
            # cannot publish the prerequisite for entering its own chapter.
            inherited = _barriers(sequence, identifier, writers, cluster=True)
            if checkpoints := inherited.pop('checkpoints', []):
                threshold = (policy or {}).get('threshold')
                if not can_finish(checkpoints, {'cmi.scaled_passing_score': threshold}):
                    invalid_sequence()
                group['checkpoints'] = checkpoints
            rules = child(sequence, 'sequencingrules')
            if rules is not None:
                if (not len(rules) or rules.attrib or any(
                        tag(rule) not in ('preconditionrule', 'postconditionrule', 'exitconditionrule') for rule in rules)):
                    invalid_sequence()
                if any(tag(rule) != 'preconditionrule' for rule in rules):
                    group['post'] = _post_rules(sequence)
                    group['exit'] = _post_rules(sequence, 'exitconditionrule')
            if attempts:
                group['limit'] = attempts
            if policy is not None:
                group['rollup'] = policy
            clusters.append(group)
            selection = _selection(child(sequence, 'randomizationcontrols'), len(children))
            if selection:
                group['selection'] = selection
            start = len(leaves)
            for nested in children:
                visit(nested, path, choice, flow, forward, choice_scopes)
            if inherited.get('skip_if') or any(rule['action'] == 'skip' for rule in inherited.get('mapped', ())):
                # A whole skipped chapter contributes no grade, completion
                # or weight, even if it is later opened voluntarily.
                if (not policy or policy.get('completion', True) or policy.get('objective', True)
                        or float(policy.get('weight', '1')) or attempts or group.get('post') or group.get('exit')):
                    invalid_sequence()
                optional_members.update(lesson['id'] for _, lesson in leaves[start:])
            for name, restrictions in inherited.items():
                if restrictions:
                    # Charge the fully expanded predicate count before copying.
                    if name == 'mapped':
                        cost = sum(len(rule['tests']) for rule in restrictions)
                    elif name == 'skip_if':
                        cost = sum(len(keys) for _, keys in restrictions)
                    elif name in ('requires_any', 'hide_until_any'):
                        cost = sum(map(len, restrictions))
                    else:
                        cost = len(restrictions)
                    remaining_inherited -= cost * (len(leaves) - start)
                    if remaining_inherited < 0:
                        invalid_sequence()
                    for _, lesson in leaves[start:]:
                        lesson.setdefault(name, []).extend(restrictions)
            if 'limit' in clusters[0]:
                group.update(start=start, stop=len(leaves))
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
            'requires_completion': required, **_barriers(sequence, identifier, writers),
            **delivery_controls(node),
        }))
        if choice_scopes:
            leaves[-1][1]['choice_scopes'] = choice_scopes
        if leaves[-1][1].get('untracked'):
            if limit is not None or policy or child(sequence, 'objectives') is not None:
                invalid_sequence()
            policy = {'completion': False, 'objective': False, 'weight': '0'}
        if attempts:
            leaves[-1][1]['limit'] = attempts
        if policy is not None:
            leaves[-1][1]['rollup'] = policy
        post = _post_rules(sequence)
        if post:
            leaves[-1][1]['post'] = post
        prior.add(identifier)

    visit(organization, [])
    if not leaves or not clusters or len(leaves) == 1 and 'limit' not in clusters[0]:
        invalid_sequence()
    # A flow skip cannot remove a required writer or grant completion credit.
    optional = {item['id'] for _, item in leaves if item.get('skip_if') or item.get('untracked')
                or any(rule['action'] == 'skip' for rule in item.get('mapped', ()))}
    unstable = variable | optional
    remaining_links = 8192
    for _, item in leaves:
        if item['id'] in optional:
            policy = item.get('rollup', {})
            contributes = policy.get('completion', True) or policy.get('objective', True)
            if (item['id'] not in optional_members and contributes
                    or item.get('post') or item['id'] in variable
                    or any(unstable.intersection(keys) for _, keys in item.get('skip_if', ()))):
                invalid_sequence()
        if item['id'] in unstable and any(rule['action'] == 'stopForwardTraversal'
                                          for rule in item.get('mapped', ())):
            invalid_sequence()
        for rule in item.get('mapped', ()):
            for source, *_ in rule['tests']:
                if isinstance(source, list):
                    item['shared_writers'] = True
                    remaining_links -= len(source)
                    if remaining_links < 0 or not unstable.isdisjoint(source):
                        invalid_sequence()
                elif source in unstable:
                    invalid_sequence()
        alternatives = item.get('requires_any', []) + item.get('hide_until_any', [])
        if (unstable.intersection(item['requires_completion'] + item['requires_pass'] + item.get('hide_until_pass', []))
                or any(unstable.intersection(group) for group in alternatives)):
            invalid_sequence()
    lessons = [item for _, item in leaves]
    bounded = 'limit' in clusters[0]
    _check_boundaries(organization, clusters, lessons)
    if bounded and lessons[-1].get('untracked'):
        invalid_sequence()
    if bounded and any(lessons[group['start']]['id'] in optional and 'limit' in group for group in clusters):
        invalid_sequence()
    _check_post_rules(lessons, unstable, bounded)
    if bounded or any(g.get('checkpoints') for g in clusters) or any('rollup' in node or 'post' in node or 'mapped' in node for node in [*lessons, *clusters]):
        _check_participation(clusters, lessons)
        return leaves, clusters
    return leaves, clusters if variable else []


def activity_data(package, key):
    if not key and not package.manifest.get('activities'):
        return {'path': package.launch_path, 'launch': package.manifest.get('launch', {}),
                'delivery': package.manifest.get('delivery'), 'untracked': package.manifest.get('untracked', False)}
    for activity in package.manifest.get('activities', []):
        if key == activity['id']:
            return activity
    raise PermissionDenied(translate('Invalid player session.'))


def record_post_condition(package, run, session, cmi):
    """Pin remediation within the same transaction as the assessment result."""
    if not run or '_attempts' in session.results:
        return
    complete = cmi.get('cmi.completion_status') == 'completed'
    passed = cmi.get('cmi.success_status') == 'passed'
    if run.retry:
        if run.review == session.activity and complete:
            retry = activity_data(package, run.retry)
            if not passed and session.activity in retry['requires_pass']:
                return
            if not passed and retry.get('requires_any'):
                satisfied = set(ScormState.objects.filter(package=package, user=run.user, satisfied=True)
                                .values_list('activity', flat=True))
                if any(satisfied.isdisjoint(group) for group in retry['requires_any']):
                    return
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


def _chapter_gates(clusters, lessons, outcomes, held, blocked):
    for group in clusters:
        rules = group.get('checkpoints')
        if not rules:
            continue
        outcome = outcomes[group['id']]
        if outcome.attempted and post_action(rules, outcome) is None:
            continue
        stop = group['stop']
        held.add(lessons[stop - 1]['id'])
        blocked.update(item['id'] for item in lessons[stop:])


def navigation(package, user, current=None, *, run=None, terminating=False, capture=None):
    """Build the same permission set for the API, player and post-save responses."""
    lessons = package.manifest['activities']
    clusters = package.manifest.get('clusters', [])
    if package.manifest.get('managed_sequence'):
        if not run or run.user_id != user.pk or run.package_id != package.pk:
            raise PermissionDenied(translate('Invalid player session.'))
        entries = {item['id']: item for item in lessons}
        clusters = _selected_clusters(clusters, run.activity_ids, entries)
        lessons = [entries[key] for key in run.activity_ids]
    states = ScormState.objects.filter(package=package, user=user)
    if any(item.get('shared_writers') for item in lessons):
        states = states.order_by('updated_at', 'pk')
    fields = ['activity', 'progress', 'satisfied']
    if clusters:
        if 'limit' in clusters[0]:
            states = states.exclude(cmi={})
        # Only subsets need the additional list of selected IDs. Rollup
        # consumes statuses by manifest key, never stray registration rows.
        if len(lessons) < len(entries):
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
    blocked, held, hidden, skipped = _routing(lessons, progress, passed, snapshots)
    if clusters and 'limit' in clusters[0]:
        return _bounded_navigation(clusters, lessons, snapshots, run.session, current, terminating,
                                  blocked=blocked, held=held, hidden=hidden, skipped=skipped, capture=capture)
    if clusters:
        percent, summary, outcomes = rollup(clusters, lessons, snapshots)
        _chapter_gates(clusters, lessons, outcomes, held, blocked)
    unlocked = [item['id'] not in blocked for item in lessons]
    cleared = [item.get('untracked') or (item['id'] not in held and progress.get(item['id']) == 100)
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
    first_pending = next((i for i, ready in enumerate(cleared) if not ready and i not in skipped), len(lessons))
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
        before = next((i for i in range(index - 1, -1, -1) if i not in skipped), None)
        after = next((i for i in range(index + 1, len(lessons)) if i not in skipped), None)
        if before is not None and not (active['forward_only'] or lessons[before]['forward_only']) and unlocked[before]:
            previous = lessons[before]['id']
        if (after is not None and unlocked[after] and (active.get('untracked') or progress.get(active['id']) == 100)
                and (index < first_pending or not (active['forward_only'] or lessons[after]['forward_only']))):
            next_id = lessons[after]['id']

    def available(i, item):
        if i == index:
            return True
        if (run and run.retry) or not unlocked[i] or not item['choice']:
            return False
        # A choice cannot leave the innermost locked branch. Flow operations
        # have separate rules and may continue past the end of that branch.
        if active.get('choice_scopes') and active['choice_scopes'][-1] not in item.get('choice_scopes', ()):
            return False
        return index < i <= first_pending if item['forward_only'] or active['forward_only'] else True

    items = [{
        'id': item['id'], 'title': item['title'], 'trail': item['trail'],
        'completed': progress.get(item['id']) == 100,
        'available': available(i, item),
    } for i, item in enumerate(lessons) if i == index or item['id'] not in hidden]
    result = {'current': active['id'], 'next': next_id, 'previous': previous, 'items': items}
    if clusters:
        result.update(progress=percent, rollup=summary)
        if gate or run.retry or blocked or held:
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
    if run:
        if previous.get('session') != run.session_id or '_ended' in run.session.results:
            raise PermissionDenied(translate('Invalid player session.'))
    else:
        player_run(package, request.user, previous.get('session'), content=True)
    source = navigation(package, request.user, previous['activity'], run=run)
    if not _permitted(source, requested, operation, package.version):
        raise PermissionDenied(translate('Invalid player session.'))
    return _enter(package, request.user, run, requested)


def _permitted(source, requested, operation, version):
    if not isinstance(requested, str):
        return False
    if operation == 'choice' or (operation == 'jump' and version == '2004'):
        return any(item['id'] == requested and item['available'] for item in source['items'])
    if operation in ('continue', 'previous'):
        return requested == source['next' if operation == 'continue' else 'previous']
    return False


def bounded_launch(package, request, previous, run):
    """Consume one server-pinned move or resume the open attempt, under the course lock."""
    activities = package.manifest['activities']
    groups = _selected_clusters(package.manifest['clusters'], run.activity_ids, {node['id'] for node in activities})
    root = groups[0]
    session = run.session
    data = request.data
    move = None
    history = dict(session.results.get('_history', {})) if session else {}
    metadata = {'_attempts': session.results.get('_attempts') if session else {}}
    if session:
        if session.user_id != request.user.pk or session.package_id != package.pk:
            raise PermissionDenied(translate('Invalid player session.'))
        if '_ended' in session.results:
            # Derive the move from the sealed state. Neither the caller nor a
            # second copy of the target in session metadata decides the route.
            move = navigation(package, request.user, session.activity, run=run, capture=history)
            if not move.get('action'):
                raise PermissionDenied(translate('Invalid player session.'))
    if 'activity' in data or 'navigation' in data:
        if (not session or not isinstance(previous, dict) or previous.get('session') != session.pk
                or previous.get('nonce') != data.get('nonce') or previous.get('activity') != session.activity):
            raise PermissionDenied(translate('Invalid player session.'))
        operation = data.get('navigation', 'choice')
        requested = data.get('activity')
        permissions = move or navigation(package, request.user, session.activity, run=run)
        if not _permitted(permissions, requested, operation, package.version):
            raise PermissionDenied(translate('Invalid player session.'))
        if operation != 'continue':
            if requested == session.activity or not root.get('interactive'):
                raise PermissionDenied(translate('Invalid player session.'))
            move = {'action': 'continue', 'next': requested}
        elif not move:
            # Continue and retry require a sealed transition, not a preview.
            raise PermissionDenied(translate('Invalid player session.'))
    if not session:
        return run.activity_ids[0], metadata
    if history:
        metadata['_history'] = history
    attempts = metadata['_attempts']
    if not move:
        return session.activity, metadata
    if move['action'] == 'continue':
        return move['next'], metadata
    scope_id = root['id'] if move['action'] == 'exitAll' else move['retry_scope']
    scope = next((node for node in [*groups, *activities] if node['id'] == scope_id), None)
    if not scope or 'limit' not in scope:
        raise PermissionDenied(translate('Invalid player session.'))
    count = attempts.get(scope_id, 1)
    if count >= scope['limit']:
        raise PermissionDenied(translate('No attempts remain for this course.'))
    reset = {scope_id}
    target = scope_id
    if 'members' in scope:
        start, stop = scope['start'], scope['stop']
        clusters = package.manifest['clusters']
        # Walk the source tree, including branches absent from this draw.
        redraw = False
        for group in clusters:
            if group['id'] in reset:
                reset.update(group['members'])
                config = group.get('selection', {})
                redraw |= config.get('select_again', False) or config.get('shuffle_again', False)
        if redraw:
            run.activity_ids[start:stop] = _draw(clusters, run.pinned_choices, scope=scope_id)
        target = run.activity_ids[start]
    # A fresh activity attempt discards its previous tracking data, not its
    # historical time or feedback. A new parent attempt resets child counters.
    ScormState.objects.filter(package=package, user=request.user, activity__in=reset).update(
        cmi={}, progress=0, satisfied=False,
    )
    counts = {key: value for key, value in attempts.items() if key not in reset}
    counts[scope_id] = count + 1
    metadata['_attempts'] = counts
    return target, metadata


def _bounded_navigation(clusters, lessons, snapshots, session, current, terminating, *, blocked, held, hidden, skipped, capture):
    """Preview the next move. Only a terminating commit freezes and authorizes it."""
    attempts = session.results.get('_attempts') if session else None
    limits = {node['id']: node['limit'] for node in [*clusters, *lessons] if 'limit' in node}
    if (not isinstance(attempts, dict) or session.activity != current
            or any(type(count) is not int or not 2 <= count <= limits.get(key, 0)
                   for key, count in attempts.items())):
        raise PermissionDenied(translate('Invalid player session.'))
    index = next((i for i, item in enumerate(lessons) if item['id'] == current), None)
    if index is None:
        raise PermissionDenied(translate('Invalid player session.'))
    progress, outcome, statuses = rollup(
        clusters, lessons, snapshots, attempts=attempts, history=session.results.get('_history'), capture=capture,
    )
    _chapter_gates(clusters, lessons, statuses, held, blocked)
    scope = lessons[index]
    if 'limit' not in scope:
        scope = next(group for group in reversed(clusters)
                     if 'limit' in group and group['start'] <= index < group['stop'])
    result = {
        'attempt': {'number': attempts.get(scope['id'], 1), 'limit': scope['limit']},
        'current': current, 'previous': None, 'next': None, 'rollup': outcome, 'progress': progress,
        'items': [{
            'id': activity['id'], 'title': activity['title'], 'trail': activity['trail'],
            'completed': bool((status := snapshots.get(activity['id'])) and status.completed),
            'available': activity['id'] == current,
        } for activity in lessons if activity['id'] == current or activity['id'] not in hidden],
    }
    if '_abandoned' in session.results:
        # No automatic destination. Reopening charges the nearest limited
        # scope for abandon, or the entire registration for abandonAll.
        target = clusters[0] if session.results['_abandoned'] == 'abandonAll' else scope
        return {**result, 'action': 'retry', 'retry_scope': target['id']}
    status = statuses[current]
    reason = session.results.get('cmi.exit')
    explicit_exit = reason in ('time-out', 'timeout', 'normal', 'logout')
    if lessons[index].get('untracked') or explicit_exit or reason != 'suspend' and (status.completed or status.satisfied is False):
        result.update(_transition(clusters, lessons, statuses, attempts, index, skipped, held))
    if (not terminating and '_ended' not in session.results
            or result.get('action') != 'exitAll' or result.get('exhausted')
            or held or not status.completed or any(i not in skipped for i in range(index + 1, len(lessons)))):
        result['progress'] = min(99, progress)
        outcome['completion_status'] = 'incomplete'
    # Closing can end an attempt, but it cannot convert a hold or a
    # required retry into a successful course completion.
    if session.results.get('_exit_all') or (explicit_exit and 'action' not in result):
        result.update(action='exitAll', next=None)
        result.pop('retry_scope', None)
    if clusters[0].get('interactive') and result.get('action') in (None, 'continue'):
        _bounded_choices(result, clusters, lessons, statuses, index, blocked, skipped)
    return result


def _bounded_choices(result, clusters, lessons, statuses, index, blocked, skipped):
    """Constrain manual moves to the active attempt and its mandatory checkpoints."""
    active = lessons[index]
    left, right = 0, len(lessons)
    # Crossing a limited or rule-driven child scope requires its normal exit
    # transition. A manual jump must not reset or avoid a nested counter.
    for group in clusters[1:]:
        if not (group.get('limit') or group.get('exit') or group.get('post')):
            continue
        start, stop = group['start'], group['stop']
        if index < start:
            right = min(right, start)
        elif index >= stop:
            left = max(left, stop)
        else:
            left, right = max(left, start), min(right, stop)
    pending = len(lessons)
    for i, item in enumerate(lessons):
        if i in skipped or item.get('untracked'):
            continue
        status = statuses[item['id']]
        if not status.completed:
            pending = min(pending, i)
        if item.get('limit') or item.get('post'):
            if i < index:
                left = max(left, i + 1)
            else:
                right = min(right, i + 1)
    before = next((i for i in range(index - 1, left - 1, -1) if i not in skipped), None)
    if (before is not None and active['flow'] and not active['forward_only']
            and not lessons[before]['forward_only'] and lessons[before]['id'] not in blocked):
        result['previous'] = lessons[before]['id']
    choices = {item['id']: item for item in result['items']}
    for i in range(left, right):
        candidate = lessons[i]
        key = candidate['id']
        if i == index or key not in choices or key in blocked or not candidate['choice']:
            continue
        if active.get('choice_scopes') and active['choice_scopes'][-1] not in candidate.get('choice_scopes', ()):
            continue
        if (active['forward_only'] or candidate['forward_only']) and not index < i <= pending:
            continue
        choices[key]['available'] = True


def _transition(clusters, lessons, statuses, attempts, index, skipped, held):
    def exhausted(node):
        return 'limit' in node and attempts.get(node['id'], 1) >= node['limit']

    path = [group for group in clusters if group['start'] <= index < group['stop']]
    # Exit rules run from the root down. The first match terminates that whole
    # branch before its descendants can request a conflicting retry.
    for level, group in enumerate(path):
        if post_action(group.get('exit', []), statuses[group['id']], exhausted=exhausted(group)) == 'exit':
            path = path[:level + 1]
            break
    else:
        path.append(lessons[index])

    while path:
        node = path.pop()
        status = statuses[node['id']]
        action = post_action(node.get('post', []), status, exhausted=exhausted(node))
        if action == 'hold':
            return {}
        if action in ('retry', 'retryAll'):
            scope = clusters[0] if action == 'retryAll' else node
            if exhausted(scope):
                return {'action': 'exitAll', 'exhausted': True}
            target = lessons[scope.get('start', index)]
            return {'action': 'retry', 'next': target['id'], 'retry_scope': scope['id']}
        if action == 'exitAll':
            return {'action': 'exitAll'}
        if action == 'exitParent':
            continue
        if 'members' not in node and not status.completed and not node.get('untracked'):
            return {}
        stop = node.get('stop', index + 1)
        while stop in skipped:
            stop += 1
        if path and stop < path[-1]['stop']:
            # A forward-only learner cannot repair a missed prerequisite after
            # leaving its writer. Check every future reader, including after
            # an exitParent that skips intervening activities.
            if held and any(item['id'] in held for item in lessons[:stop]):
                return {}
            return {'action': 'continue', 'next': lessons[stop]['id']}
        # Crossing the end of a cluster also terminates its attempt.
    # Choosing the last lesson first must not charge another root attempt.
    if (clusters[0].get('interactive') and not statuses[clusters[0]['id']].completed
            and any(i not in skipped and not item.get('untracked') and not statuses[item['id']].completed
                    for i, item in enumerate(lessons[:index]))):
        return {}
    return {'action': 'exitAll'}
