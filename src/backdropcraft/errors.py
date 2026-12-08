class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: int = 422,
        details: list[dict] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or []
        self.retryable = retryable

    def payload(self, request_id: str) -> dict:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "request_id": request_id,
                "retryable": self.retryable,
                "details": self.details,
            }
        }
