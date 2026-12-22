"""Preview and apply the same participant and course changes in one transaction."""
import csv
import io

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from .access import manages_course
from .admission import REASONS, completion_evidence, missing_requirement
from .course_sessions import occupied, released
from .i18n import translate
from .models import Course, Enrollment, User
from .serializers import UserSerializer
from .services import audit, identity_for_user


def read_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')), strict=True)
    try:
        headers = [key.strip().lower() for key in reader.fieldnames or ()]
        reader.fieldnames = headers
        required = {'firstname', 'lastname', 'email'} if {'firstname', 'lastname'} & set(headers) else {'username'}
        allowed = {'username', 'email', 'remove'}
        if 'firstname' in required:
            allowed.update({'firstname', 'lastname', 'password', 'institute', 'department', 'roll_no'})
        else:
            allowed.update({'employee_id', 'display_name', 'department', 'employment'})
        if len(set(headers)) != len(headers) or not required.issubset(headers) or set(headers) - allowed:
            raise ValidationError(translate('CSV needs a username column or firstname, lastname and email. Use only supported columns.'))
        rows = []
        for row in reader:
            rows.append(row)
            if len(rows) > 500:
                break
    except csv.Error:
        raise ValidationError(translate('The CSV file is malformed.'))
    if not 1 <= len(rows) <= 500:
        raise ValidationError(translate('Import between 1 and 500 participants at a time.'))
    return rows


def participant(row, course):
    if None in row or any(v is None for v in row.values()):
        raise ValidationError(translate('The number of CSV values does not match the header.'))
    values = {k: v.strip() for k, v in row.items()}
    action = values.pop('remove', '').lower()
    if action not in ('', 'false', 'true'):
        raise ValidationError(translate('Use true or false for remove.'))
    removing = action == 'true'
    if removing and not course:
        raise ValidationError(translate('Select a course for enrollment changes.'))
    if values.pop('password', ''):
        raise ValidationError(translate('Remove passwords from the CSV before importing.'))
    if 'firstname' in values:
        if not all(values[key] for key in ('firstname', 'lastname', 'email')):
            raise ValidationError(translate('Enter a first name, last name and email.'))
        values['display_name'] = values.pop('firstname') + ' ' + values.pop('lastname')
        values['employee_id'] = values.pop('roll_no', '')
        values['department'] = ' / '.join(filter(None, (values.pop('institute', ''), values.get('department'))))
    elif not values['username']:
        raise ValidationError(translate('Enter a username.'))

    if course:
        # Every supplied sign-in identifier must name the same account. Never
        # update existing profiles, or let an email collision redirect a removal.
        identifiers = {key: values[key] for key in ('username', 'email', 'employee_id') if values.get(key)}
        query = Q()
        for value in identifiers.values():
            query |= Q(username__iexact=value) | Q(email__iexact=value) | Q(employee_id__iexact=value)
        matches = list(User.objects.filter(query).order_by('pk')[:2])
        if matches:
            person = matches[0]
            if len(matches) != 1 or any((getattr(person, key) or '').casefold() != value.casefold()
                                        for key, value in identifiers.items()):
                raise ValidationError(translate('The sign-in identifiers do not match one account.'))
            if not person.is_active and not removing:
                raise ValidationError(translate('Select active participants.'))
            return person, removing, False
        if removing:
            raise ValidationError(translate('The participant to remove was not found.'))

    values['username'] = values.get('username') or values['email']
    values['employee_id'] = values.get('employee_id') or None
    values['employment'] = values.get('employment') or 'employee'
    serializer = UserSerializer(data={**values, 'role': 'learner'})
    serializer.is_valid(raise_exception=True)
    user = serializer.save()
    identity_for_user(user)
    return user, False, True


