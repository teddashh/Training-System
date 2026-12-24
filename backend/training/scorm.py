import json
import mimetypes
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from defusedxml import ElementTree
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import OuterRef
from django.http import FileResponse, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import get_language
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework.decorators import api_view
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import scorm_source, scorm_upload
from .enrollments import check_learning_access
from .i18n import translate
from .models import Course, Enrollment, ScormPackage, ScormSession, User
from .scorm_rollup import can_finish
from .scorm_sequence import (
    activity_data,
    bounded_launch,
    child,
    delivery_controls,
    invalid_sequence,
    navigation,
    ordered_items,
    player_run,
    record_post_condition,
    resolve_sequences,
    select_activity,
    tag,
    text,
)
from .scorm_tracking import duration, launch_context, measure, save_session, time_budget
from .services import audit

MAX_BYTES = 100 * 1024 * 1024
PACKAGE_ORDER = ('-created_at', '-pk')


class SupersededPlayer(APIException):
    status_code = 409

    def __init__(self):
        super().__init__({
            'code': 'scorm_superseded',
            'detail': translate('This lesson has changed or was opened elsewhere. Close the player and reopen the course.'),
        })


def active_package(user, package_id, *, save_progress=False):
    # Upload takes this same lock. Read the current version *after* acquiring it
    # so a late save cannot grant course credit for a retired package.
    course = get_object_or_404(Course.objects.select_for_update(of=('self',)), packages__pk=package_id)
    check_learning_access(user, course, save_progress=save_progress)
    package = course.packages.order_by(*PACKAGE_ORDER).first()
    if not package or package.pk != package_id:
        raise SupersededPlayer()
    return package


def content_packages():
    # Tickets and asset cookies can outlive a replacement. Avoid a lock or an
    # extra round trip per image, script and media segment.
    latest = ScormPackage.objects.filter(course_id=OuterRef('course_id')).order_by(*PACKAGE_ORDER)
    return ScormPackage.objects.select_related('course').filter(pk=latest.values('pk')[:1])


def safe_path(path):
    raw = unquote(path)
    p = PurePosixPath(raw)
    if (
        not raw
        or "\\" in raw
        or "\x00" in raw
        or p.is_absolute()
        or ".." in p.parts
        or ":" in raw
    ):
        raise ValidationError(translate("The package contains an unsafe file path."))
    return p.as_posix()


def _launch_path(root, listing, resource, item, files):
    # Validate every segment before joining. A URL resolver may otherwise silently
    # turn an absolute path or a parent traversal into a different package file.
    base = PurePosixPath()
    for node in (root, listing, resource):
        prefix = node.get('{http://www.w3.org/XML/1998/namespace}base', '')
        if prefix:
            base /= safe_path(prefix)
    parts = urlsplit(resource.get('href', ''))
    if parts.scheme or parts.netloc:
        raise ValidationError(translate("The launch file must be inside the package."))
    path = (base / safe_path(parts.path)).as_posix()
    if path not in files:
        raise ValidationError(translate("The package is missing its launch file."))
    params = item.get('parameters', '').lstrip('?&') if item is not None else ''
    query = '&'.join(value for value in (parts.query, params) if value)
    href = urlunsplit(('', '', quote(path), query, parts.fragment))
    if len(href) > 500:
        raise ValidationError(translate("The package contains an unsafe file path."))

    return href


