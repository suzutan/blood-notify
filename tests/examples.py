"""Type-check and run the README examples as a separate package."""

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


root = Path(__file__).resolve().parents[1]
blocks = re.findall(r"^\x60{3}blood\n(.*?)^\x60{3}$", (root / "README.md").read_text(), re.M | re.S)
if len(blocks) != 3:
    raise SystemExit("Expected three Blood examples")

with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as directory:
    workspace = Path(directory)
    app = workspace / "app"
    app.mkdir()
    library = workspace / "notify"
    library.mkdir()
    shutil.copy(root / "package.blood", library)
    shutil.copytree(root / "src", library / "src", ignore=shutil.ignore_patterns("*_tests.blood"))
    (workspace / "workspace.blood").write_text(
        (root / "workspace.blood").read_text().replace('[".", "cli"]', '["notify", "app"]')
    )
    (app / "package.blood").write_text("""Package {
    name: "app"
    deps: [
        Dep { name: "http", source: .Blood, caps: [.Clock, .Fs, .Net, .Process, .Random, .Scheduler] }
    ]
}
""")
    (app / "examples_tests.blood").write_text("namespace app\n\n" + "\n".join(blocks))
    subprocess.run([
        "blood", "pkg", "add", "../notify", "--name", "notify",
        "--caps", "Clock,Fs,Net,Process,Random,Scheduler",
    ], cwd=app, check=True)
    subprocess.run(["blood", "check", "--frozen"], cwd=app, check=True)
    subprocess.run(["blood", "test", "--frozen"], cwd=app, check=True)
