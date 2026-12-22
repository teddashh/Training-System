import json
import mimetypes
import shutil
import stat
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit

from defusedxml import ElementTree
from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import FileResponse, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import get_language
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from .access import scorm_source, scorm_upload
from .enrollments import check_learning_access
from .i18n import translate
from .models import Course, Enrollment, ScormPackage, ScormState, User
from .services import audit

MAX_BYTES = 100 * 1024 * 1024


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


def inspect_package(upload):
    try:
        archive = zipfile.ZipFile(upload)
    except (zipfile.BadZipFile, OSError):
        raise ValidationError(translate("Upload a valid SCORM ZIP package."))
    files = archive.infolist()
    if len(files) > 2000 or sum(f.file_size for f in files) > MAX_BYTES:
        archive.close()
        raise ValidationError(translate("The package exceeds 100 MB or 2,000 files."))
    seen = set()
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
        manifest_info = archive.getinfo("imsmanifest.xml")
        if manifest_info.file_size > 1024 * 1024:
            raise ValidationError(translate("The manifest is too large."))
        root = ElementTree.fromstring(archive.read("imsmanifest.xml"))
        resources = [
            r
            for r in root.iter()
            if r.tag.split("}")[-1] == "resource"
            and any(
                k.split("}")[-1].lower() == "scormtype" and v.lower() == "sco"
                for k, v in r.attrib.items()
            )
        ]
        if len(resources) != 1:
            raise ValidationError(
                translate(
                    "Only single-SCO packages are supported. Re-export multi-SCO or SCORM 2004 sequencing packages as a single SCO."
                )
            )
        href = resources[0].get("href", "")
        parts = urlsplit(href)
        if parts.scheme or parts.netloc:
            raise ValidationError(
                translate("The launch file must be inside the package.")
            )
        path = safe_path(parts.path)
        if path not in seen:
            raise ValidationError(translate("The package is missing its launch file."))
        version = next(
            (
                e.text or ""
                for e in root.iter()
                if e.tag.split("}")[-1] == "schemaversion"
            ),
            "1.2",
        )
        title = next(
            (e.text or "" for e in root.iter() if e.tag.split("}")[-1] == "title"),
            "SCORM course",
        )
        return (
            archive,
            (
                "2004"
                if "2004" in version
                or version.strip().casefold().startswith(("1.3", "cam 1.3"))
                else "1.2"
            ),
            href,
            title[:200],
        )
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
    upload = request.FILES.get("file")
    if not upload or upload.size > MAX_BYTES:
        raise ValidationError(translate("Provide a SCORM ZIP smaller than 100 MB."))
    archive, version, launch_path, title = inspect_package(upload)
    package = ScormPackage(
        course=course, version=version, launch_path=launch_path, title=title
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
    package = course.packages.order_by("-created_at").first()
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
    package = get_object_or_404(
        ScormPackage.objects.select_related("course"), pk=package_id
    )
    course = Course.objects.select_for_update().get(pk=package.course_id)
    check_learning_access(request.user, course)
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
    launches[str(package.id)] = nonce
    request.session["scorm_launches"] = dict(list(launches.items())[-20:])
    ticket = signing.dumps(
        {
            "package": str(package.id),
            "user": request.user.id,
            "nonce": nonce,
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
    package = get_object_or_404(
        ScormPackage.objects.select_related("course"), pk=package_id
    )
    course = Course.objects.select_for_update().get(pk=package.course_id)
    check_learning_access(request.user, course, save_progress=True)
    expected = request.session.get("scorm_launches", {}).get(str(package_id))
    if not expected or request.data.get("nonce") != expected:
        raise PermissionDenied(translate("Invalid player session."))
    cmi = request.data.get("cmi")
    if not isinstance(cmi, dict) or len(json.dumps(cmi)) > 100000 or len(cmi) > 1000:
        raise ValidationError(translate("SCORM data exceeds the size limit."))
    if any(
        not isinstance(k, str)
        or not k.startswith("cmi.")
        or not isinstance(v, str)
        or len(v) > 64000
        for k, v in cmi.items()
    ):
        raise ValidationError(translate("Invalid SCORM data format."))
    with transaction.atomic():
        ScormState.objects.update_or_create(
            user=request.user, package=package, defaults={"cmi": cmi}
        )
        enrollment = Enrollment.objects.select_for_update().get(
            user=request.user, course=package.course
        )
        complete = (
            cmi.get("cmi.core.lesson_status") in ("passed", "completed")
            or cmi.get("cmi.completion_status") == "completed"
        )
        from .scorm_progress import progress_percent
        measured = progress_percent(cmi)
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
        {"saved_at": timezone.now(), "completed": enrollment.progress == 100, "progress": enrollment.progress, "progress_known": enrollment.progress_known}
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
    package = get_object_or_404(ScormPackage.objects.select_related("course"), pk=payload["package"])
    learner = get_object_or_404(User, pk=payload["user"], is_active=True)
    try:
        check_learning_access(learner, package.course)
    except PermissionDenied:
        return HttpResponseForbidden("Content access denied.")
    learner_name = learner.display_name or learner.get_full_name() or learner.username
    state = ScormState.objects.filter(package=package, user_id=payload["user"]).first()
    cmi = state.cmi.copy() if state else {}
    cmi.update(
        {
            "cmi.core.student_id": str(payload["user"]),
            "cmi.learner_id": str(payload["user"]),
            "cmi.core.student_name": learner_name,
            "cmi.learner_name": learner_name,
            "cmi.core.entry": "resume" if state else "ab-initio",
            "cmi.entry": "resume" if state else "ab-initio",
            "cmi.student_preference.language": payload.get("language", "en"),
            "cmi.learner_preference.language": payload.get("language", "en"),
        }
    )
    config = json.dumps(
        {
            "cmi": cmi,
            "origin": settings.APP_ORIGIN,
            "nonce": payload["nonce"],
            "src": settings.SCORM_BASE_PATH + "/packages/" + str(package.id) + "/" + package.launch_path,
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
    cookie = signing.dumps({"package": str(package.id), "user": learner.pk}, salt="scorm-content")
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
        package = ScormPackage.objects.select_related("course").filter(pk=package_id).first()
        if not learner or not package:
            raise signing.BadSignature()
        check_learning_access(learner, package.course)
        relative = safe_path(path)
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
