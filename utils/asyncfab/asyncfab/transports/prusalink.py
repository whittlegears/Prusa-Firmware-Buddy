"""Client for the PrusaLink HTTP API (lib/WUI/link_content in the firmware)."""

from urllib.parse import quote

import httpx

from asyncfab.errors import NotConfigured, InstrumentError

# States in which nothing is printing and no dialog is waiting for an answer.
IDLE_STATES = {"IDLE", "READY", "FINISHED", "STOPPED"}


class PrusaLink:

    def __init__(self, host: str | None, password: str | None, transport=None):
        self.host = (host or "").strip().rstrip("/")
        self.password = password or ""
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.host and self.password)

    @property
    def hostname(self) -> str:
        return httpx.URL(self._base_url()).host

    def _base_url(self) -> str:
        return self.host if "://" in self.host else f"http://{self.host}"

    def request(self, method: str, path: str):
        """Return the decoded JSON body, or None when there is no content."""
        if not self.configured:
            raise NotConfigured(
                "PrusaLink is not configured. Set PRUSA_HOST to the printer's "
                "IP address and PRUSA_PASSWORD to the password shown under "
                "Settings > Network > PrusaLink on the printer.")
        try:
            # trust_env is off so the password never travels through a proxy.
            with httpx.Client(base_url=self._base_url(),
                              headers={
                                  "X-Api-Key": self.password,
                                  "Accept": "application/json"
                              },
                              timeout=10,
                              trust_env=False,
                              follow_redirects=False,
                              transport=self._transport) as client:
                response = client.request(method, path)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            raise InstrumentError(
                f"Could not reach PrusaLink at {self.host}: {e}") from e
        if response.status_code == 401:
            raise InstrumentError(
                "PrusaLink rejected the password. Check "
                "PRUSA_PASSWORD against the printer's screen.")
        if response.status_code == 404:
            raise InstrumentError(f"PrusaLink has nothing at {path}.")
        if response.status_code == 409:
            raise InstrumentError(
                "The printer refused: not possible in its current state.")
        if not response.is_success:
            raise InstrumentError(
                f"PrusaLink answered HTTP {response.status_code} for {path}.")
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError as e:
            raise InstrumentError(
                f"PrusaLink sent an unreadable answer for {path}.") from e

    def status(self) -> dict:
        return self.request("GET", "/api/v1/status") or {}

    def state(self) -> str:
        return self.status().get("printer", {}).get("state", "UNKNOWN")

    def info(self) -> dict:
        return self.request("GET", "/api/v1/info") or {}

    def job(self) -> dict | None:
        return self.request("GET", "/api/v1/job")

    def telemetry(self) -> dict:
        data = self.request("GET", "/api/printer") or {}
        return data.get("telemetry", {})

    def files(self, folder: str) -> dict:
        parts = [p for p in folder.split("/") if p]
        if ".." in parts:
            raise InstrumentError("The folder must not contain '..'.")
        if parts[:1] == ["usb"]:
            parts = parts[1:]
        path = "/".join(quote(p, safe="") for p in ["usb", *parts])
        return self.request("GET", f"/api/v1/files/{path}") or {}

    def job_command(self, job_id: int, action: str) -> None:
        if action == "stop":
            self.request("DELETE", f"/api/v1/job/{job_id}")
        else:
            self.request("PUT", f"/api/v1/job/{job_id}/{action}")