def _launch_settings(item, modern):
    launch = {'cmi.launch_data': text(child(item, 'datafromlms'))}
    if len(launch['cmi.launch_data']) > 64000:
        raise ValidationError(translate("The manifest is too large."))
    action = text(child(item, 'timelimitaction'))
    if action:
        if action not in ('exit,message', 'exit,no message', 'continue,message', 'continue,no message'):
            raise ValidationError(translate('Invalid SCORM data format.'))
        launch['cmi.time_limit_action' if modern else 'cmi.student_data.time_limit_action'] = action
    if modern:
        sequencing = child(item, 'sequencing')
        objective = child(child(sequencing, 'objectives'), 'primaryobjective')
        passing = text(child(objective, 'minnormalizedmeasure'))
        threshold = child(item, 'completionthreshold')
        progress = threshold.get('minProgressMeasure', text(threshold)).strip() if threshold is not None else ''

        def target(node, flag, value, field, minimum):
            if node is None:
                return
            enabled = node.get(flag)
            if enabled in ('false', '0') or (enabled is None and not value):
                return
            if enabled not in (None, 'true', '1'):
                raise ValidationError(translate('Invalid SCORM data format.'))
            # Preserve unflagged targets from older exporters. Explicitly
            # enabled measures without a target default to the full scale.
            value = value or '1.0'
            measure(value, minimum, 1)
            launch[field] = value

        target(objective, 'satisfiedByMeasure', passing, 'cmi.scaled_passing_score', -1)
        target(threshold, 'completedByMeasure', progress, 'cmi.completion_threshold', 0)
        limit = child(sequencing, 'limitconditions')
        if limit is not None and limit.get('attemptAbsoluteDurationLimit'):
            maximum = limit.get('attemptAbsoluteDurationLimit').strip()
            duration(maximum, True)
            launch['cmi.max_time_allowed'] = maximum
    else:
        mastery = text(child(item, 'masteryscore'))
        if mastery:
            measure(mastery, 0, 100)
            launch['cmi.student_data.mastery_score'] = mastery
        maximum = text(child(item, 'maxtimeallowed'))
        if maximum:
            duration(maximum, False)
            launch['cmi.student_data.max_time_allowed'] = maximum
    return launch


def _manifest(root, files):
    listing = child(root, 'resources')
    resources = {}
    ids = set()
    for element in listing if listing is not None else []:
        if tag(element) != 'resource':
            continue
        key = element.get('identifier')
        if key in ids:
            invalid_sequence()
        ids.add(key)
        if any(k.rsplit('}', 1)[-1].lower() == 'scormtype' and v.strip().lower() == 'sco'
               for k, v in element.attrib.items()):
            resources[key] = element
    if not resources:
        invalid_sequence()

    organizations = child(root, 'organizations')
    options = [org for org in organizations if tag(org) == 'organization'] if organizations is not None else []
    selected = organizations.get('default') if organizations is not None else None
    if selected:
        options = [org for org in options if org.get('identifier') == selected]
    if (selected and not options) or len(options) > 1:
        invalid_sequence()
    organization = options[0] if options else None
    items = [e for e in organization.iter() if tag(e) == 'item' and e.get('identifierref')] if options else []
    if len(resources) == 1 and items:
        # Older packages list a manual or other non-SCO asset beside the lesson.
        items = [item for item in items if item.get('identifierref') in resources]
        if not items:
            invalid_sequence()
    meta = child(root, 'metadata')
    version = text(child(meta, 'schemaversion')).casefold()
    modern = '2004' in version or version.startswith(('1.3', 'cam 1.3'))

    if organization is not None:
        resolve_sequences(root, organization)
    activities = []
    # Keep ordinary single-SCO launches lightweight, but never skip declared
    # attempt boundaries just because the organization has a single resource.
    sequencing = organization is not None and any(
        tag(node) in ('preconditionrule', 'postconditionrule', 'exitconditionrule')
        or tag(node) == 'limitconditions' and 'attemptLimit' in node.attrib
        for node in organization.iter()
    )
    if len(resources) > 1 or len(items) > 1 or sequencing:
        if organization is None or None in resources:
            invalid_sequence()
        # Include unselected SCOs in the private launch-file guard as well.
        paths = [_launch_path(root, listing, r, None, files) for r in resources.values()]
        leaves, clusters = ordered_items(organization)
        if not modern and (clusters or any('delivery' in details for _, details in leaves)):
            invalid_sequence()
        for node, details in leaves:
            resource = resources.get(details['resource'])
            if resource is None:
                invalid_sequence()
            settings_for_item = _launch_settings(node, modern)
            stops = [{**rule, 'tests': [test[1:] for test in rule['tests']]}
                     for rule in details.get('mapped', ()) if rule['action'] == 'stopForwardTraversal'
                     and all(test[0] == details['id'] for test in rule['tests'])]
            if stops and not can_finish(stops, settings_for_item):
                invalid_sequence()
            if details.get('post') and not can_finish(
                    details['post'], settings_for_item, limit=details.get('limit'), terminal=node is leaves[-1][0]):
                invalid_sequence()
            activities.append({
                **details, 'path': _launch_path(root, listing, resource, node, files),
                'launch': settings_for_item,
            })
        first = activities[0]
        resource = resources[first['resource']]
        item, href, launch = items[0], first['path'], first['launch']
    else:
        resource = next(iter(resources.values()))
        item = items[0] if items else None
        if item is not None and item.get('identifierref') != resource.get('identifier'):
            invalid_sequence()
        href = _launch_path(root, listing, resource, item, files)
        launch = _launch_settings(item, modern)
    general = child(child(meta, 'lom'), 'general')
    title = (text(child(organization, 'title')) or text(child(item, 'title'))
             or text(child(general, 'title')) or 'SCORM course')
    metadata = {
        'description': text(child(general, 'description'))[:2000],
        'language': text(child(general, 'language'))[:100],
        'organization': organization.get('identifier', '')[:200] if organization is not None else '',
        'resource': resource.get('identifier', '')[:200],
    }
    if modern and not activities:
        metadata.update(delivery_controls(item))
    if activities:
        metadata['activities'] = activities
        if clusters:
            metadata.update(clusters=clusters, managed_sequence=True)
        metadata['sco_paths'] = sorted({unquote(urlsplit(path).path) for path in paths})
    return '2004' if modern else '1.2', href, title[:200], {**metadata, 'launch': launch}


