"""Stops the test suite from ever touching a remote (e.g. production Atlas) server."""

from pymongo.uri_parser import parse_uri

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def require_local_mongo(uri: str | None) -> None:
    if not uri:
        raise RuntimeError(
            "Tests need a local MongoDB: set MONGO_URI=mongodb://localhost:27017"
        )

    # An SRV address always points at a hosted cluster; reject it without a DNS lookup.
    is_local = not uri.startswith("mongodb+srv://") and all(
        host in LOCAL_HOSTS for host, _ in parse_uri(uri)["nodelist"]
    )
    if not is_local:
        # Never include the URI: it holds credentials.
        raise RuntimeError(
            "SAFETY GUARD: MONGO_URI is not a local server. Refusing to run tests "
            "against it; set MONGO_URI=mongodb://localhost:27017 for the test run."
        )
