class DomainError(Exception):
    """Base class for business rule violations."""


class InvalidEntityError(DomainError):
    pass


class InvalidSubscriptionError(DomainError):
    pass


class IngestionValidationError(DomainError):
    pass