def inspect_package(upload, *, manifest=None):
    try:
        archive = zipfile.ZipFile(upload)
    except (zipfile.BadZipFile, OSError):
        raise ValidationError(translate("Upload a valid SCORM ZIP package."))
    files = archive.infolist()
    if len(files) > 2000 or sum(f.file_size for f in files) > MAX_BYTES:
        archive.close()
        raise ValidationError(translate("The package exceeds 100 MB or 2,000 files."))
    seen = set()
    files_on_disk = set()
    try:
        for info in files:
            normalized = safe_path(info.filename)
            if (
                normalized in seen
                or stat.S_ISLNK(info.external_attr >> 16)
                or info.flag_bits & 1
            ):
                raise ValidationError(
                    translate(
                        "Duplicate paths, symbolic links and encrypted files are not allowed."
                    )
                )
            seen.add(normalized)
            if not info.is_dir():
                files_on_disk.add(normalized)
        manifest_info = archive.getinfo("imsmanifest.xml")
        if manifest_info.file_size > 1024 * 1024:
            raise ValidationError(translate("The manifest is too large."))
        root = ElementTree.fromstring(archive.read("imsmanifest.xml"))
        version, href, title, metadata = _manifest(root, files_on_disk)
        if manifest is not None:
            manifest.update(metadata)
        return archive, version, href, title
    except ValidationError:
        archive.close()
        raise
    except Exception as error:
        archive.close()
        raise ValidationError(
            translate("Cannot parse imsmanifest.xml. Check the package format.")
        ) from error


