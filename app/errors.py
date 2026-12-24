class AppError(Exception):
    """An expected problem, with text that is safe to show to a user."""

    status = 400

    def __init__(self, code: str, message: str, details: dict | list | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


class NotFound(AppError):
    status = 404


class Conflict(AppError):
    status = 409


class TooLarge(AppError):
    status = 413


class UnsupportedFile(AppError):
    status = 415


class Invalid(AppError):
    status = 422
