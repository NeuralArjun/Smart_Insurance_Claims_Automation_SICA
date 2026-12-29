"""Domain services. Business rules live here, not in prompts or routes."""


class DomainError(Exception):
    """A rule of the business was broken; `status` is the HTTP status to report."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status
