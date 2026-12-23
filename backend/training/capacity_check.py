"""Opt-in test. Run manage.py test training.capacity_check on an isolated local PostgreSQL database."""

import asyncio
import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from time import perf_counter
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer

from django.conf import settings
from django.core.wsgi import get_wsgi_application
from django.db import connection, connections
from django.test import Client, TransactionTestCase, override_settings

from .models import Attempt, AttemptBudget, User
from .tests import make_exam

PARTICIPANTS = 501


class LocalServer(WSGIServer):
    request_queue_size = 1024

    def process_request(self, request, client_address):
        self.workers.submit(self.handle_one, request, client_address)

    def handle_one(self, request, client_address):
        try:
            request.settimeout(90)
            self.finish_request(request, client_address)
        finally:
            self.shutdown_request(request)
            connections.close_all()


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass  # Paths contain attempt identifiers.


def session(user):
    client = Client()
    client.force_login(user)
    name = settings.SESSION_COOKIE_NAME
    csrf = secrets.token_hex(16)
    return (f"Cookie: {name}={client.cookies[name].value}; {settings.CSRF_COOKIE_NAME}={csrf}\r\n"
            f"X-CSRFToken: {csrf}\r\n").encode()


async def burst(port, headers, paths):
    """Open all TCP connections before writing the first HTTP request."""
    streams = []

    async def connect():
        streams.append(await asyncio.open_connection("127.0.0.1", port))

    async def request(stream, header, path):
        reader, writer = stream
        start = perf_counter()
        writer.write(f"POST /api/{path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n".encode() + header
                     + b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
        await writer.drain()
        response = await reader.read()
        status, _, body = response.partition(b"\r\n\r\n")
        if not status.startswith(b"HTTP/1.0 200 "):
            raise AssertionError(f"Unexpected HTTP status {status.split()[1][:3]!r}")
        return json.loads(body), (perf_counter() - start) * 1000

    try:
        async with asyncio.timeout(180):
            await asyncio.gather(*(connect() for _ in paths))
            requests = (request(*args) for args in zip(streams, headers, paths, strict=True))
            return await asyncio.gather(*requests)
    finally:
        for _, writer in streams:
            writer.close()
        await asyncio.gather(*(writer.wait_closed() for _, writer in streams), return_exceptions=True)


@override_settings(ALLOWED_HOSTS=["127.0.0.1"], EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SimultaneousExamTest(TransactionTestCase):
    def test_independent_starts_and_submissions(self):
        self.assertEqual(connection.vendor, "postgresql")
        self.assertIn(connection.settings_dict["HOST"], {"127.0.0.1", "localhost", "::1", ""})
        self.assertTrue(connection.settings_dict["NAME"].startswith("test_"))
        owner = User.objects.create_user("capacity-instructor", role="instructor")
        exam = make_exam(owner, limit=1)
        exam.style = "standard"
        exam.save()
        users = User.objects.bulk_create([
            User(username=f"capacity-{i}", email=f"capacity-{i}@example.com", role="learner", password="!")
            for i in range(PARTICIPANTS)
        ])
        headers = [session(user) for user in users]
        with ThreadPoolExecutor(max_workers=12) as workers, LocalServer(("127.0.0.1", 0), QuietHandler) as server:
            server.workers = workers
            server.set_app(get_wsgi_application())
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_port
                starts = asyncio.run(burst(port, headers, [f"exams/{exam.pk}/start/"] * PARTICIPANTS))
                ids = [row["id"] for row, _ in starts]
                self.assertEqual(len(set(ids)), PARTICIPANTS)
                submissions = asyncio.run(burst(port, headers, [f"attempts/{pk}/" for pk in ids]))
                self.assertEqual([row["id"] for row, _ in submissions], ids)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual(Attempt.objects.filter(exam=exam, status="graded", passed=False).count(), PARTICIPANTS)
        self.assertEqual(AttemptBudget.objects.filter(exam=exam, used=1).count(), PARTICIPANTS)
        for name, rows in [("start", starts), ("submit", submissions)]:
            times = sorted(ms for _, ms in rows)
            print(f"{name} count={len(rows)} median={median(times):.1f}ms p95={times[475]:.1f}ms max={times[-1]:.1f}ms")
