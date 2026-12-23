"""SCORM 2004 rollup on the selected activity tree, from leaves to root."""
import re
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import pairwise


@dataclass(frozen=True)
class Outcome:
    progress: int
    completed: bool | None
    satisfied: bool | None
    measure: Decimal | None
    attempted: bool
    limit_exceeded: bool = False


def leaf_outcome(progress, passed, completion, success, score, attempted):
    measure = None
    if score is not None and re.fullmatch(r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)', str(score)):
        candidate = Decimal(str(score))
        if -1 <= candidate <= 1:
            measure = candidate
    return Outcome(
        progress, True if progress == 100 else False if completion == 'incomplete' else None,
        True if passed else False if success == 'failed' else None, measure, attempted,
    )


def _facts(child):
    return {
        'completed': child.completed, 'satisfied': child.satisfied,
        'activityProgressKnown': child.completed is not None, 'objectiveStatusKnown': child.satisfied is not None,
        'objectiveMeasureKnown': child.measure is not None, 'attempted': child.attempted,
        'attemptLimitExceeded': child.limit_exceeded,
    }


def combine_conditions(mode, values):
    """Three-valued logic keeps missing evidence distinct from failure."""
    if mode == 'all':
        return False if False in values else None if None in values else True
    return True if True in values else None if None in values else False


def _matches(rule, child):
    facts = _facts(child)
    values = [None if facts[key] is None else facts[key] != negate for key, negate in rule['tests']]
    return combine_conditions(rule['combine'], values)


def _applies(rule, children):
    results = [_matches(rule, child) for child in children]
    count = results.count(True)
    mode = rule['set']
    if mode == 'all':
        return count == len(children)
    if mode == 'any':
        return count > 0
    if mode == 'none':
        return results.count(False) == len(children)
    if mode == 'atLeastCount':
        return count >= rule['minimum']
    return count >= Decimal(rule['minimum']) * len(children)


def _status(rules, children, field, negative):
    if not children:
        return None
    relevant = [rule for rule in rules if rule['action'] in (field, negative)]
    if not relevant:
        states = [getattr(child, field) for child in children]
        return False if False in states else None if None in states else True
    # A custom rule set replaces the defaults only for the respective status.
    matches = {rule['action'] for rule in relevant if _applies(rule, children)}
    return False if negative in matches else True if field in matches else None


def _prior_result(group, key, result, history, capture):
    """Use prior child summaries only for their parent, never for current SCO access."""
    prior = history.get(key, {}) if history else {}
    kept = {}
    if group.get('prior_progress'):
        if not result.attempted and 'progress' in prior:
            result = replace(result, progress=prior['progress'], completed=prior['completed'])
        if result.attempted or 'progress' in prior:
            kept.update(progress=result.progress, completed=result.completed)
    if group.get('prior_objective'):
        if result.satisfied is None and 'satisfied' in prior:
            result = replace(result, satisfied=prior['satisfied'])
        if result.measure is None and 'measure' in prior:
            result = replace(result, measure=Decimal(prior['measure']))
        if result.measure is not None:
            kept['measure'] = str(result.measure)
        if result.satisfied is not None:
            kept['satisfied'] = result.satisfied
    if kept and capture is not None:
        capture[key] = kept
    return result


def rollup(clusters, lessons, snapshots, *, attempts=None, history=None, capture=None):
    policies = {node['id']: node.get('rollup', {}) for node in [*clusters, *lessons]}
    unknown = Outcome(0, None, None, None, False)
    results = {item['id']: snapshots.get(item['id'], unknown) for item in lessons}
    limits = {node['id']: node['limit'] for node in [*clusters, *lessons] if 'limit' in node} if attempts is not None else {}
    for group in reversed(clusters):
        members = []
        retain = group.get('prior_progress') or group.get('prior_objective')
        for key in group['members']:
            result = results.get(key)
            if result is None:
                continue
            if key in limits and result.attempted and attempts.get(key, 1) >= limits[key]:
                result = replace(result, limit_exceeded=True)
            if retain:
                result = _prior_result(group, key, result, history, capture)
            members.append((result, policies[key]))
        if not members:
            continue
        policy = policies[group['id']]
        rules = policy.get('rules', [])
        tracked = [result for result, config in members if config.get('completion', True)]
        objectives = [result for result, config in members if config.get('objective', True)]
        scores = [(result.measure, Decimal(config.get('weight', '1'))) for result, config in members
                  if result.measure is not None]
        total = sum(weight for _, weight in scores)
        measure = sum(value * weight for value, weight in scores) / total if total else None
        completed = _status(rules, tracked, 'completed', 'incomplete')
        if 'threshold' in policy:
            satisfied = measure >= Decimal(policy['threshold']) if measure is not None else None
        else:
            satisfied = _status(rules, objectives, 'satisfied', 'notSatisfied')
        average = sum(result.progress for result in tracked) // len(tracked) if tracked else 0
        results[group['id']] = Outcome(100 if completed else min(99, average), completed, satisfied, measure,
                                       any(result.attempted for result, _ in members))
    root = results[clusters[0]['id']]
    return root.progress, {
        'completion_status': {None: 'unknown', False: 'incomplete', True: 'completed'}[root.completed],
        'success_status': {None: 'unknown', False: 'failed', True: 'passed'}[root.satisfied],
        'score_scaled': float(root.measure) if root.measure is not None else None,
    }, results


def condition_value(outcome, name, negate, threshold, *, exhausted=False):
    if threshold is not None:
        if outcome.measure is None:
            return None
        if name == 'objectiveMeasureLessThan':
            value = outcome.measure < Decimal(threshold)
        else:
            value = outcome.measure > Decimal(threshold)
    elif name == 'always':
        value = True
    elif name == 'attemptLimitExceeded':
        value = exhausted
    else:
        value = _facts(outcome)[name]
    return None if value is None else value != negate


def post_action(rules, outcome, *, exhausted=False):
    """Return the first matching action or hold when required evidence is missing."""
    if outcome is None or not outcome.attempted:
        return None
    for rule in rules:
        values = [condition_value(outcome, *test, exhausted=exhausted) for test in rule['tests']]
        matched = combine_conditions(rule['combine'], values)
        if matched:
            return rule['action']
        if matched is None and rule['action'] not in ('continue', 'exit'):
            return 'hold'
    return None


def can_finish(rules, policy, *, limit=None, terminal=False):
    """Check threshold boundaries and each interval for at least one successful exit."""
    tests = [test for rule in rules for test in rule['tests']]
    if len(tests) > 32:
        return False
    cuts = {Decimal(-1), Decimal(1)}
    cuts.update(Decimal(threshold) for _, _, threshold in tests if threshold is not None)
    target = policy.get('cmi.scaled_passing_score')
    if target is not None:
        cuts.add(Decimal(target))
    bounds = sorted(cuts)
    scores = [*bounds, *((a + b) / 2 for a, b in pairwise(bounds))]
    for score in scores:
        statuses = [score >= Decimal(target)] if target is not None else [True, False]
        for passed in statuses:
            for exhausted in ((False, True) if limit and limit > 1 else (limit == 1,)):
                action = post_action(rules, Outcome(100, True, passed, score, True), exhausted=exhausted)
                if action in (None, 'continue') or terminal and action in ('exitAll', 'exitParent'):
                    return True
    return False
