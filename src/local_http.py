"""LM HTTP transport. Resolve localhost to a literal before opening a socket."""
from ipaddress import ip_address
from io import BufferedReader, RawIOBase
from time import monotonic
from urllib.parse import urlsplit

import requests


class LocalEndpointError(ValueError):
    pass


def local_base(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if (parts.scheme not in ("http", "https") or not host or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment
                or parts.path.rstrip("/") not in ("", "/v1")):
            raise ValueError
        address = ip_address("127.0.0.1" if host == "localhost" else host)
        if not address.is_loopback or "%" in host:
            raise ValueError
        host = f"[{address}]" if address.version == 6 else str(address)
        port = parts.port
        return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "") + "/v1"
    except (ValueError, TypeError, AttributeError):
        raise LocalEndpointError("Local loopback endpoint required") from None


def _bound_reads(session, scheme, deadline, cancel):
    """Apply a wall deadline to headers and body even when the peer trickles bytes."""
    manager = session.get_adapter(scheme + "://").poolmanager
    pool = manager.pool_classes_by_scheme[scheme]

    class Reader(RawIOBase):
        def __init__(self, sock, stream):
            self.sock = sock
            self.stream = stream  # Owns the file reference after HTTP/1.0 closes its connection.

        def readable(self):
            return True

        def readinto(self, buffer):
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or (cancel is not None and cancel.is_set()):
                    raise TimeoutError("local request ended")
                self.sock.settimeout(min(.05, remaining) if cancel is not None else remaining)
                try:
                    return self.sock.recv_into(buffer)
                except TimeoutError:
                    continue

        def close(self):
            self.stream.close()
            super().close()

    class Response(pool.ConnectionCls.response_class):
        def __init__(self, sock, *args, **kwargs):
            super().__init__(sock, *args, **kwargs)
            self.fp = BufferedReader(Reader(sock, self.fp))

    class Connection(pool.ConnectionCls):
        response_class = Response

    class Pool(pool):
        ConnectionCls = Connection

    # Requests creates a private session for this operation. Never modify the
    # default urllib3 mapping shared by other sessions.
    manager.pool_classes_by_scheme = {**manager.pool_classes_by_scheme, scheme: Pool}


def request(method, base_url, path, *, timeout, cancel=None, **kwargs):
    base = local_base(base_url).removesuffix("/v1")
    with requests.Session() as session:
        session.trust_env = False
        deadline = monotonic() + timeout
        _bound_reads(session, urlsplit(base).scheme, deadline, cancel)
        if cancel is not None and cancel.is_set():
            raise requests.Timeout("request cancelled")
        try:
            response = session.request(method, base + path, timeout=timeout, allow_redirects=False, **kwargs)
        except requests.RequestException:
            if monotonic() >= deadline:
                raise requests.Timeout("local deadline expired") from None
            raise
        if monotonic() >= deadline:
            raise requests.Timeout("local deadline expired")
        if not 200 <= response.status_code < 300:
            raise requests.HTTPError("LM endpoint returned a non-success status", response=response)
        return response
