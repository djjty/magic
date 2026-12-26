"""Tests for collections.magic basic data structures."""

from pathlib import Path

from magic.compile import compile_file
from magic.jit_runner import run_jit


def _run_main(source: str, tmp_path: Path) -> int:
    main_mod = tmp_path / "main.magic"
    main_mod.write_text(source, encoding="utf-8")
    ir_text = compile_file(main_mod)
    return run_jit(ir_text, "main")


def test_deque_int_ops(tmp_path):
    code = _run_main(
        """
import collections

def main() -> int:
    d: collections.DequeInt = collections.DequeInt()
    if d.is_empty() != 1:
        return 0
    d.push_back(1)
    d.push_back(2)
    d.push_front(3)
    if d.len() != 3:
        return 1
    front: int = d.pop_front()
    back: int = d.pop_back()
    if front != 3:
        return 2
    if back != 2:
        return 3
    if d.len() != 1:
        return 4
    if d.is_empty() != 0:
        return 5
    if d.pop_front() != 1:
        return 6
    return 7
""",
        tmp_path,
    )
    assert code == 7


def test_set_int_and_set_str(tmp_path):
    code = _run_main(
        """
import collections
import str

def main() -> int:
    si: collections.SetInt = collections.SetInt()
    si.add(10)
    si.add(20)
    si.add(10)
    if si.len() != 2:
        return 0
    if si.contains(20) != 1:
        return 1
    if si.contains(99) != 0:
        return 2
    if si.remove(10) != 1:
        return 3
    if si.remove(10) != 0:
        return 4
    if si.len() != 1:
        return 5

    ss: collections.SetStr = collections.SetStr()
    ss.add("a")
    ss.add("b")
    ss.add("a")
    if ss.len() != 2:
        return 6
    if ss.contains("b") != 1:
        return 7
    if ss.remove("b") != 1:
        return 8
    if ss.len() != 1:
        return 9
    return 10
""",
        tmp_path,
    )
    assert code == 10


def test_map_str_str_and_map_str_int(tmp_path):
    code = _run_main(
        """
import collections
import str

def main() -> int:
    m: collections.MapStrStr = collections.MapStrStr()
    m.set("a", "1")
    m.set("b", "2")
    m.set("a", "9")
    if m.len() != 2:
        return 0
    if m.has("b") != 1:
        return 1
    v: str = m.get("a")
    if str.eq(v, "9") != 1:
        return 2
    if m.remove("b") != 1:
        return 3
    if m.len() != 1:
        return 4

    mi: collections.MapStrInt = collections.MapStrInt()
    mi.set("x", 5)
    mi.set("y", 7)
    mi.set("x", 11)
    if mi.get("x") != 11:
        return 5
    if mi.has("y") != 1:
        return 6
    if mi.get("missing") != 0:
        return 7
    if mi.remove("y") != 1:
        return 8
    if mi.len() != 1:
        return 9
    return 10
""",
        tmp_path,
    )
    assert code == 10


def test_stack_int_and_min_heap(tmp_path):
    code = _run_main(
        """
import collections

def main() -> int:
    st: collections.StackInt = collections.StackInt()
    st.push(1)
    st.push(2)
    st.push(3)
    if st.len() != 3:
        return 0
    if st.peek() != 3:
        return 1
    if st.pop() != 3:
        return 2
    if st.pop() != 2:
        return 3
    if st.len() != 1:
        return 4

    h: collections.MinHeap = collections.MinHeap()
    h.push(30)
    h.push(10)
    h.push(20)
    if h.peek_min() != 10:
        return 5
    if h.pop_min() != 10:
        return 6
    if h.pop_min() != 20:
        return 7
    if h.len() != 1:
        return 8
    if h.pop_min() != 30:
        return 9
    return 10
""",
        tmp_path,
    )
    assert code == 10


def test_linked_list_int(tmp_path):
    code = _run_main(
        """
import collections

def main() -> int:
    ll: collections.LinkedListInt = collections.LinkedListInt()
    if ll.is_empty() != 1:
        return 0
    ll.push_back(1)
    ll.push_front(2)
    ll.push_back(3)
    if ll.len() != 3:
        return 1
    if ll.contains(2) != 1:
        return 2
    if ll.pop_front() != 2:
        return 3
    if ll.pop_back() != 3:
        return 4
    if ll.len() != 1:
        return 5
    if ll.pop_front() != 1:
        return 6
    if ll.is_empty() != 1:
        return 7
    return 8
""",
        tmp_path,
    )
    assert code == 8


def test_bst_int(tmp_path):
    code = _run_main(
        """
import collections

def main() -> int:
    t: collections.BSTInt = collections.BSTInt()
    t.insert(5)
    t.insert(2)
    t.insert(8)
    t.insert(5)
    t.insert(1)
    if t.len() != 4:
        return 0
    if t.contains(8) != 1:
        return 1
    if t.contains(3) != 0:
        return 2
    if t.contains(1) != 1:
        return 3
    return 4
""",
        tmp_path,
    )
    assert code == 4


def test_hashmap_str_int_explicit_and_concrete(tmp_path):
    code = _run_main(
        """
import collections
from collections import HashMap

def main() -> int:
    m = HashMap[str, int]()
    m.set("a", 1)
    m.set("b", 2)
    m.set("a", 9)
    if m.len() != 2:
        return 0
    if m.has("b") != 1:
        return 1
    if m.get("a") != 9:
        return 2
    if m.get("missing") != 0:
        return 3
    if m.remove("b") != 1:
        return 4
    if m.len() != 1:
        return 5

    c: collections.HashMapStrInt = collections.HashMapStrInt()
    c.set("x", 42)
    if c.get("x") != 42:
        return 6
    return 7
""",
        tmp_path,
    )
    assert code == 7


def test_hashmap_str_str_and_hashset(tmp_path):
    code = _run_main(
        """
import collections
import str
from collections import Set

def main() -> int:
    m: collections.HashMapStrStr = collections.HashMapStrStr()
    m.set("k", "v")
    m.set("a", "b")
    if m.len() != 2:
        return 0
    got: str = m.get("k")
    if str.eq(got, "v") != 1:
        return 1
    if m.remove("a") != 1:
        return 2

    si: collections.HashSetInt = collections.HashSetInt()
    si.add(5)
    si.add(10)
    si.add(5)
    if si.len() != 2:
        return 3
    if si.contains(10) != 1:
        return 4
    if si.remove(5) != 1:
        return 5

    ss = Set[str]()
    ss.add("x")
    ss.add("y")
    ss.add("x")
    if ss.len() != 2:
        return 6
    if ss.contains("y") != 1:
        return 7
    if ss.remove("x") != 1:
        return 8
    return 9
""",
        tmp_path,
    )
    assert code == 9

