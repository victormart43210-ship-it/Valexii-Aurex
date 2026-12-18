"""Privileged startup must not change ownership of multiply linked files."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from unittest.mock import patch


def test_prepare_data_dir_skips_hardlink_to_external_file(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[1] / "docker" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("entrypoint_hardlink", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = tmp_path / "data"
    data.mkdir()
    external = tmp_path / "outside"
    external.write_text("preserve ownership", encoding="utf-8")
    os.link(external, data / "linked.db")
    safe = data / "safe.db"
    safe.write_text("db", encoding="utf-8")
    real_open = os.open
    touched: set[tuple[int, int]] = set()

    def redirected_open(path, flags, *args, **kwargs):
        return real_open(str(data) if path == "/data" else path, flags, *args, **kwargs)

    def record_fchown(fd: int, uid: int, gid: int) -> None:
        st = os.fstat(fd)
        touched.add((st.st_dev, st.st_ino))

    with (
        patch.object(module.os, "open", side_effect=redirected_open),
        patch.object(module.os, "makedirs", return_value=None),
        patch.object(module.os, "fchown", side_effect=record_fchown),
    ):
        module.prepare_data_dir()

    external_st = external.stat()
    safe_st = safe.stat()
    assert (external_st.st_dev, external_st.st_ino) not in touched
    assert (safe_st.st_dev, safe_st.st_ino) in touched
