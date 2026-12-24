#!/usr/bin/env python3
"""Import generated original courses and exams as unpublished drafts with record-based resume.

Uses a protected Playwright storage-state file from an existing administrator
session. The record file stores created IDs after each operation; never match or
overwrite an unrelated course by title. A matching unrecorded title stops the import
for operator review; concurrent imports still require coordination. No assignments or notifications are sent.
"""
import argparse
import hashlib
import json
import os
import secrets
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def refuse_existing_title(request, endpoint, title):
    matches = [row for row in request(endpoint) if row["title"] == title]
    if matches:
        ids = ", ".join(str(row["id"]) for row in matches)
        raise SystemExit(f"Refusing to create {endpoint.rstrip('/')} {title!r}: existing IDs {ids}; "
                         "review the import record before continuing")


def create_if_no_title(request, endpoint, title, data):
    refuse_existing_title(request, endpoint, title)
    return request(endpoint, 'POST', data)


def final_links(catalog, exams, record, enabled):
    # Older receipts predate this option and always describe standalone exams.
    if record.get('link_finals', False) is not enabled:
        raise SystemExit('Resume with the same --link-finals setting as the original import.')
    if not enabled:
        return set()
    if any('course_key' in exam for exam in exams):
        raise SystemExit('--link-finals applies only to the original collection.')
    course_keys = {course['key'] for course in catalog}
    exam_keys = {exam['key'] for exam in exams}
    if len(course_keys) != len(catalog) or len(exam_keys) != len(exams):
        raise SystemExit('Duplicate catalog or exam keys prevent a one-to-one match.')
    # Developer syllabi span several independent courses. Never attach a whole
    # syllabus to one lesson, or silently broaden another paper's audience.
    standalone = {'git-and-delivery-security', 'api-security', 'web-application-security'}
    linked = exam_keys - standalone
    if linked - course_keys:
        raise SystemExit(f'Missing course for final: {sorted(linked - course_keys)}')
    return linked


