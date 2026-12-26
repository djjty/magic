from pathlib import Path

from llvmlite import ir

from magic.async_gather_desugar import desugar_asyncio_gather
from magic.async_transform import transform_async
from magic.codegen import LLVMCodeGen
from magic.macro_expand import expand_macros
from magic.modules import ModuleLoader, default_search_paths
from magic.result_desugar import desugar_result_try
from magic.typechecker import typecheck

p = Path(__file__).resolve().parent / "_g.magic"
p.write_text(
    """import asyncio
async def fetch(n: int) -> int:
    _: int = await asyncio.sleep_ms_async(5)
    return n * 10
async def main() -> int:
    combined = asyncio.gather(fetch(2), fetch(3))
    xs: list[int] = await combined
    return xs[0] + xs[1]
""",
    encoding="utf-8",
)
loader = ModuleLoader(default_search_paths(p.parent))
loaded = loader.load(p)
program = loader.merge(loaded)
program = expand_macros(program)
program = desugar_asyncio_gather(program)
program = desugar_result_try(program)
typecheck(program)
program = transform_async(program)

_orig = ir.IRBuilder.call


def _patched_call(self, fn, args, **kw):
    name = getattr(fn, "name", "")
    if name.endswith("_poll") and "gather" not in name:
        print("CALL", name, "fn", fn.function_type, "arg0", args[0].type if args else None)
    return _orig(self, fn, args, **kw)


ir.IRBuilder.call = _patched_call
try:
    LLVMCodeGen().emit_module(program)
except Exception as exc:
    print("ERR", exc)
finally:
    p.unlink(missing_ok=True)
