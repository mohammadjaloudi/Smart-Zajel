from dataclasses import dataclass


class TutorError(Exception):
    def __init__(self, code, message, status=502, *, provider_code=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.provider_code = provider_code
        self.retry_after = retry_after


@dataclass(frozen=True)
class ModelReply:
    data: dict
    model: str
