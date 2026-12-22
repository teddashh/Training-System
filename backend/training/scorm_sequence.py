"""Compile a bounded, deterministic activity order and enforce it at each launch."""

import re

from rest_framework.exceptions import PermissionDenied, ValidationError

from .i18n import translate
from .models import ScormState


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


def ordered_items(organization):
    """A leaf may depend only on earlier leaves. This also prevents cycles."""
    leaves = []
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
            supported = {'controlmode'} if children else {'objectives', 'sequencingrules', 'limitconditions', 'controlmode'}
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
        prerequisites = child(node, 'prerequisites')
        if children:
            if node.get('identifierref') or prerequisites is not None:
                invalid_sequence()
            path = trail + [title] if node is not organization else trail
            for nested in children:
                visit(nested, path, choice, flow, forward)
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
        prior.add(identifier)

    visit(organization, [])
    if len(leaves) < 2:
        invalid_sequence()
    return leaves


def activity_data(package, key):
    if not key and not package.manifest.get('activities'):
        return {'path': package.launch_path, 'launch': package.manifest.get('launch', {})}
    for activity in package.manifest.get('activities', []):
        if key == activity['id']:
            return activity
    raise PermissionDenied(translate('Invalid player session.'))


def navigation(package, user, current=None):
    """Build the same permission set for the API, player and post-save responses."""
    lessons = package.manifest['activities']
    states = ScormState.objects.filter(package=package, user=user).values_list('activity', 'progress', 'satisfied')
    progress, passed = {}, set()
    for key, percent, satisfied in states:
        progress[key] = percent
        if satisfied:
            passed.add(key)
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
        if not unlocked[i] or not item['choice']:
            return False
        return index < i <= first_pending if item['forward_only'] or active['forward_only'] else True

    items = [{
        'id': item['id'], 'title': item['title'], 'trail': item['trail'],
        'completed': progress.get(item['id']) == 100,
        'available': available(i, item),
    } for i, item in enumerate(lessons)]
    total = sum(progress.get(item['id'], 0) for item in lessons) // len(lessons)
    return {'current': active['id'], 'next': next_id, 'previous': previous, 'items': items, 'progress': total}


def select_activity(package, request, previous):
    requested = request.data.get('activity')
    operation = request.data.get('navigation', 'choice')
    if requested is None and 'navigation' not in request.data:
        return navigation(package, request.user)
    if not previous or previous.get('nonce') != request.data.get('nonce') or not previous.get('activity'):
        raise PermissionDenied(translate('Invalid player session.'))
    source = navigation(package, request.user, previous['activity'])
    if operation == 'choice':
        allowed = [item['id'] for item in source['items'] if item['available']]
    elif operation in ('continue', 'previous'):
        allowed = [source['next' if operation == 'continue' else 'previous']]
    else:
        allowed = []
    if not isinstance(requested, str) or requested not in allowed:
        raise PermissionDenied(translate('Invalid player session.'))
    return navigation(package, request.user, requested)
