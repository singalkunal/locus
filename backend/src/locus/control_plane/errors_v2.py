"""Safe governed-retrieval denial shared by control and context planes."""


class RetrievalDenied(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
