"""Check for updates and Install update, with made-up releases. tools/update_check.py tries the whole thing in a browser."""
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from core import db, profiles, snapshots, updates

REPO = Path(__file__).resolve().parent.parent
FILES = {"app/main.py": b"new", "app/run.py": b"run", "app/VERSION.txt": b"2.1.0\n2099-01-01\n", "app/PYTHON.txt": b"3.13 a\n",
         "CHANGELOG.md": b"changes"}


def zipped(files, top=""):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, c in files.items():
            z.writestr(top + n, c)
    return out.getvalue()


def release(version, body="- **New:** x", **zips):
    names = {"app": f"Portfolio-Manager-App-Update-{version}.zip", "full": f"Portfolio-Manager-Windows-{version}.zip"}
    return {"tag_name": "v" + version, "body": body, "published_at": "2099-01-01T10:00:00Z", "html_url": "https://elsewhere.example",
            "assets": [{"name": names[k], "size": len(z), "digest": "sha256:" + hashlib.sha256(z).hexdigest()} for k, z in zips.items()]}


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A pretend install, and web: what each address answers."""
    root = tmp_path / "Portfolio Manager"
    updates._write({"app/main.py": b"old", "app/gone.py": b"x", "app/PYTHON.txt": b"3.13 a\r\n", "data/portfolio.db": b"mine"}, str(root))
    monkeypatch.setenv(updates.HANDOVER, str(tmp_path / "wanted"))
    web = {}
    monkeypatch.setattr(updates, "_fetch", lambda url, *a: web[url.split("/")[-1].split("?")[0]])

    def publish(releases, **files):
        web.update(releases=json.dumps(releases).encode(), latest=json.dumps(releases[0]).encode(), **files)
        web.update({n.replace("_", "-"): c for n, c in files.items()})

    return str(root), web, publish


def test_check_compares_numbers_and_collects_what_is_new(install):
    root, web, publish = install
    zips = dict(app=zipped(FILES))
    publish([release("2.10.0", "- **New:** ten\n- **Updating:** by hand", **zips), release("2.9.0", "- **Fixed:** nine", **zips), release("2.8.0", **zips)])
    r = updates.check(root, "2.8.0")
    assert (r["newest"], r["newer"], r["versions"], r["date"], r["why_not"]) == ("2.10.0", True, 2, "2099-01-01", "")
    assert r["notes"] == "#### 2.10.0\n- **New:** ten\n#### 2.9.0\n- **Fixed:** nine"
    assert r["page"] == "https://github.com/cdeboda/portfolio-manager/releases/tag/v2.10.0"  # never an address from the answer
    assert not updates.check(root, "2.10.0")["newer"] and not updates.check(root, "3.0.0")["newer"]
    publish([release("2.10.0")])
    assert "no zip" in updates.check(root, "2.8.0")["why_not"]
    web["releases"] = b"<html>"
    with pytest.raises(updates.UpdateError, match="couldn't be read"):
        updates.check(root, "2.8.0")


def test_where_it_cannot_be_installed(install, monkeypatch):
    root, _, _ = install
    assert updates.cant_install(root) == ""
    monkeypatch.delenv(updates.HANDOVER)
    assert "Portfolio Manager.bat" in updates.cant_install(root)
    os.mkdir(os.path.join(root, ".git"))
    assert "Git" in updates.cant_install(root)


def test_download_checks_what_arrived(install):
    root, web, publish = install
    name = "Portfolio-Manager-App-Update-2.1.0.zip"
    good = zipped(FILES)
    publish([release("2.1.0", app=good)])
    web[name] = good
    assert updates.download(root, "2.0.0", "2.1.0") == FILES
    with pytest.raises(updates.UpdateError, match="has changed"):
        updates.download(root, "2.0.0", "2.0.5")
    with pytest.raises(updates.UpdateError, match="has changed"):  # never an older or the same version
        updates.download(root, "2.1.0", "2.1.0")
    web[name] = good[:-5]
    with pytest.raises(updates.UpdateError, match="incomplete"):
        updates.download(root, "2.0.0", "2.1.0")
    web[name] = other = zipped({**FILES, "app/VERSION.txt": b"9.9.9\n"})
    publish([release("2.1.0", app=other)])
    with pytest.raises(updates.UpdateError, match="isn't version 2.1.0"):
        updates.download(root, "2.0.0", "2.1.0")


def test_progress_is_told(install, tmp_path, monkeypatch, capsys):
    root, web, publish = install
    new = {**FILES, "app/PYTHON.txt": b"3.14 b\n"}
    small, full = zipped(new), zipped({**new, "python/python.exe": b"3" * 2_000_000}, updates.TOP)
    web["Portfolio-Manager-App-Update-2.1.0.zip"], web["Portfolio-Manager-Windows-2.1.0.zip"] = small, full
    publish([release("2.1.0", app=small, full=full)])

    def fetch(url, kind, limit, seconds, told=lambda size: None):
        raw = web[url.split("/")[-1].split("?")[0]]
        told(len(raw) // 2)
        told(len(raw))
        return raw
    monkeypatch.setattr(updates, "_fetch", fetch)
    said = []
    files = updates.download(root, "2.0.0", "2.1.0", lambda *a: said.append(a))
    assert [t for t, _ in said if "a newer" in t] == [f"Download 2 of 2, a newer Python: {n} of 2 MB ({p}%)" for n, p in ((0, 0), (1, 49), (2, 100))]
    assert said[0] == ("Downloading version 2.1.0: 0 of 1 KB (0%)", 0) and said[-1] == ("Checking the download", 1)
    monkeypatch.setattr(updates, "_temp", lambda: str(tmp_path))
    said.clear()
    updates.hand_over(files, lambda *a: said.append(a))
    assert [s for _, s in said] == [(n + 1) / len(files) for n in range(len(files))]

    def closed(*_):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        updates.hand_over(files, closed)
    assert len(list(tmp_path.glob(updates.OLD + "*"))) == 1  # only the first one is left

    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    updates._put(files, root, text="Copying")
    out = capsys.readouterr().out
    assert out.startswith("Copying\n\r  [") and out.endswith("] 100%\n") and out.count("100%") == 1
    monkeypatch.setattr("sys.stdout", None)  # a window that can't be written to doesn't stop an update
    updates._put(FILES, root, text="Copying")
    assert updates._installed(root, FILES) == FILES


def test_a_newer_python_comes_from_the_newest_full_zip(install):
    root, web, publish = install
    new = {**FILES, "app/PYTHON.txt": b"3.14 b\n"}
    small, full = zipped(new), zipped({**new, "python/python.exe": b"3.14", "data/.keep": b""}, updates.TOP)
    old_full = zipped({**FILES, "app/VERSION.txt": b"2.0.0\n", "python/python.exe": b"3.13"}, updates.TOP)
    web["Portfolio-Manager-App-Update-2.1.0.zip"], web["Portfolio-Manager-Windows-2.1.0.zip"] = small, full
    web["Portfolio-Manager-Windows-2.0.0.zip"] = old_full
    publish([release("2.1.0", app=small, full=full), release("2.0.0", full=old_full)])
    assert updates.download(root, "2.0.0", "2.1.0") == {**new, "python/python.exe": b"3.14"}
    publish([release("2.1.0", app=small), release("2.0.0", full=old_full)])  # the wrong Python
    with pytest.raises(updates.UpdateError, match="newer Python"):
        updates.download(root, "2.0.0", "2.1.0")


@pytest.mark.parametrize("name", ["data/portfolio.db", "backups/x.db", "../x", "/x", "app/../../x", "C:/x", "App/x.py", "app/con.txt", ".git/x",
                                  "app\\..\\x", "APP/MAIN.PY", "app"])
def test_unsafe_zips_are_refused(name):
    with pytest.raises(updates.UpdateError):
        updates.unpack(zipped({**FILES, name: b"x"}), "")


def test_other_wrong_zips_are_refused():
    for raw in (b"nonsense", zipped({"readme.txt": b"x"}), zipped(FILES, "Other/")):
        with pytest.raises(updates.UpdateError):
            updates.unpack(raw, "")
    assert updates.unpack(zipped({**FILES, "data/.keep": b""}, updates.TOP), updates.TOP) == FILES


def test_files_are_swapped_and_put_back(install):
    root, _, _ = install
    old = updates._installed(root, FILES)
    updates._put(FILES, root)
    assert updates._installed(root, FILES) == FILES and not os.path.exists(os.path.join(root, "app", "gone.py"))
    updates._put(old, root, FILES.keys() - old.keys())
    assert updates._installed(root, old) == old and not os.path.exists(os.path.join(root, "CHANGELOG.md"))
    assert Path(root, "data", "portfolio.db").read_bytes() == b"mine"


def test_the_update_is_handed_to_run_py(install, tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "_temp", lambda: str(tmp_path))
    updates.hand_over(FILES)
    work = (tmp_path / "wanted").read_text()
    assert updates._tree(os.path.join(work, "new")) == FILES
    updates.clean()
    assert os.path.exists(work)  # not finished yet
    updates._write({"done": b""}, work)
    left, fresh = tmp_path / (updates.WANTED + "a"), tmp_path / (updates.WANTED + "b")
    for f in (left, fresh):
        f.touch()
    os.utime(left, (1e9, 1e9))  # of an app that was force-closed long ago
    updates.clean()
    assert not os.path.exists(work) and not left.exists() and fresh.exists()


def test_a_temporary_folder_that_cannot_be_used_is_named(install, monkeypatch):
    monkeypatch.setattr(updates, "_temp", lambda: "/nowhere/at/all")
    with pytest.raises(updates.UpdateError, match="temporary folder"):
        updates.hand_over(FILES)


def test_the_check_at_the_start_runs_once_and_is_quiet(monkeypatch):
    calls = []
    monkeypatch.setattr(updates, "_at_start", {})
    monkeypatch.setattr(updates, "check", lambda *a: calls.append(a) or {"newer": True})
    assert updates.found() is None and not updates.checking()
    for _ in range(2):
        updates.check_at_start("root", "1.0.0")
        updates._at_start["thread"].join()
    assert len(calls) == 1 and updates.found() == {"newer": True} and not updates.checking()

    def offline(*_):
        raise updates.UpdateError("no internet")
    monkeypatch.setattr(updates, "_at_start", {})
    monkeypatch.setattr(updates, "check", offline)
    updates.check_at_start("root", "1.0.0")
    updates._at_start["thread"].join()
    assert updates.found() is None


def test_every_profile_is_backed_up_before_an_update(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "portfolio.db"))
    db.init_db()
    pid = profiles.create("Second")
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "portfolio-before-mine.db").write_bytes(b"x")
    day = date(2099, 1, 1)
    assert snapshots.before_update("2.0.0", day) == ["portfolio-before-2.0.0-2099-01-01.db", f"portfolio-{pid}-before-2.0.0-2099-01-01.db"]
    assert snapshots.before_update("2.0.0", day) == []  # nothing changed
    os.utime(backups / "portfolio-before-2.0.0-2099-01-01.db", (1e8, 1e8))
    for n in range(7):
        db.set_setting("note", str(n))
        made = snapshots.before_update("2.0.0", day)
        assert len(made) == 1
        os.utime(backups / made[0], (1e9 + n, 1e9 + n))
        with closing(sqlite3.connect(backups / made[0])) as c:  # Windows can't delete a file that's open
            assert c.execute("SELECT value FROM settings WHERE key = 'note'").fetchone() == (str(n),)
    names = {p.name for p in backups.iterdir()}
    assert len([n for n in names if n.startswith("portfolio-before-2")]) == 5 and made[0] in names
    assert {"portfolio-before-mine.db", f"portfolio-{pid}-before-2.0.0-2099-01-01.db"} <= names


def test_python_txt_matches_the_bundled_python():
    spec = importlib.util.spec_from_file_location("release", REPO / "tools" / "release.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    mark = tool.python_mark(*((REPO / "tools" / n).read_bytes() for n in ("build.sh", "requirements-windows.txt")))
    assert (REPO / "app" / "PYTHON.txt").read_text().strip() == mark


def test_update_check_picks_what_to_try(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "tools"))
    import update_check as tool
    files = {p.relative_to(REPO).as_posix(): p.read_bytes() for p in (REPO / "app").rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    files[tool.BAT] = (REPO / tool.BAT).read_bytes()
    main = files["app/main.py"]

    def pick(**change):
        return tool.kind_of_change(files, {**files, **change})

    assert pick() == "real"
    assert pick(**{"app/main.py": main + b"\nx = 1\n", "app/core/sectors.py": b"x", "app/VERSION.txt": b"9.9.9"}) == "real"
    assert pick(**{n: c.replace(b"\r\n", b"\n") for n, c in files.items()}) == "real"  # only the line endings differ
    assert pick(**{"app/PYTHON.txt": b"3.99 x"}) == "python"
    assert pick(**{"app/PYTHON.txt": b"3.99 x", "app/run.py": b"x"}) == "all"
    assert tool.UPDATER <= files.keys()  # a renamed file would never count as changed
    for name in tool.UPDATER:
        assert pick(**{name: files[name] + b"#"}) == "all", name
    for text in (b"Getting version", b"Installing version", b"is installed. What's new is in", b"-200vmax", b"Asking GitHub",
                 b"Check when the app starts"):
        assert text in main and pick(**{"app/main.py": main.replace(text, b"Other words")}) == "all", text
    names = {getattr(part, "name", "") for part in tool.ast.parse(main).body}
    assert tool.SCREENS <= names
    for word in tool.SCREEN_WORDS:
        assert word.encode() in main
