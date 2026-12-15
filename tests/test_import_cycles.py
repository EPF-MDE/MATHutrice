import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def check(folder):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_cycles.py")],
        cwd=folder,
        capture_output=True,
        text=True,
    )


def project(folder, files):
    shutil.copy(ROOT / "tach.toml", folder)
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return folder


def test_a_cycle_through_a_loose_module_is_found(tmp_path):
    files = {
        "mathutrice/__init__.py": "",
        "mathutrice/auth/__init__.py": "",
        "mathutrice/auth/_routes.py": "from mathutrice.helper import help_user\n",
        "mathutrice/helper.py": "from mathutrice.auth._routes import sign_in\n",
    }

    done = check(project(tmp_path, files))

    assert done.returncode == 1, done.stdout + done.stderr
    assert "mathutrice.auth <-> mathutrice.helper" in done.stdout


def test_a_loose_module_that_is_not_imported_back_is_accepted(tmp_path):
    files = {
        "mathutrice/__init__.py": "",
        "mathutrice/auth/__init__.py": "",
        "mathutrice/auth/_routes.py": "from mathutrice.helper import help_user\n",
        "mathutrice/helper.py": "def help_user(): ...\n",
        "mathutrice/app.py": "from mathutrice.auth import _routes\n",
    }

    done = check(project(tmp_path, files))

    assert done.returncode == 0, done.stdout + done.stderr


def test_the_code_has_no_import_cycle():
    done = check(ROOT)

    assert done.returncode == 0, done.stdout + done.stderr