def update_enrollments(actor, course, session, people, changes, errors, notify):
    from .notifications import enrollment_notification
    current = {row.user_id: row for row in course.enrollments.filter(user_id__in=people)}
    evidence = completion_evidence(list(people), course.prerequisite_id) if course.prerequisite_id else {}
    updates = []
    now = timezone.now()
    # Calculate final occupancy before any seat is written. CSV order must
    # never determine whether an otherwise valid replacement is accepted.
    available = session.capacity - occupied(session) if session else None
    new_seats = []
    for key, (index, person, removing) in people.items():
        row = current.get(key)
        if row and row.session_id and (not session or row.session_id != session.pk):
            errors.append({'row': index, 'message': translate('This participant is registered for another session.')})
            continue
        status = 'removed' if removing else 'approved'
        if row and row.status == status and (not session or row.session_id == session.pk):
            changes['unchanged'] += 1
            continue
        if not removing:
            reason = missing_requirement(course, person, evidence)
            if reason:
                errors.append({'row': index, 'message': translate(REASONS[reason])})
                continue
        if session:
            holds_seat = row and row.session_id == session.pk and row.status in ('approved', 'pending')
            if holds_seat and removing:
                available += 1
            elif not holds_seat and not removing:
                new_seats.append(index)
        changes['removed' if removing else 'enrolled'] += 1
        updates.append((index, row or Enrollment(course=course, user=person), status))
    if session:
        errors.extend({'row': index, 'message': translate('No seats left')} for index in new_seats[max(available, 0):])
    if errors:
        return
    for _, row, status in updates:
        previous = row.status if row.pk else None
        row.reviewed_by, row.reviewed_at = actor, now
        row.review_note = translate('Removed by participant import.') if status == 'removed' else ''
        row.status, row.session = status, session
        row.revision += 1
        if status == 'approved' and not row.requested_at:
            row.requested_at = now
        row.save()
        audit(actor, 'enrollment.' + status, row.pk, {
            'course': course.pk, 'user': row.user_id, 'session': row.session_id, 'previous_status': previous,
            'source': 'participant_import',
        })
        if notify and released(course, now):
            event = 'Enrollment removed' if status == 'removed' else 'You are registered'
            changes['notified'] += int(bool(enrollment_notification(row, actor, event)))


@transaction.atomic
def import_rows(actor, data):
    rows = read_csv(data['csv'])
    course = session = None
    if data.get('course'):
        course = get_object_or_404(Course.objects.select_for_update(), pk=data['course'])
        if not manages_course(actor, course):
            raise PermissionDenied()
        if course.delivery_mode == 'scheduled':
            if not data.get('session'):
                raise ValidationError(translate('Choose a session before enrolling.'))
            session = get_object_or_404(course.sessions, pk=data['session'])
            if session.cancelled or session.ends_at <= timezone.now():
                raise ValidationError(translate('This session is cancelled or has ended.'))
        elif data.get('session'):
            raise ValidationError(translate('Choose an available session.'))
    elif data.get('session') or data['notify']:
        raise ValidationError(translate('Select a course for enrollment changes.'))

    errors, people = [], {}
    changes = {'created': 0, 'enrolled': 0, 'removed': 0, 'unchanged': 0, 'notified': 0}
    for index, row in enumerate(rows, start=2):
        try:
            with transaction.atomic():
                person, removing, created = participant(row, course)
                if person.pk in people:
                    raise ValidationError(translate('Listed twice'))
                people[person.pk] = (index, person, removing)
                if created:
                    changes['created'] += 1
                    if data['apply']:
                        audit(actor, 'user.imported', person.pk)
        except ValidationError as exc:
            detail = exc.detail
            errors.append({'row': index, 'message': detail[0] if isinstance(detail, list) and len(detail) == 1 else detail})
        except IntegrityError:
            errors.append({'row': index, 'message': translate('This sign-in identifier is already in use.')})
    if course:
        update_enrollments(actor, course, session, people, changes, errors, data['apply'] and data['notify'])
    if errors or not data['apply']:
        transaction.set_rollback(True)
    result = {'valid': not errors, 'count': len(rows), 'applied': data['apply'] and not errors, 'errors': errors}
    if course and not errors:
        result['changes'] = changes
    return result
