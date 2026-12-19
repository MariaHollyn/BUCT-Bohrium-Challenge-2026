"""Error types with actionable messages."""


class FigkitError(Exception):
    """Base error; ``code`` is stable and machine readable."""

    code = "figkit_error"

    def __init__(self, message, *, code=None, hint=None, detail=None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        self.hint = hint
        self.detail = detail or {}

    def as_dict(self):
        out = {"code": self.code, "message": self.message}
        if self.hint:
            out["hint"] = self.hint
        if self.detail:
            out["detail"] = self.detail
        return out


class InputError(FigkitError):
    code = "input_error"


class PlanError(FigkitError):
    code = "plan_error"


class ExportError(FigkitError):
    code = "export_error"


class RenderError(FigkitError):
    code = "render_error"
