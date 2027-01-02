class InstrumentError(Exception):
    """A problem worth explaining to the user, with a readable message."""


class NotConfigured(InstrumentError):
    """The connection needed for this request has not been set up."""


class InstrumentBusy(InstrumentError):
    """The machine is still working on an earlier command."""
