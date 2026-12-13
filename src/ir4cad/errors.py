class IR4CADError(Exception):
    """Actionable, user-facing pipeline failure."""


class UnsupportedFeature(IR4CADError):
    """A source feature cannot be represented/reconstructed without guessing."""


class BackendUnavailable(IR4CADError):
    """Required CAD runtime is not available."""
