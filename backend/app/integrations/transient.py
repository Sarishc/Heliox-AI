"""Which sync errors are worth another try: the provider or the network was busy, nothing is set up wrong."""

import httpx
import requests
from azure.core.exceptions import ServiceRequestError, ServiceResponseError
from botocore import exceptions as aws
from google.api_core.exceptions import ServerError, TooManyRequests
from google.auth.exceptions import TransportError
from sqlalchemy.exc import OperationalError

_TRANSIENT = (
    aws.ConnectionError,
    aws.HTTPClientError,
    ServiceRequestError,
    ServiceResponseError,
    ServerError,
    TooManyRequests,
    TransportError,
    httpx.TransportError,
    requests.ConnectionError,
    requests.Timeout,
    OperationalError,  # the database went away, or ended one of two transactions waiting for each other
    ConnectionError,
    TimeoutError,
)
_AWS_BUSY = {
    "InternalFailure",
    "LimitExceededException",
    "RequestLimitExceeded",
    "ServiceUnavailable",
    "SlowDown",
    "Throttling",
    "ThrottlingException",
    "TooManyRequestsException",
}


def is_transient(error: BaseException | None) -> bool:
    """Looks through the errors it wraps."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if getattr(error, "transient", False) or isinstance(error, _TRANSIENT):
            return True
        if isinstance(error, aws.ClientError):
            status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0)
            return status >= 500 or error.response.get("Error", {}).get("Code") in _AWS_BUSY
        error = getattr(error, "original_error", None) or error.__cause__
    return False
