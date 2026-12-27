from __future__ import annotations


class PbsError(Exception):
    pass


class PbsConnectionError(PbsError):
    pass


class PbsAuthError(PbsError):
    """PBS did not accept the API token (HTTP 401).

    A new authentication is necessary.
    """


class PbsPermissionError(PbsError):
    """The token is valid, but it has no privilege for this path (HTTP 403).

    PBS uses only the privileges that the user and the token have in common. Thus,
    only the applicable entities become unavailable.
    """

    def __init__(self, path: str) -> None:
        super().__init__(f"Missing permission for {path}")
        self.path = path


class PbsNotFoundError(PbsError):
    """The endpoint or the object does not exist (HTTP 404).

    Older PBS versions do not have all endpoints.
    """

    def __init__(self, path: str) -> None:
        super().__init__(f"Not found: {path}")
        self.path = path


class PbsApiError(PbsError):
    pass