@api_view(["POST"])
@transaction.atomic
def upload_package(request, course_id):
    course = get_object_or_404(Course.objects.select_for_update(), pk=course_id)
    if not scorm_upload(request.user, course):
        raise PermissionDenied(translate("Only administrators can upload trusted company content.")
                               if settings.SCORM_TRUSTED_SAME_ORIGIN else None)
    if course.venue == 'onsite':
        raise ValidationError(translate('On-site courses cannot contain online lesson content. Create a separate course.'))
    if course.lessons.exists():
        raise ValidationError(translate('Create a separate course for SCORM when native lessons already exist.'))
    upload = request.FILES.get("file")
    if not upload or upload.size > MAX_BYTES:
        raise ValidationError(translate("Provide a SCORM ZIP smaller than 100 MB."))
    manifest = {}
    archive, version, launch_path, title = inspect_package(upload, manifest=manifest)
    package = ScormPackage(
        course=course, version=version, launch_path=launch_path, title=title, manifest=manifest
    )
    dest = settings.MEDIA_ROOT / "packages" / str(package.id)
    source = request.FILES.get("source")
    source_path = settings.MEDIA_ROOT / "sources" / (str(package.id) + ".zip")
    try:
        if source:
            if source.size > MAX_BYTES:
                raise ValidationError("Source archive exceeds 100 MB.")
            with zipfile.ZipFile(source) as project_zip:
                if (
                    len(project_zip.infolist()) > 2000
                    or sum(i.file_size for i in project_zip.infolist()) > MAX_BYTES
                ):
                    raise ValidationError("Source archive exceeds extraction limits.")
                for info in project_zip.infolist():
                    safe_path(info.filename)
                project = json.loads(project_zip.read("project.json"))
                if not isinstance(project.get("lessons"), list):
                    raise ValidationError("Invalid Scormly project.")
            source.seek(0)
            source_path.parent.mkdir(parents=True, exist_ok=True)
            with source_path.open("wb") as output:
                for chunk in source.chunks():
                    output.write(chunk)
            package.has_source = True
        dest.mkdir(parents=True)
        for info in archive.infolist():
            target = dest / safe_path(info.filename)
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("wb") as output:
                    shutil.copyfileobj(src, output, 64 * 1024)
        package.save()
    except Exception as error:
        if dest.exists():
            shutil.rmtree(dest)
        source_path.unlink(missing_ok=True)
        raise ValidationError(
            translate("Package extraction failed. No content version was created.")
        ) from error
    finally:
        archive.close()
    audit(
        request.user,
        "scorm.uploaded",
        package.id,
        {"course": course.id, "version": version},
    )
    return Response(
        {"id": str(package.id), "version": version, "title": title}, status=201
    )


@api_view(["GET"])
def download_source(request, course_id):
    course = get_object_or_404(Course, pk=course_id)
    if not scorm_source(request.user, course):
        raise PermissionDenied()
    package = course.packages.order_by(*PACKAGE_ORDER).first()
    if not package or not package.has_source:
        raise ValidationError(translate("This version has no Scormly source project."))
    source_path = settings.MEDIA_ROOT / "sources" / (str(package.id) + ".zip")
    return FileResponse(
        source_path.open("rb"),
        as_attachment=True,
        filename=f"course-{course.id}-project.zip",
        content_type="application/zip",
    )


@api_view(["POST"])
@transaction.atomic
def launch(request, package_id):
    if not isinstance(request.data, dict):
        raise ValidationError(translate('Invalid SCORM data format.'))
    package = active_package(request.user, package_id)
    course = package.course
    from .material_timing import lessons_state
    if lessons_state(course, request.user) != 'open':
        raise PermissionDenied(translate('Lessons are not available now.'))
    enrollment, _ = Enrollment.objects.get_or_create(user=request.user, course=package.course)
    from .enrollments import can_manage_course
    timing = {'server_time': timezone.now(), 'access_ends_at':
              enrollment.session.ends_at if enrollment.session_id and not can_manage_course(request.user, course) else None}
    import secrets

    nonce = secrets.token_urlsafe(24)
    launches = request.session.get("scorm_launches", {})
    activity = ''
    run = player_run(package, request.user, launch=True)
    results = {}
    if run and 'limit' in package.manifest['clusters'][0]:
        activity, results = bounded_launch(package, request, launches.get(str(package.id)), run)
    elif package.manifest.get('activities'):
        previous = launches.get(str(package.id))
        nav = select_activity(package, request, previous if isinstance(previous, dict) else None, run)
        activity = nav['current']
        timing['navigation'] = nav
    elif 'activity' in request.data or 'navigation' in request.data:
        raise PermissionDenied(translate('Invalid player session.'))
    selected = activity_data(package, activity)
    if selected.get('untracked'):
        timing['untracked'] = True
    settings_for_item = selected['launch']
    remaining, used = time_budget(package, request.user, activity=activity, policy=settings_for_item)
    if used:
        results['_before_cs'] = used
    session = ScormSession.objects.create(
        package=package, user=request.user, activity=activity, results=results,
    )
    if run:
        run.session = session
        run.save(update_fields=['session', 'activity_ids', 'pinned_choices'])
        if '_attempts' in results:
            timing['navigation'] = navigation(package, request.user, activity, run=run)
    launches.pop(str(package.id), None)
    launches[str(package.id)] = {'nonce': nonce, 'session': session.pk, 'activity': activity}
    request.session["scorm_launches"] = dict(list(launches.items())[-20:])
    ticket = signing.dumps(
        {
            "package": str(package.id),
            "user": request.user.id,
            "nonce": nonce,
            "time_limit_ms": remaining,
            "activity": activity,
            "session": session.pk,
            "language": "zh-TW" if get_language() == "zh-hant" else get_language(),
        },
        salt="scorm-launch",
    )
    if settings.SCORM_TRUSTED_SAME_ORIGIN:
        # POST keeps the launch capability out of existing host proxy URL logs.
        return Response({
            "url": settings.APP_ORIGIN + settings.SCORM_BASE_PATH + "/launch",
            "ticket": ticket, "nonce": nonce, "origin": settings.APP_ORIGIN,
            **timing,
        })
    return Response(
        {
            "url": settings.SCORM_ORIGIN + "/launch?ticket=" + quote(ticket),
            "nonce": nonce,
            "origin": settings.SCORM_ORIGIN,
            **timing,
        }
    )


