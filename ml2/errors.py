"""Shared ML-2 exception types that do not import scientific Python packages."""


class ModelLoadError(RuntimeError):
    """A trusted model artifact is missing or incompatible."""


class ModelOutputError(RuntimeError):
    """A loaded model returned a physically invalid result."""


class InputValidationError(ValueError):
    """An input error with a dashboard status suitable for V35."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
