class LabError(Exception):
    """Stable, public error without stack traces or credentials."""

    def __init__(self, code: str, message: str, status_code: int = 422):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class Cancelled(Exception):
    """Cooperative cancellation observed at a safe boundary."""
