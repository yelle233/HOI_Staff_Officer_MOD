# HOI4 Co-Pilot — Copyright (c) 2026 nord1618
# Licensed under the GNU Affero General Public License v3.0 (AGPL-3.0). See LICENSE.
class CopilotError(Exception):
    """A failure the model can act on: a stable code, what went wrong, what to do next.

    `extra` carries optional machine-readable hints (valid values, did_you_mean,
    candidates); empty values are left out.
    """

    def __init__(self, code: str, message: str, help: str = "", **extra):
        super().__init__(message)
        self.code, self.message, self.help = code, message, help
        self.extra = {k: v for k, v in extra.items() if v not in (None, "", [], {}, ())}

    def as_dict(self):
        error = {"code": self.code, "message": self.message, "help": self.help}
        error.update(self.extra)
        return {"success": False, "error": error}