@api_view(["POST"])
@transaction.atomic
def commit(request, package_id):
    if not isinstance(request.data, dict):
        raise ValidationError(translate('Invalid SCORM data format.'))
    package = active_package(request.user, package_id, save_progress=True)
    course = package.course
    expected = request.session.get("scorm_launches", {}).get(str(package_id))
    # Sessions issued before the migration contain only the nonce.
    expected_nonce = expected.get('nonce') if isinstance(expected, dict) else expected
    if not expected_nonce or request.data.get("nonce") != expected_nonce:
        raise PermissionDenied(translate("Invalid player session."))
    cmi = request.data.get("cmi")
    if not isinstance(cmi, dict) or len(cmi) > 1000:
        raise ValidationError(translate("SCORM data exceeds the size limit."))
    if any(
        not isinstance(k, str)
        or not k.startswith("cmi.")
        or not isinstance(v, str)
        or len(v) > 64000
        for k, v in cmi.items()
    ):
        raise ValidationError(translate("Invalid SCORM data format."))
    if len(json.dumps(cmi)) > 100000:
        raise ValidationError(translate("SCORM data exceeds the size limit."))
    sessions = ScormSession.objects.filter(package=package, user=request.user)
    if isinstance(expected, dict):
        # A nonce belongs to one browser. A standalone SCO's bookmark is
        # shared across devices, so only its latest launch may replace it.
        if package.manifest.get('activities'):
            sessions = sessions.filter(pk=expected['session'])
        session = sessions.select_for_update().order_by('-pk').first()
        if not session:
            raise PermissionDenied(translate('Invalid player session.'))
        if session.pk != expected['session']:
            raise SupersededPlayer()
    else:
        if sessions.exists():
            raise SupersededPlayer()
        session = ScormSession.objects.create(package=package, user=request.user)
        launches = request.session['scorm_launches']
        launches[str(package_id)] = {'nonce': expected_nonce, 'session': session.pk}
        request.session['scorm_launches'] = launches
    run = player_run(package, request.user, session.pk)
    sequence = request.data.get('sequence', session.sequence + 1)
    if type(sequence) is not int or not 0 < sequence <= 2**53 - 1:
        raise ValidationError(translate('Invalid SCORM data format.'))
    if sequence < session.sequence:
        return Response({'detail': translate('Invalid player session.')}, status=409)
    enrollment = get_object_or_404(
        Enrollment.objects.select_for_update(), user=request.user, course=course,
    )
    extra = {}
    terminated = request.data.get('terminated', True)
    if type(terminated) is not bool:
        raise ValidationError(translate('Invalid SCORM data format.'))
    if run:
        run.session = session
    action = request.data.get('navigation_request')
    discard = action if action in ('abandon', 'abandonAll') else None
    if action is not None and (
        (not discard and action != 'exitAll') or package.version != '2004'
        or request.data.get('terminated') is not True or (discard and cmi)
    ):
        raise ValidationError(translate('Invalid SCORM data format.'))
    if '_abandoned' in session.results and discard != session.results['_abandoned']:
        return Response({'detail': translate('Invalid player session.')}, status=409)
    if discard and '_ended' not in session.results:
        if sequence == session.sequence:
            return Response({'detail': translate('Invalid player session.')}, status=409)
        # Keep the last confirmed snapshot. A discarded buffer must never
        # replace a bookmark, award progress, or execute a post-condition.
        session.results.update(_abandoned=discard, _ended=True)
        session.sequence = sequence
        session.saved_at = timezone.now()
        session.save(update_fields=['results', 'sequence', 'saved_at'])
    if sequence == session.sequence or '_ended' in session.results:
        if session.activity and not discard:
            extra['navigation'] = navigation(package, request.user, session.activity, run=run)
        return Response({
            **extra,
            'saved_at': session.saved_at, 'completed': enrollment.progress == 100,
            'progress': enrollment.progress, 'progress_known': enrollment.progress_known,
        })
    # A wrapper may emit both APIs. Only the package's own edition can award
    # completion or success, including standalone SCOs without a threshold.
    cmi = cmi.copy()
    if package.version == '2004':
        cmi.pop('cmi.core.lesson_status', None)
    else:
        cmi.pop('cmi.completion_status', None)
        cmi.pop('cmi.success_status', None)
    activity = activity_data(package, session.activity)
    if activity.get('untracked'):
        # Retain launch ordering and server-owned attempt counters only.
        session.sequence = sequence
        session.save(update_fields=['sequence'])
        cmi = {}
    else:
        cmi = save_session(session, cmi, sequence, activity['launch'], terminated=terminated,
                           delivery=activity.get('delivery') if request.data.get('terminated') is True else None)
    complete = (
        cmi.get("cmi.core.lesson_status") in ("passed", "completed")
        or cmi.get("cmi.completion_status") == "completed"
    )
    from .scorm_progress import progress_percent
    measured = progress_percent(cmi)
    if session.activity:
        # The runtime removes the timed-out SCO after its final flush, before
        # it can call Terminate. A reload must not grant it a fresh time budget.
        if '_attempts' in session.results and cmi.get('cmi.exit') in ('time-out', 'timeout'):
            terminated = True
        if action == 'exitAll' and '_attempts' in session.results:
            session.results['_exit_all'] = True
        record_post_condition(package, run, session, cmi)
        nav = navigation(package, request.user, session.activity, run=run, terminating=terminated)
        extra['navigation'] = nav
        if '_attempts' in session.results and terminated and nav.get('action'):
            session.results['_ended'] = True
            session.save(update_fields=['results'])
        measured = nav['progress']
        complete = measured == 100
    if activity.get('untracked'):
        return Response({**extra, 'saved_at': None, 'completed': enrollment.progress == 100,
                         'progress': enrollment.progress, 'progress_known': enrollment.progress_known})
    if complete:
        enrollment.progress_known = True
        enrollment.progress = 100
        enrollment.completed_at = enrollment.completed_at or timezone.now()
    elif enrollment.progress < 100:
        if measured is not None:
            previous = enrollment.progress if enrollment.progress_known else 0
            enrollment.progress = max(previous, min(measured, 99))
            enrollment.progress_known = True
        elif enrollment.progress <= 1:
            enrollment.progress = 1
            enrollment.progress_known = False
    enrollment.save()
    return Response(
        {**extra, "saved_at": timezone.now(), "completed": enrollment.progress == 100, "progress": enrollment.progress, "progress_known": enrollment.progress_known}
    )


