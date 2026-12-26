import shutil
import subprocess
import sys

import pytest

from magic.build import build_executable
from magic.compile import compile_file, compile_source
from magic.errors import MagicTypeError
from magic.jit_runner import run_jit


DROP_PROGRAM = """\
static mut trace: int = 0

def record(value: int) -> None:
    unsafe:
        trace = trace * 10 + value / 10
    print(value)

class Resource:
    value: int

    def __init__(self, value: int) -> None:
        self.value = value

impl Drop for Resource:
    def drop(mut self) -> None:
        record(self.value)

class Owner:
    field: Resource
    items: list[Resource]
    value: int

    def __init__(self) -> None:
        self.field = Resource(20)
        first: Resource = Resource(30)
        self.items = [first]
        last: Resource = Resource(40)
        append(self.items, last)
        self.value = 9

impl Drop for Owner:
    def drop(mut self) -> None:
        self.value = self.value + 1
        record(self.value)

def take(resource: Resource) -> None:
    record(50)

def exercise() -> None:
    owner: Owner = Owner()
    moved: Resource = Resource(60)
    take(moved)
    record(70)

def main() -> int:
    exercise()
    unsafe:
        if trace == 5671234:
            return 0
    return 1
"""


@pytest.mark.parametrize("aot", [False, True], ids=["jit", "aot"])
def test_drop_order_for_move_and_recursive_release(tmp_path, aot):
    source = tmp_path / "drop_probe.magic"
    source.write_text(DROP_PROGRAM, encoding="utf-8")
    if not aot:
        assert run_jit(compile_file(source), "main") == 0
        return
    if shutil.which("gcc") is None:
        pytest.skip("gcc required for AOT")
    executable = tmp_path / ("drop_probe.exe" if sys.platform == "win32" else "drop_probe")
    build_executable(compile_file(source, emit_executable=True), executable, static=False)
    result = subprocess.run([str(executable)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["50", "60", "70", "10", "20", "30", "40"]


@pytest.mark.parametrize("receiver", ["self", "ref self", "mut self, x: int"])
def test_drop_requires_exact_signature(receiver):
    source = f"class Resource:\n    pass\nimpl Drop for Resource:\n    def drop({receiver}) -> None:\n        pass\n"
    with pytest.raises(MagicTypeError, match=r"drop\(mut self\) -> None"):
        compile_source(source)


def test_drop_rejects_copy_derive():
    source = """\
#[derive(Copy)]
class Resource:
    value: int

impl Drop for Resource:
    def drop(mut self) -> None:
        pass
"""
    with pytest.raises(MagicTypeError, match="cannot derive Copy.*destructor"):
        compile_source(source)


def test_drop_is_not_an_explicit_method():
    source = DROP_PROGRAM + """\
def invalid() -> None:
    r: Resource = Resource(1)
    r.drop()
"""
    with pytest.raises(MagicTypeError, match="undefined method: Resource.drop"):
        compile_source(source)


@pytest.mark.parametrize("shared", ["Rc", "Arc"])
def test_drop_waits_for_last_strong_reference(shared):
    prelude = DROP_PROGRAM.partition("\nclass Owner:")[0]
    source = prelude + f"""
def exercise() -> None:
    first: {shared}[Resource] = Resource(10)
    if true:
        second: {shared}[Resource] = first
    unsafe:
        if trace != 0:
            trace = 9

def main() -> int:
    exercise()
    result: int = 0
    unsafe:
        result = trace
    return result
"""
    assert run_jit(compile_source(source), "main") == 1


def test_drop_dispatches_using_the_concrete_class_through_a_base_parameter():
    prelude = DROP_PROGRAM.partition("\nclass Owner:")[0]
    source = prelude + """
class Child(Resource):
    def __init__(self) -> None:
        super().__init__(20)

impl Drop for Child:
    def drop(mut self) -> None:
        record(10)

def discard(value: Resource) -> None:
    pass

def main() -> int:
    discard(Child())
    result: int = 0
    unsafe:
        result = trace
    return result
"""
    assert run_jit(compile_source(source), "main") == 12
