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


def _matches(rule, child):
    facts = _facts(child)
    # Negation cannot convert an unknown outcome into a passing condition.
    values = [None if facts[key] is None else facts[key] != negate for key, negate in rule['tests']]
    if rule['combine'] == 'all':
        return False if False in values else None if None in values else True
    return True if True in values else None if None in values else False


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


def rollup(clusters, lessons, snapshots, *, attempts=None):
    policies = {node['id']: node.get('rollup', {}) for node in [*clusters, *lessons]}
    unknown = Outcome(0, None, None, None, False)
    results = {item['id']: snapshots.get(item['id'], unknown) for item in lessons}
    limits = {node['id']: node['limit'] for node in [*clusters, *lessons] if 'limit' in node} if attempts is not None else {}
    for group in reversed(clusters):
        members = []
        for key in group['members']:
            result = results.get(key)
            if result is None:
                continue
            if key in limits and result.attempted and attempts.get(key, 1) >= limits[key]:
                result = replace(result, limit_exceeded=True)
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


def post_action(rules, outcome, *, exhausted=False):
    """Return the first matching action or hold when required evidence is missing."""
    if outcome is None or not outcome.attempted:
        return None
    facts = {**_facts(outcome), 'always': True, 'attemptLimitExceeded': exhausted}
    for rule in rules:
        values = []
        for name, negate, threshold in rule['tests']:
            if threshold is not None:
                if outcome.measure is None:
                    value = None
                elif name == 'objectiveMeasureLessThan':
                    value = outcome.measure < Decimal(threshold)
                else:
                    value = outcome.measure > Decimal(threshold)
            else:
                value = facts[name]
            values.append(None if value is None else value != negate)
        if (rule['combine'] == 'all' and False in values) or (rule['combine'] == 'any' and True not in values and None not in values):
            continue
        if None in values and not (rule['combine'] == 'any' and True in values):
            if rule['action'] not in ('continue', 'exit'):
                return 'hold'
            continue
        return rule['action']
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