def protected_headers(response):
    response["Content-Security-Policy"] = (
        f"frame-ancestors 'self' {settings.APP_ORIGIN}; object-src 'none'; base-uri 'self'"
    )
    response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = "no-store"
    return response


@xframe_options_exempt
def content_launch(request):
    if request.headers.get("X-Training-Content-Path") == "1" and not settings.SCORM_TRUSTED_SAME_ORIGIN:
        return HttpResponseForbidden("Same-origin content is disabled.")
    try:
        payload = signing.loads(
            (request.POST if settings.SCORM_TRUSTED_SAME_ORIGIN else request.GET).get("ticket", ""),
            salt="scorm-launch", max_age=120
        )
    except signing.BadSignature:
        return HttpResponseForbidden("Launch ticket expired or invalid.")
    package = content_packages().filter(pk=payload["package"]).first()
    if not package:
        return HttpResponseForbidden("Content access denied.")
    learner = get_object_or_404(User, pk=payload["user"], is_active=True)
    try:
        check_learning_access(learner, package.course)
        run = player_run(package, learner, payload.get('session'), content=True)
        activity = payload.get('activity', '')
        selected = activity_data(package, activity)
        nav = navigation(package, learner, activity, run=run) if activity else None
    except PermissionDenied:
        return HttpResponseForbidden("Content access denied.")
    cmi = launch_context(package, learner, payload.get('language', 'en'), activity=activity, policy=selected['launch'])
    if selected.get('untracked'):
        cmi.update({'cmi.credit': 'no-credit', 'cmi.core.credit': 'no-credit'})
    config = json.dumps(
        {
            "untracked": selected.get('untracked', False),
            "cmi": cmi,
            "origin": settings.APP_ORIGIN,
            "nonce": payload["nonce"],
            "time_limit_ms": payload.get("time_limit_ms"),
            "navigation": nav,
            "version": package.version,
            "src": settings.SCORM_BASE_PATH + "/packages/" + str(package.id) + "/" + selected['path'],
        }
    ).replace("<", "\\u003c")
    runtime = (Path(__file__).parent / "scorm_runtime.js").read_text()
    response = HttpResponse(
        '<!doctype html><html><head><meta charset="utf-8"><title>SCORM Player</title>'
        "<style>html,body,iframe{margin:0;width:100%;height:100%;border:0;display:block}body{overflow:hidden}</style></head>"
        f"<body><script>const CONFIG={config};\n{runtime}</script>"
        '<iframe id="sco" title="Course content" sandbox="allow-scripts allow-same-origin allow-forms allow-downloads"></iframe>'
        '<script>document.getElementById("sco").src=CONFIG.src;</script></body></html>'
    )
    cookie = signing.dumps({
        "package": str(package.id), "user": learner.pk, "activity": activity, "session": payload.get("session"),
    }, salt="scorm-content")
    response.set_cookie(
        "scorm_access_" + str(package.id),
        cookie,
        path=settings.SCORM_BASE_PATH + "/packages/" + str(package.id) + "/",
        max_age=8 * 3600,
        httponly=True,
        secure=not settings.DEBUG,
        samesite="Lax",
    )
    return protected_headers(response)


