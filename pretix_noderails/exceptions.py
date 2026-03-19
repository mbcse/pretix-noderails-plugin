class NodeRailsError(Exception):
    """Base error for the NodeRails plugin."""


class NodeRailsApiError(NodeRailsError):
    """Raised when the NodeRails API returns a non-2xx response."""

    def __init__(self, message: str, status_code: int = 0, body: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class NodeRailsConfigError(NodeRailsError):
    """Raised when the plugin is not configured correctly."""


class NodeRailsSignatureError(NodeRailsError):
    """Raised when an inbound webhook signature cannot be verified."""
