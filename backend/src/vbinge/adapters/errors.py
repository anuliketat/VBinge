"""Typed adapter failures. `retryable` drives the stable API error contract and job retry policy."""

from __future__ import annotations


class SourceError(Exception):
    code = "SOURCE_ERROR"
    retryable = False

    def __init__(self, message: str, *, source: str | None = None) -> None:
        super().__init__(message)
        self.source = source


class SourceDisabled(SourceError):
    code = "SOURCE_DISABLED"


class CredentialInvalid(SourceError):
    """401/403 from the source. Never retried; the connector is marked CREDENTIAL_INVALID."""

    code = "CREDENTIAL_INVALID"


class CircuitOpen(SourceError):
    code = "CIRCUIT_OPEN"
    retryable = True


class RateLimited(SourceError):
    code = "RATE_LIMITED"
    retryable = True


class UpstreamUnavailable(SourceError):
    code = "UPSTREAM_UNAVAILABLE"
    retryable = True


class NotFound(SourceError):
    code = "NOT_FOUND"


class SchemaDrift(SourceError):
    """Payload no longer matches the fields we depend on. Raw payload is quarantined."""

    code = "SCHEMA_DRIFT"

    def __init__(self, message: str, *, source: str | None = None, payload: object = None) -> None:
        super().__init__(message, source=source)
        self.payload = payload
