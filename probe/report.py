import os
import re
import zipfile
from pathlib import Path


def _home_variants(home):
    forms = {
        home,
        home.replace("\\", "\\\\"),
        home.replace("\\", "/"),
        home.replace("\\", "/").replace("/", "\\\\"),
    }
    return sorted((f for f in forms if f), key=len, reverse=True)


def redact(text, home=None):
    home = home if home is not None else os.path.expanduser("~")
    if not home or home in ("~", "/", "\\"):
        return text
    pattern = re.compile("|".join(re.escape(v) for v in _home_variants(home)), re.IGNORECASE)
    return pattern.sub("~", text)


class Report:
    def __init__(self, directory, home=None):
        self.dir = Path(directory)
        self.home = home
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, name, text):
        (self.dir / name).write_text(redact(text, self.home), encoding="utf-8", newline="\n")

    def path(self, name):
        return self.dir / name

    def zip_to(self, zip_path):
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item in sorted(self.dir.rglob("*")):
                if item.is_file():
                    arcname = (Path(self.dir.name) / item.relative_to(self.dir)).as_posix()
                    archive.write(item, arcname)
        return zip_path
