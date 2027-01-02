"""PRINTER: what clients can rely on for any 3D printer.

States: idle, printing, paused, attention (waits for a person), busy, error,
unknown.
"""

import re
from abc import abstractmethod

from asyncfab.errors import InstrumentError
from asyncfab.instruments.instrument import Instrument, instrument_command


class PRINTER(Instrument):

    def read_instrument_type(self) -> str:
        return "PRINTER"

    # ------------------------------------------------------------------
    # Hooks for the subclasses
    # ------------------------------------------------------------------
    @abstractmethod
    def _get_temperatures(self) -> dict:
        pass

    @abstractmethod
    def _get_components(self) -> dict:
        pass

    @abstractmethod
    def _get_bed_mesh(self) -> dict:
        pass

    @abstractmethod
    def _get_job(self) -> dict | None:
        pass

    @abstractmethod
    def _list_files(self, folder: str) -> dict:
        pass

    @abstractmethod
    def _job_command(self, job_id: int, action: str) -> None:
        """`action` is "pause", "resume" or "stop"."""

    @abstractmethod
    def _set_light(self, red: int, green: int, blue: int) -> None:
        pass

    @abstractmethod
    def _identify(self) -> None:
        pass

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    @instrument_command()
    def get_temperatures(self) -> dict:
        """Get actual and target temperatures in Celsius."""
        return self._get_temperatures()

    @instrument_command()
    def get_components(self) -> dict:
        """Get the condition of fans, motors, endstops, nozzle, filament and
        other parts of the printer."""
        return self._get_components()

    @instrument_command()
    def get_bed_mesh(self) -> dict:
        """Get the measured bed heights in mm and how even the bed is. Only
        available after the bed was probed. Refused during a print."""
        return self._get_bed_mesh()

    @instrument_command()
    def get_job(self) -> dict:
        """Get the current print job: id, file, progress, time left."""
        return self._get_job() or {"job": None}

    @instrument_command(
        dtype_in=str,
        doc_in="folder: Folder on the printer's storage, empty for the top")
    def list_files(self, folder: str) -> dict:
        """List the files on the printer's storage."""
        return self._list_files(folder)

    @instrument_command(dtype_in=int,
                        doc_in="job_id: Id of the job, from get_job")
    def pause_job(self, job_id: int) -> dict:
        """Pause the print job."""
        self._job_command(job_id, "pause")
        return {"job_id": job_id, "requested": "pause"}

    @instrument_command(dtype_in=int,
                        doc_in="job_id: Id of the job, from get_job")
    def resume_job(self, job_id: int) -> dict:
        """Resume a paused print job."""
        self._job_command(job_id, "resume")
        return {"job_id": job_id, "requested": "resume"}

    @instrument_command(dtype_in=int,
                        doc_in="job_id: Id of the job, from get_job")
    def stop_job(self, job_id: int) -> dict:
        """Stop a print job for good. It cannot be resumed. Only on the user's
        explicit request."""
        self._job_command(job_id, "stop")
        return {"job_id": job_id, "requested": "stop"}

    @instrument_command(dtype_in=str,
                        doc_in="color: Color as #RRGGBB, e.g. #00ff00")
    def set_light(self, color: str) -> dict:
        """Set the color of the printer's status light."""
        match = re.fullmatch(
            r"#?([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})",
            color.strip())
        if not match:
            raise InstrumentError("Give the color as #RRGGBB.")
        self._set_light(*(int(part, 16) for part in match.groups()))
        return {"color": color}

    @instrument_command()
    def identify(self) -> dict:
        """Make the printer beep, to find out which one it is."""
        self._identify()
        return {"beeped": True}
