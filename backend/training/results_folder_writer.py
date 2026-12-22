"""SMB boundary. No application models, persistent connections or provider diagnostics.

Pinned smbprotocol 1.17: own the connection before negotiation because register_session
only caches it *after* connect succeeds. A failed negotiation must close its transport too.
"""
import errno
import socket
import stat
import threading
import uuid
from contextlib import contextmanager, suppress
from datetime import UTC, datetime

import smbclient
from smbprotocol.exceptions import (
    SMBAuthenticationError,
    SMBConnectionClosed,
    SMBResponseException,
)
from smbprotocol.open import CreateOptions, FilePipePrinterAccessMask


class FolderError(Exception):
    def __init__(self, code, *, secondary=False):
        self.code = code
        self.secondary = secondary
        super().__init__(code)


# Numeric MS-ERREF values include statuses not named by smbprotocol's NtStatus.
REFUSED = frozenset((
    0xC0000064, 0xC000006A, 0xC000006D, 0xC000006E, 0xC000006F, 0xC0000070,
    0xC0000071, 0xC0000072, 0xC000015B, 0xC0000193, 0xC0000224, 0xC0000234,
    0xC0000413, 0xC0000418,  # authentication firewall; NTLM not allowed by policy
))
UNREACHABLE = frozenset((
    0xC00000B5, 0xC00000BE, 0xC00000C9, 0xC000013B, 0xC000013C, 0xC000013D,
    0xC000020C, 0xC000020D, 0xC0000236, 0xC000023C, 0xC000023D,
))
MISSING = frozenset((0xC000000F, 0xC0000034, 0xC0000039, 0xC000003A, 0xC000003B,
                     0xC00000CC, 0xC0000103, 0xC0000225))
FILE_REASONS = frozenset((
    0xC0000022, 0xC0000043, 0xC0000054, 0xC0000055, 0xC0000056, 0xC0000121,
    0xC0000044, 0xC00000BA,  # quota/file-is-directory: a second name may be writable
))
DENIED = FILE_REASONS | frozenset((0xC0000035, 0xC0000061, 0xC00000A2, 0xC00000CA))


def ntstatus(error):
    if isinstance(error, SMBResponseException):
        return error.status
    return getattr(error, 'ntstatus', None)  # smbclient wraps responses in SMBOSError


def error_code(error):
    if isinstance(error, ValueError) and isinstance(error.__cause__, OSError):
        error = error.__cause__  # smbprotocol's transport reports a failed connection this way
    status = ntstatus(error)
    if status is not None:
        if status in REFUSED:
            return 'refused'
        if status in UNREACHABLE:
            return 'unreachable'
        if status in MISSING:
            return 'missing'
        if status in DENIED:
            return 'denied'
        return 'failed'
    if isinstance(error, SMBAuthenticationError):
        return 'refused'
    if isinstance(error, (socket.gaierror, TimeoutError, ConnectionError, SMBConnectionClosed)):
        return 'unreachable'
    if isinstance(error, OSError):
        if error.errno in (errno.ECONNREFUSED, errno.ETIMEDOUT, errno.EHOSTUNREACH,
                           errno.ENETUNREACH, errno.ECONNRESET, errno.ENETDOWN):
            return 'unreachable'
        if error.errno in (errno.ENOENT, errno.ENOTDIR):
            return 'missing'
        if error.errno in (errno.EACCES, errno.EPERM, errno.EEXIST, errno.EROFS):
            return 'denied'
    return 'failed'


LIMIT = 30  # seconds for one sign-in and its file work
_open = []  # connection caches in use, so that a task past its limit can be cut off
_stuck = None  # the task that outlived its limit, until it ends


def bounded(task, *args):
    """Run one network task with a time limit.

    smbprotocol waits for an answer without a limit of its own (its transport gives up after about twenty
    minutes), and the scheduler runs every duty in one thread: a file server that stops answering must not hold
    up exam closing and mail. Past the limit the connection is cut and the caller gets `unreachable`; until that
    task has ended no new one starts.
    """
    global _stuck
    if _stuck is not None and _stuck.is_alive():
        raise FolderError('unreachable')
    outcome = []

    def run():
        try:
            outcome.append((task(*args), None))
        except BaseException as error:  # noqa: BLE001 - Transfer even exit signals to the caller for re-raising.
            outcome.append((None, error))

    worker = threading.Thread(target=run, name='results-folder', daemon=True)
    worker.start()
    worker.join(LIMIT)
    if not outcome:
        _stuck = worker
        for cache in _open.copy():
            for transport in list(cache.values()):
                with suppress(Exception):
                    transport.disconnect(close=False)
        raise FolderError('unreachable')
    value, error = outcome[0]
    if error is not None:
        raise error
    return value