def exam_payload(item, courses, teams_course, *, link=False):
    data = {k: v for k, v in item.items() if k not in ('key', 'course_key')}
    key = item.get('course_key')
    if key:
        data['course'] = teams_course if key == 'existing-teams' else next(r['id'] for r in courses if r['key'] == key)
        assert data['course']
        # Linked operations templates keep instructor notes in the source pack.
        # Original finals carry learner-facing explanations into the editor.
        data['questions'] = [{k: v for k, v in q.items() if k != 'explanation'} for q in item['questions']]
    elif link:
        course_id = next(r['id'] for r in courses if r['key'] == item['key'])
        data.update(courses=[course_id], audience='course', release_after_completion=True, published=False)
    data['shuffle_questions'] = True
    data['shuffle_options'] = True
    return data


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', required=True, help='Application URL including /training when mounted')
    parser.add_argument('--auth', required=True, type=Path)
    parser.add_argument('--packages', required=True, type=Path)
    parser.add_argument('--record', required=True, type=Path)
    parser.add_argument('--expected-admin', required=True, type=int)
    parser.add_argument('--expected-courses', type=int, default=60)
    parser.add_argument('--expected-exams', type=int, default=20)
    parser.add_argument('--teams-course', type=int)
    parser.add_argument('--link-finals', action='store_true', help=(
        'Original collection only. Link 17 matching draft exams to enrolled learners after course completion. '
        'The 3 developer exams span courses and stay standalone. Repeat this option when resuming.'))
    args = parser.parse_args()
    assert args.auth.stat().st_mode & 0o077 == 0, 'Authentication file must be private'
    base = args.url.rstrip('/')
    parsed = urlsplit(base)
    assert parsed.scheme in ('https', 'http') and not parsed.username and not parsed.query
    cookies = json.loads(args.auth.read_text())['cookies']
    csrf = next(c['value'] for c in cookies if c['name'] in ('training_csrf', '__Host-training_csrf'))
    headers = {'Cookie': '; '.join(c['name']+'='+c['value'] for c in cookies), 'X-CSRFToken': csrf,
               'Origin': parsed.scheme+'://'+parsed.netloc, 'Referer': base+'/'}
    # Internal deployment endpoint: do not forward authenticated requests to a proxy.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw): return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def request(path, method='GET', data=None, content_type='application/json'):
        body = data if isinstance(data, bytes) else json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base+'/api/'+path, data=body, method=method, headers={**headers, 'Content-Type':content_type})
        with opener.open(req, timeout=120) as response: return json.load(response)
    assert request('auth/session/')['user']['id'] == args.expected_admin
    catalog = json.loads((args.packages/'catalog.json').read_text())
    exams = json.loads((args.packages/'exams.json').read_text())
    assert len(catalog) == args.expected_courses and len(exams) == args.expected_exams
    if args.teams_course:
        teams=request(f"courses/{args.teams_course}/")
        assert teams["can_manage"] and "teams" in teams["title"].lower()
    digest = hashlib.sha256((args.packages/'catalog.json').read_bytes()+(args.packages/'exams.json').read_bytes()).hexdigest()
    if args.record.exists():
        record = json.loads(args.record.read_text())
    else:
        record = {'catalog_sha256': digest, 'url': base, 'courses': [], 'exams': []}
        if args.link_finals:
            record['link_finals'] = True
    assert record['catalog_sha256'] == digest and record['url'] == base
    linked = final_links(catalog, exams, record, args.link_finals)
    def save():
        temp = args.record.with_suffix('.tmp')
        temp.write_text(json.dumps(record, indent=2)+'\n'); temp.chmod(0o600); temp.replace(args.record)
    for item in catalog:
        payloads = []
        for field, hashfield, formfield in [('file','sha256','file'),('source_file','source_sha256','source')]:
            path = args.packages/item[field]
            assert path.parent == args.packages and path.name == item[field]
            body = path.read_bytes()
            assert hashlib.sha256(body).hexdigest() == item[hashfield]
            payloads.append((formfield,path.name,body))
        found = next((r for r in record['courses'] if r['key'] == item['key']), None)
        if found is None:
            course = create_if_no_title(request, 'courses/', item['title'], {k:item[k] for k in ('title','description','category','cover','duration_minutes')} | {'published':False,'blocks':[]})
            found = {'key':item['key'],'id':course['id'],'package_id':None,'sha256':item['sha256']}
            record['courses'].append(found);save()
        current = request(f"courses/{found['id']}/")
        assert current['title'] == item['title'] and current['can_manage']
        if found['package_id']:
            assert current['package']['id'] == found['package_id'] and current['package']['has_source']
            continue
        assert not current['published'], 'An unfinished import was published; review before replacing its content'
        boundary = 'training-upload-'+secrets.token_hex(16)
        body = b''
        for field, name, content in payloads:
            body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{name}"\r\nContent-Type: application/zip\r\n\r\n'.encode()+content+b'\r\n')
        body += f'--{boundary}--\r\n'.encode()
        package = request(f"courses/{found['id']}/upload/",'POST',body,'multipart/form-data; boundary='+boundary)
        found['package_id'] = package['id'];save()
        print('Imported course:',item['title'],flush=True)
    for item in exams:
        found = next((r for r in record['exams'] if r['key'] == item['key']), None)
        if found:
            exam = request(f"exams/{found['id']}/")
            assert exam['title'] == item['title']
            if item['key'] not in linked:
                continue
        data = exam_payload(item, record['courses'], args.teams_course, link=item['key'] in linked)
        if not found:
            exam = create_if_no_title(request, 'exams/', item['title'], data)
            record['exams'].append({'key':item['key'],'id':exam['id']});save()
            print('Imported exam:',item['title'],flush=True)
        if item['key'] in linked:
            course = request(f"courses/{data['courses'][0]}/")
            if not any(row['id'] == exam['id'] and row['audience'] == 'course'
                       and row['release'] == 'after_completion' and row['other_courses'] == 0
                       for row in course['assessments']):
                raise SystemExit(f"Review exam {exam['id']}. Its course or completion rule changed.")
    if args.link_finals:
        print(f'{len(linked)} exams linked after course completion. {len(exams) - len(linked)} standalone developer exams.')
    print(f"Verified {len(record['courses'])} courses and {len(record['exams'])} exams. New records remain drafts; no assignments sent.")


if __name__ == '__main__': main()