@xframe_options_exempt
def content_file(request, package_id, path):
    if request.headers.get("X-Training-Content-Path") == "1" and not settings.SCORM_TRUSTED_SAME_ORIGIN:
        return HttpResponseForbidden("Same-origin content is disabled.")
    try:
        cookie = request.COOKIES.get("scorm_access_" + str(package_id), "")
        payload = signing.loads(cookie, salt="scorm-content", max_age=8 * 3600)
        if payload["package"] != str(package_id):
            raise signing.BadSignature()
        learner = User.objects.filter(pk=payload.get("user"), is_active=True).first()
        package = content_packages().filter(pk=package_id).first()
        if not learner or not package:
            raise signing.BadSignature()
        check_learning_access(learner, package.course)
        player_run(package, learner, payload.get('session'), content=True)
        relative = safe_path(path)
        if relative in package.manifest.get('sco_paths', []):
            active_path = activity_data(package, payload.get('activity', ''))['path']
            if relative != unquote(urlsplit(active_path).path):
                raise PermissionDenied()
    except (signing.BadSignature, PermissionDenied, ValidationError, KeyError):
        return HttpResponseForbidden("Content access denied.")
    root = (settings.MEDIA_ROOT / "packages" / str(package_id)).resolve()
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return HttpResponse(status=404)
    if target.suffix.lower() in (".html", ".htm"):
        # Access was checked above; documents only, so assets add no queries.
        from .attendance import record_content_access
        record_content_access(learner, package.course)
    return protected_headers(
        FileResponse(
            target.open("rb"),
            content_type=mimetypes.guess_type(target)[0] or "application/octet-stream",
        )
    )
