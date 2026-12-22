class ProbeError(Exception):
    """Only a fixed error code may be shown; upstream bodies can contain secrets."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