@contextmanager
def connection(folder, account, password):
    cache = {}
    _open.append(cache)
    options = {'username': account, 'password': password, 'port': 445, 'require_signing': True,
                   'auth_protocol': 'negotiate', 'connection_timeout': 15, 'connection_cache': cache}
    try:
        server = folder.split('\\')[2]
        transport = smbclient._pool.Connection(smbclient.ClientConfig().client_guid, server, 445,
                                               require_signing=True)
        cache[server.lower() + ':445'] = transport
        try:
            transport.connect(timeout=15)
        except Exception as error:
            # Before sign-in, only an SMB answer with a status says more than "not reached".
            if ntstatus(error) is None:
                raise FolderError('unreachable') from None
            raise
        smbclient.register_session(server, **options)
        yield options
    finally:
        # reset_connection_cache(fail_on_error=False) logs private exception text.
        # Pop each connection ourselves so every one gets a close attempt on failure.
        for key in list(cache):
            transport = cache.pop(key)
            try:
                transport.disconnect(timeout=15)
            except Exception:  # noqa: BLE001 - A failed graceful close must still release the socket.
                # A graceful SMB close may fail; still close the underlying socket.
                with suppress(Exception):
                    transport.disconnect(close=False)
        _open[:] = [item for item in _open if item is not cache]


def check_folder(folder, options):
    if not stat.S_ISDIR(smbclient.stat(folder, **options).st_mode):
        raise FolderError('missing')


def _write(folder, name, body, mode, options):
    with smbclient.open_file(folder + '\\' + name, mode=mode, share_access=None, **options) as output:
        if output.write(body) != len(body):
            raise FolderError('failed')


def write(folder, account, password, exam_id, body, *, now=None):
    """Return (basename, used_second_name). Never inspect existing file contents."""
    return bounded(_deliver, folder, account, password, exam_id, body, now)


def _deliver(folder, account, password, exam_id, body, now):
    secondary = False
    try:
        with connection(folder, account, password) as options:
            check_folder(folder, options)
            name = f'exam-{exam_id}-passed-as400.csv'
            try:
                _write(folder, name, body, 'wb', options)
            except Exception as error:
                if ntstatus(error) not in FILE_REASONS:
                    raise
                secondary = True
                stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime('%Y%m%d-%H%M%S')
                name = f'exam-{exam_id}-passed-as400-{stamp}.csv'
                _write(folder, name, body, 'xb', options)
            return name, secondary
    except FolderError as error:
        if secondary:
            raise FolderError('denied' if error.code == 'failed' else error.code, secondary=True) from None
        raise
    except Exception as error:  # noqa: BLE001 - Return only a folder code, never network credentials or paths.
        code = error_code(error)
        # A second file-specific failure is a folder write refusal.
        if secondary and code in ('denied', 'failed'):
            code = 'denied'
        raise FolderError(code, secondary=secondary) from None


def test_folder(folder, account, password):
    """Prove existence/write access with an empty, exclusive delete-on-close file."""
    bounded(_prove, folder, account, password)


def _prove(folder, account, password):
    try:
        with connection(folder, account, password) as options:
            check_folder(folder, options)
            name = 'training-test-' + uuid.uuid4().hex[:8] + '.tmp'
            with smbclient.open_file(folder + '\\' + name, mode='xb', share_access=None,
                    create_options=CreateOptions.FILE_DELETE_ON_CLOSE,
                    desired_access=FilePipePrinterAccessMask.FILE_WRITE_DATA | FilePipePrinterAccessMask.DELETE,
                    **options):
                pass
    except FolderError:
        raise
    except Exception as error:  # noqa: BLE001 - The probe shares the write operation’s privacy boundary.
        raise FolderError(error_code(error)) from None
