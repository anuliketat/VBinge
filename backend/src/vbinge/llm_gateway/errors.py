from __future__ import annotations


class GatewayError(Exception):
    code = "GATEWAY_ERROR"


class CapabilityNotConfigured(GatewayError):
    """No chain entry is usable (placeholder model, missing key or URL, capability disabled)."""

    code = "CAPABILITY_NOT_CONFIGURED"


class NoPermittedProvider(GatewayError):
    """Input contains private notes but no configured provider may receive them."""

    code = "NO_PERMITTED_PROVIDER"


class AllProvidersExhausted(GatewayError):
    """Every usable provider failed, was rate limited, or is out of budget."""

    code = "ALL_PROVIDERS_EXHAUSTED"


class OutputQuarantined(GatewayError):
    """The model's output stayed invalid after one repair attempt. Nothing was applied."""

    code = "OUTPUT_QUARANTINED"


class ProviderFailure(Exception):
    """One provider call failed; the gateway falls through to the next chain entry."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind  # RATE_LIMITED | TIMEOUT | UPSTREAM
