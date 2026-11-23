"""OneDrive for Business through Microsoft Graph (gap T60).

One user's OneDrive, read as SharePoint Online's libraries are (connectors/sharepoint.py):
the same app registration and client-credentials sign-in, the same listing, change tokens,
throttling and download rules. Only the drive differs: the user's, found by their sign-in
name or object ID, instead of a site's library.

- The app needs the Microsoft Graph application permission Files.Read.All, with admin
  consent. It can then read every user's OneDrive; the source names one user, and an
  administrator can narrow the app further (docs/runbooks/onedrive.md).
- Error codes are onedrive_*: onedrive_user_missing when the user has no OneDrive (not
  signed in yet, no licence) or the name is wrong.
- Needs outbound access to login.microsoftonline.com and graph.microsoft.com (gap F2).
"""

import urllib.parse
from collections.abc import Callable

from .base import SourceError
from .http import HttpStatus as _Status
from .sharepoint import SharePointConnector


class OneDriveConnector(SharePointConnector):
    kind = "onedrive"
    code = "onedrive"

    def __init__(self, *, tenant_id: str, client_id: str, client_secret_secret: str,
                 user: str, folder: str = "", refresh_token_secret: str | None = None,
                 include: list[str] | None = None,
                 exclude: list[str] | None = None,
                 graph_url: str = "https://graph.microsoft.com/v1.0",
                 authority: str = "https://login.microsoftonline.com",
                 sleep: Callable[[float], None] | None = None):
        super().__init__(tenant_id=tenant_id, client_id=client_id,
                         client_secret_secret=client_secret_secret, site_hostname="",
                         site_path="", drive="", folder=folder, include=include,
                         refresh_token_secret=refresh_token_secret,
                         exclude=exclude, graph_url=graph_url, authority=authority, sleep=sleep)
        self.user = user

    def _drive(self) -> str:
        if self._drive_id:
            return self._drive_id
        try:
            drive = self._get_json(f"{self.graph_url}/users/{urllib.parse.quote(self.user)}/drive")
        except _Status as exc:
            raise SourceError(self._source_code(exc, "onedrive_user_missing")) from None
        if not drive.get("id"):
            raise SourceError("onedrive_user_missing")
        self._drive_id = str(drive["id"])
        return self._drive_id
