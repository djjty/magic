"""Tests for stdlib fs.magic."""

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _jit(tmp_path, source: str) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    return run_jit(compile_file(main_mod), "main")


def test_fs_exists_remove_mkdir_list_stat(tmp_path):
    dir_lit = str(tmp_path / "sub").replace("\\", "\\\\")
    file_lit = str(tmp_path / "sub" / "one.txt").replace("\\", "\\\\")
    source = (
        "import fs\n"
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    _: int = fs.mkdir("{dir_lit}")\n'
        f'    if fs.exists("{dir_lit}") == false:\n'
        "        return 0\n"
        f'    f: file.File = file.open("{file_lit}", "wb")\n'
        "    _: int = file.write(f, \"abc\")\n"
        "    _: int = file.close(f)\n"
        f'    sz: int64 = fs.stat_size("{file_lit}")\n'
        "    if sz != int64(3):\n"
        "        return 0\n"
        f'    names: list[str] = fs.list_dir("{dir_lit}")\n'
        "    if len(names) != 1:\n"
        "        return 0\n"
        "    if str.eq(names[0], \"one.txt\") == 0:\n"
        "        return 0\n"
        f'    _: int = fs.remove("{file_lit}")\n'
        f'    if fs.exists("{file_lit}"):\n'
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_fs_is_dir_is_file_and_mtime(tmp_path):
    dir_lit = str(tmp_path / "kinds").replace("\\", "\\\\")
    file_lit = str(tmp_path / "kinds" / "leaf.txt").replace("\\", "\\\\")
    missing_lit = str(tmp_path / "kinds" / "absent.txt").replace("\\", "\\\\")
    source = (
        "import fs\n"
        "import file\n\n"
        "def main():\n"
        f'    _: int = fs.mkdir("{dir_lit}")\n'
        f'    f: file.File = file.open("{file_lit}", "wb")\n'
        "    _: int = file.write(f, \"data\")\n"
        "    _: int = file.close(f)\n"
        f'    if fs.is_dir("{dir_lit}") == false:\n'
        "        return 0\n"
        f'    if fs.is_file("{dir_lit}"):\n'
        "        return 0\n"
        f'    if fs.is_file("{file_lit}") == false:\n'
        "        return 0\n"
        f'    if fs.is_dir("{file_lit}"):\n'
        "        return 0\n"
        f'    if fs.is_dir("{missing_lit}"):\n'
        "        return 0\n"
        f'    if fs.is_file("{missing_lit}"):\n'
        "        return 0\n"
        f'    when: int64 = fs.mtime("{file_lit}")\n'
        "    if when <= int64(0):\n"
        "        return 0\n"
        f'    if fs.mtime("{missing_lit}") != int64(0) - int64(1):\n'
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_fs_rename_and_rmdir(tmp_path):
    src_lit = str(tmp_path / "from.txt").replace("\\", "\\\\")
    dst_lit = str(tmp_path / "to.txt").replace("\\", "\\\\")
    dir_lit = str(tmp_path / "gone").replace("\\", "\\\\")
    source = (
        "import fs\n"
        "import file\n"
        "import str\n\n"
        "def main():\n"
        f'    f: file.File = file.open("{src_lit}", "wb")\n'
        "    _: int = file.write(f, \"payload\")\n"
        "    _: int = file.close(f)\n"
        f'    if fs.rename("{src_lit}", "{dst_lit}") != 0:\n'
        "        return 0\n"
        f'    if fs.exists("{src_lit}"):\n'
        "        return 0\n"
        f'    if fs.exists("{dst_lit}") == false:\n'
        "        return 0\n"
        f'    r: file.File = file.open("{dst_lit}", "rb")\n'
        "    body: str = file.read_all(r)\n"
        "    _: int = file.close(r)\n"
        "    if str.eq(body, \"payload\") == 0:\n"
        "        return 0\n"
        f'    _: int = fs.mkdir("{dir_lit}")\n'
        f'    if fs.rmdir("{dir_lit}") != 0:\n'
        "        return 0\n"
        f'    if fs.exists("{dir_lit}"):\n'
        "        return 0\n"
        "    return 1\n"
    )
    assert _jit(tmp_path, source) == 1


def test_fs_path_arguments_stay_usable_after_query(tmp_path):
    # is_dir / mtime / rename copy their paths internally, so a `ref` path stays
    # valid in the caller afterwards.
    dir_lit = str(tmp_path / "reuse").replace("\\", "\\\\")
    source = (
        "import fs\n\n"
        "def main():\n"
        f'    p: str = "{dir_lit}"\n'
        "    _: int = fs.mkdir(p)\n"
        "    ok: int = 0\n"
        "    if fs.is_dir(p):\n"
        "        ok = ok + 1\n"
        "    if fs.is_dir(p):\n"
        "        ok = ok + 1\n"
        "    if fs.mtime(p) > int64(0):\n"
        "        ok = ok + 1\n"
        "    if fs.exists(p):\n"
        "        ok = ok + 1\n"
        "    return ok\n"
    )
    assert _jit(tmp_path, source) == 4
