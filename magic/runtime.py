"""Runtime external symbol declarations for Magic LLVM modules."""

from __future__ import annotations

from llvmlite import ir

from magic.type_registry import OBJ_TYPE_ID_FIELD
from magic.types import FnType, ListType, MagicType, TypeAnnotation, TypeParam, list_drop_metadata, list_element_type


def callable_header_fields() -> tuple[ir.Type, ...]:
    """Magic callable ABI: strong count, entry, destructor, C entry and Send."""
    ptr = ir.IntType(8).as_pointer()
    return ir.IntType(32), ptr, ptr, ptr, ir.IntType(1)


def declare_callable_refcounts(module: ir.Module, free: ir.Function) -> dict[str, ir.Function]:
    """Reference counting for a per-instance closure; named functions are immortal."""
    i32, ptr, *_ = callable_header_fields()
    void = ir.VoidType()
    header = ir.LiteralStructType(callable_header_fields())
    zero = ir.Constant(i32, 0)
    one = ir.Constant(i32, 1)
    null = ir.Constant(ptr, None)
    signature = ir.FunctionType(void, [ptr])
    helpers = {}
    for action in ("retain", "release"):
        name = f"magic_callable_{action}"
        func = ir.Function(module, signature, name=name)
        func.linkage = "internal"
        helpers[name] = func
        builder = ir.IRBuilder(func.append_basic_block("entry"))
        raw = func.args[0]
        with builder.if_then(builder.icmp_unsigned("!=", raw, null)):
            payload = builder.bitcast(raw, header.as_pointer())
            destructor = builder.load(builder.gep(payload, [zero, ir.Constant(i32, 2)]))
            with builder.if_then(builder.icmp_unsigned("!=", destructor, null)):
                count = builder.gep(payload, [zero, zero])
                if action == "retain":
                    builder.atomic_rmw("add", count, one, "monotonic")
                else:
                    old_count = builder.atomic_rmw("sub", count, one, "acq_rel")
                    with builder.if_then(builder.icmp_unsigned("==", old_count, one)):
                        builder.call(builder.bitcast(destructor, signature.as_pointer()), [raw])
                        builder.call(free, [raw])
        builder.ret_void()
    return helpers

# Maximum byte count passed to malloc/realloc (fits in i32 for our runtime ABI).
MAX_ALLOC_BYTES: int = 0x7FFFFFFF

# Rc object header: { i32 strong, i32 weak } before class payload.
RC_HEADER_SIZE: int = 8


def struct_abi_size(struct_type: ir.LiteralStructType) -> int:
    """Compute ABI size with alignment for a literal struct type."""
    size = 0
    alignment = 1
    for elem in struct_type.elements:
        if isinstance(elem, ir.PointerType):
            field_size = 8
            field_align = 8
        elif isinstance(elem, ir.IntType):
            field_size = max(1, elem.width // 8)
            field_align = field_size
        else:
            field_size = 4
            field_align = 4
        if field_align > 1:
            size = (size + field_align - 1) // field_align * field_align
        size += field_size
        alignment = max(alignment, field_align)
    if alignment > 1:
        size = (size + alignment - 1) // alignment * alignment
    return max(size, alignment)


def declare_runtime(module: ir.Module) -> dict[str, ir.Function | ir.GlobalVariable]:
    """Declare C runtime symbols used by generated Magic code."""
    int_type = ir.IntType(32)
    void_type = ir.VoidType()
    char_type = ir.IntType(8)
    char_ptr_type = char_type.as_pointer()
    void_ptr_type = char_ptr_type

    printf_ty = ir.FunctionType(int_type, [void_ptr_type], var_arg=True)
    printf = ir.Function(module, printf_ty, name="printf")
    printf.linkage = "external"

    malloc_ty = ir.FunctionType(void_ptr_type, [int_type])
    malloc = ir.Function(module, malloc_ty, name="malloc")
    malloc.linkage = "external"

    strlen_ty = ir.FunctionType(int_type, [char_ptr_type])
    strlen = ir.Function(module, strlen_ty, name="strlen")
    strlen.linkage = "external"

    strcpy_ty = ir.FunctionType(char_ptr_type, [char_ptr_type, char_ptr_type])
    strcpy = ir.Function(module, strcpy_ty, name="strcpy")
    strcpy.linkage = "external"

    memmove_ty = ir.FunctionType(char_ptr_type, [char_ptr_type, char_ptr_type, int_type])
    memmove = ir.Function(module, memmove_ty, name="memmove")
    memmove.linkage = "external"

    getenv_ty = ir.FunctionType(char_ptr_type, [char_ptr_type])
    getenv = ir.Function(module, getenv_ty, name="getenv")
    getenv.linkage = "external"

    strcmp_ty = ir.FunctionType(int_type, [char_ptr_type, char_ptr_type])
    strcmp = ir.Function(module, strcmp_ty, name="strcmp")
    strcmp.linkage = "external"

    atoi_ty = ir.FunctionType(int_type, [char_ptr_type])
    atoi = ir.Function(module, atoi_ty, name="atoi")
    atoi.linkage = "external"

    rand_ty = ir.FunctionType(int_type, [])
    rand = ir.Function(module, rand_ty, name="rand")
    rand.linkage = "external"

    srand_ty = ir.FunctionType(void_type, [int_type])
    srand = ir.Function(module, srand_ty, name="srand")
    srand.linkage = "external"

    i64_type = ir.IntType(64)
    time_ty = ir.FunctionType(i64_type, [i64_type.as_pointer()])
    time_fn = ir.Function(module, time_ty, name="time")
    time_fn.linkage = "external"

    snprintf_ty = ir.FunctionType(int_type, [char_ptr_type, int_type, char_ptr_type], var_arg=True)
    snprintf = ir.Function(module, snprintf_ty, name="snprintf")
    snprintf.linkage = "external"

    http_get_ty = ir.FunctionType(char_ptr_type, [char_ptr_type])
    http_get = ir.Function(module, http_get_ty, name="__http_get")
    http_get.linkage = "external"

    exit_ty = ir.FunctionType(void_type, [int_type])
    exit_fn = ir.Function(module, exit_ty, name="exit")
    exit_fn.linkage = "external"

    double_type = ir.DoubleType()

    def _declare_external(name: str, fnty: ir.FunctionType) -> ir.Function:
        fn = ir.Function(module, fnty, name=name)
        fn.linkage = "external"
        return fn

    arena_signatures = {
        "__arena_new": (i64_type, []),
        "__arena_free": (int_type, [i64_type]),
        "__arena_alloc_str": (i64_type, [i64_type, char_ptr_type]),
        "__arena_alloc_list": (i64_type, [i64_type, void_ptr_type]),
        "__arena_live": (int_type, [i64_type]),
        "__arena_str_copy": (char_ptr_type, [i64_type, i64_type, int_type]),
        "__arena_list_get": (int_type, [i64_type, i64_type, int_type]),
    }
    arena_functions = {
        name: _declare_external(name, ir.FunctionType(result, args))
        for name, (result, args) in arena_signatures.items()
    }

    magic_set_argv = _declare_external(
        "magic_set_argv",
        ir.FunctionType(void_type, [int_type, char_ptr_type.as_pointer()]),
    )
    magic_argc = _declare_external("magic_argc", ir.FunctionType(int_type, []))
    magic_argv_strdup = _declare_external(
        "magic_argv_strdup",
        ir.FunctionType(char_ptr_type, [int_type]),
    )
    magic_read_stdin_line = _declare_external(
        "magic_read_stdin_line",
        ir.FunctionType(char_ptr_type, []),
    )
    magic_get_argv_list = _declare_external(
        "magic_get_argv_list",
        ir.FunctionType(void_ptr_type, []),
    )
    magic_handle_close = _declare_external(
        "magic_handle_close",
        ir.FunctionType(void_type, [i64_type]),
    )

    time64_fn = _declare_external("__time64", ir.FunctionType(i64_type, []))
    now_ms_fn = _declare_external("__now_ms", ir.FunctionType(i64_type, []))
    monotonic_ms_fn = _declare_external("__monotonic_ms", ir.FunctionType(i64_type, []))
    perf_counter_fn = _declare_external("__perf_counter", ir.FunctionType(i64_type, []))
    sleep_ms_fn = _declare_external("__sleep_ms", ir.FunctionType(int_type, [int_type]))
    apply_fn_i32_i32 = _declare_external(
        "__apply_fn_i32_i32",
        ir.FunctionType(int_type, [char_ptr_type, int_type, int_type]),
    )
    thread_spawn_fn = _declare_external(
        "__thread_spawn",
        ir.FunctionType(i64_type, [char_ptr_type, i64_type]),
    )
    thread_spawn_env = _declare_external(
        "__thread_spawn_env",
        ir.FunctionType(i64_type, [char_ptr_type, char_ptr_type, char_ptr_type]),
    )
    thread_join_fn = _declare_external("__thread_join", ir.FunctionType(i64_type, [i64_type]))
    thread_join_checked_fn = _declare_external(
        "__thread_join_checked", ir.FunctionType(i64_type, [i64_type, int_type.as_pointer()])
    )
    mutex_new_fn = _declare_external("__mutex_new", ir.FunctionType(i64_type, []))
    mutex_lock_fn = _declare_external("__mutex_lock", ir.FunctionType(void_type, [i64_type]))
    mutex_unlock_fn = _declare_external("__mutex_unlock", ir.FunctionType(void_type, [i64_type]))
    mutex_free_fn = _declare_external("__mutex_free", ir.FunctionType(void_type, [i64_type]))
    chan_new_fn = _declare_external("__chan_new", ir.FunctionType(i64_type, [i64_type]))
    chan_send_fn = _declare_external(
        "__chan_send",
        ir.FunctionType(int_type, [i64_type, i64_type]),
    )
    chan_recv_fn = _declare_external("__chan_recv", ir.FunctionType(i64_type, [i64_type]))
    chan_close_fn = _declare_external("__chan_close", ir.FunctionType(void_type, [i64_type]))
    par_for_sum_fn = _declare_external(
        "__par_for_sum_i32",
        ir.FunctionType(i64_type, [char_ptr_type, char_ptr_type, int_type]),
    )
    executor_submit_fn = _declare_external(
        "__executor_submit",
        ir.FunctionType(i64_type, [char_ptr_type, i64_type]),
    )
    executor_poll_fn = _declare_external("__executor_poll", ir.FunctionType(int_type, [i64_type]))
    executor_result_fn = _declare_external("__executor_result", ir.FunctionType(int_type, [i64_type]))
    sync_bump_arc_i32_fn = _declare_external(
        "magic_sync_bump_arc_i32",
        ir.FunctionType(int_type, [i64_type, int_type, int_type]),
    )
    obj_ptr_i64_fn = _declare_external(
        "magic_obj_ptr_i64",
        ir.FunctionType(i64_type, [char_ptr_type]),
    )

    getcwd_fn = _declare_external("__getcwd", ir.FunctionType(char_ptr_type, []))
    getpid_fn = _declare_external("__getpid", ir.FunctionType(int_type, []))
    setenv_fn = _declare_external(
        "__setenv",
        ir.FunctionType(int_type, [char_ptr_type, char_ptr_type]),
    )
    write_stderr_fn = _declare_external(
        "__write_stderr",
        ir.FunctionType(int_type, [char_ptr_type]),
    )
    write_stdout_fn = _declare_external(
        "__write_stdout",
        ir.FunctionType(int_type, [char_ptr_type]),
    )
    platform_fn = _declare_external("__platform", ir.FunctionType(char_ptr_type, []))

    fs_open_fn = _declare_external(
        "__fs_open",
        ir.FunctionType(i64_type, [char_ptr_type, char_ptr_type]),
    )
    fs_read_all_fn = _declare_external(
        "__fs_read_all",
        ir.FunctionType(char_ptr_type, [i64_type]),
    )
    fs_write_fn = _declare_external(
        "__fs_write",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    fs_close_fn = _declare_external("__fs_close", ir.FunctionType(int_type, [i64_type]))
    fs_flush_fn = _declare_external("__fs_flush", ir.FunctionType(int_type, [i64_type]))
    fs_seek_fn = _declare_external(
        "__fs_seek",
        ir.FunctionType(int_type, [i64_type, i64_type, int_type]),
    )
    fs_tell_fn = _declare_external("__fs_tell", ir.FunctionType(i64_type, [i64_type]))
    fs_eof_fn = _declare_external("__fs_eof", ir.FunctionType(int_type, [i64_type]))
    fs_read_byte_fn = _declare_external("__fs_read_byte", ir.FunctionType(int_type, [i64_type]))
    fs_write_byte_fn = _declare_external(
        "__fs_write_byte",
        ir.FunctionType(int_type, [i64_type, int_type]),
    )
    fs_read_line_fn = _declare_external("__fs_read_line", ir.FunctionType(int_type, [i64_type]))
    fs_line_byte_fn = _declare_external("__fs_line_byte", ir.FunctionType(int_type, [int_type]))
    fs_exists_fn = _declare_external("__fs_exists", ir.FunctionType(int_type, [char_ptr_type]))
    fs_remove_fn = _declare_external("__fs_remove", ir.FunctionType(int_type, [char_ptr_type]))
    fs_rmdir_fn = _declare_external("__fs_rmdir", ir.FunctionType(int_type, [char_ptr_type]))
    fs_mkdir_fn = _declare_external("__fs_mkdir", ir.FunctionType(int_type, [char_ptr_type]))
    fs_list_dir_fn = _declare_external(
        "__fs_list_dir",
        ir.FunctionType(char_ptr_type, [char_ptr_type]),
    )
    fs_stat_size_fn = _declare_external(
        "__fs_stat_size",
        ir.FunctionType(i64_type, [char_ptr_type]),
    )
    fs_is_dir_fn = _declare_external("__fs_is_dir", ir.FunctionType(int_type, [char_ptr_type]))
    fs_mtime_fn = _declare_external("__fs_mtime", ir.FunctionType(i64_type, [char_ptr_type]))
    fs_rename_fn = _declare_external(
        "__fs_rename",
        ir.FunctionType(int_type, [char_ptr_type, char_ptr_type]),
    )

    http_post_fn = _declare_external(
        "__http_post",
        ir.FunctionType(char_ptr_type, [char_ptr_type, char_ptr_type]),
    )
    http_get_ex_fn = _declare_external(
        "__http_get_ex",
        ir.FunctionType(char_ptr_type, [char_ptr_type, char_ptr_type, int_type]),
    )
    http_last_error_fn = _declare_external("__http_last_error", ir.FunctionType(int_type, []))
    http_last_status_fn = _declare_external("__http_last_status", ir.FunctionType(int_type, []))
    https_available_fn = _declare_external("__https_available", ir.FunctionType(int_type, []))
    hash_md5_fn = _declare_external("__hash_md5", ir.FunctionType(char_ptr_type, [char_ptr_type]))
    hash_sha256_fn = _declare_external("__hash_sha256", ir.FunctionType(char_ptr_type, [char_ptr_type]))
    hash_ctx_new_fn = _declare_external("__hash_ctx_new", ir.FunctionType(i64_type, [int_type]))
    hash_ctx_update_fn = _declare_external(
        "__hash_ctx_update",
        ir.FunctionType(int_type, [i64_type, int_type]),
    )
    hash_ctx_final_fn = _declare_external("__hash_ctx_final", ir.FunctionType(int_type, [i64_type]))
    hash_ctx_digest_len_fn = _declare_external(
        "__hash_ctx_digest_len",
        ir.FunctionType(int_type, [i64_type]),
    )
    hash_ctx_digest_byte_fn = _declare_external(
        "__hash_ctx_digest_byte",
        ir.FunctionType(int_type, [i64_type, int_type]),
    )
    hash_ctx_free_fn = _declare_external("__hash_ctx_free", ir.FunctionType(int_type, [i64_type]))
    sock_connect_fn = _declare_external(
        "__sock_connect",
        ir.FunctionType(i64_type, [char_ptr_type, int_type]),
    )
    sock_connect_begin_fn = _declare_external(
        "__sock_connect_begin",
        ir.FunctionType(i64_type, [char_ptr_type, int_type]),
    )
    sock_connect_poll_fn = _declare_external(
        "__sock_connect_poll",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_ready_read_fn = _declare_external(
        "__sock_ready_read",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_ready_write_fn = _declare_external(
        "__sock_ready_write",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_send_fn = _declare_external(
        "__sock_send",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    sock_recv_fn = _declare_external(
        "__sock_recv",
        ir.FunctionType(char_ptr_type, [i64_type, int_type]),
    )
    sock_close_fn = _declare_external("__sock_close", ir.FunctionType(int_type, [i64_type]))
    sock_set_nonblocking_fn = _declare_external(
        "__sock_set_nonblocking",
        ir.FunctionType(int_type, [i64_type, int_type]),
    )
    sock_raw_fd_fn = _declare_external("__sock_raw_fd", ir.FunctionType(i64_type, [i64_type]))
    sock_listen_fn = _declare_external(
        "__sock_listen",
        ir.FunctionType(i64_type, [char_ptr_type, int_type, int_type]),
    )
    sock_local_port_fn = _declare_external(
        "__sock_local_port",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_accept_fn = _declare_external("__sock_accept", ir.FunctionType(i64_type, [i64_type]))
    sock_accept_nb_fn = _declare_external("__sock_accept_nb", ir.FunctionType(i64_type, [i64_type]))
    sock_accept_timeout_fn = _declare_external(
        "__sock_accept_timeout",
        ir.FunctionType(i64_type, [i64_type, int_type]),
    )
    sock_ready_accept_fn = _declare_external(
        "__sock_ready_accept",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_udp_open_fn = _declare_external(
        "__sock_udp_open",
        ir.FunctionType(i64_type, [char_ptr_type, int_type]),
    )
    sock_udp_connect_fn = _declare_external(
        "__sock_udp_connect",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, int_type]),
    )
    sock_sendto_fn = _declare_external(
        "__sock_sendto",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, int_type, char_ptr_type]),
    )
    sock_peer_port_fn = _declare_external(
        "__sock_peer_port",
        ir.FunctionType(int_type, [i64_type]),
    )
    sock_peer_ip4_fn = _declare_external("__sock_peer_ip4", ir.FunctionType(i64_type, [i64_type]))
    sock_set_timeout_fn = _declare_external(
        "__sock_set_timeout",
        ir.FunctionType(int_type, [i64_type, int_type]),
    )
    poll_wait_ms_fn = _declare_external("__poll_wait_ms", ir.FunctionType(int_type, [int_type]))
    poll_register_sock_fn = _declare_external(
        "__poll_register_sock",
        ir.FunctionType(int_type, [i64_type]),
    )
    process_run_fn = _declare_external("__process_run", ir.FunctionType(int_type, [char_ptr_type]))
    process_run_capture_fn = _declare_external(
        "__process_run_capture",
        ir.FunctionType(char_ptr_type, [char_ptr_type]),
    )
    process_run_timeout_fn = _declare_external(
        "__process_run_timeout",
        ir.FunctionType(int_type, [char_ptr_type, int_type]),
    )
    log_set_level_fn = _declare_external("__log_set_level", ir.FunctionType(int_type, [int_type]))
    log_get_level_fn = _declare_external("__log_get_level", ir.FunctionType(int_type, []))
    log_set_sink_fn = _declare_external("__log_set_sink", ir.FunctionType(i64_type, [i64_type]))
    log_get_sink_fn = _declare_external("__log_get_sink", ir.FunctionType(i64_type, []))
    wh_seed_fn = _declare_external("__wh_seed", ir.FunctionType(int_type, [int_type]))
    wh_next_fn = _declare_external("__wh_next", ir.FunctionType(int_type, []))
    wh_float_fn = _declare_external("__wh_float", ir.FunctionType(double_type, []))
    tz_local_offset_fn = _declare_external("__tz_local_offset_minutes", ir.FunctionType(int_type, []))

    hash_int_fn = _declare_external("__hash_int", ir.FunctionType(i64_type, [i64_type]))
    hash_str_fn = _declare_external("__hash_str", ir.FunctionType(i64_type, [char_ptr_type]))

    # Generic (monomorphized) hash table from magic_gmap.c. Keys and values are
    # opaque byte blobs; codegen selects the string or normalized-word Hash/Eq
    # callbacks for each `HashMap[K, V]` / `Set[T]` instantiation.
    gmap_hash_fn_ty = ir.FunctionType(i64_type, [char_ptr_type])
    gmap_eq_fn_ty = ir.FunctionType(int_type, [char_ptr_type, char_ptr_type])
    gmap_new_fn = _declare_external(
        "__gmap_new",
        ir.FunctionType(
            i64_type,
            [int_type, int_type, int_type, int_type, char_ptr_type, char_ptr_type],
        ),
    )
    gmap_set_fn = _declare_external(
        "__gmap_set",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, char_ptr_type]),
    )
    gmap_has_fn = _declare_external(
        "__gmap_has",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    gmap_get_fn = _declare_external(
        "__gmap_get",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, char_ptr_type]),
    )
    gmap_remove_fn = _declare_external(
        "__gmap_remove",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    gmap_len_fn = _declare_external("__gmap_len", ir.FunctionType(i64_type, [i64_type]))
    gmap_free_fn = _declare_external("__gmap_free", ir.FunctionType(void_type, [i64_type]))
    gmap_iter_next_fn = _declare_external(
        "__gmap_iter_next",
        ir.FunctionType(
            int_type,
            [i64_type, i64_type.as_pointer(), char_ptr_type, char_ptr_type],
        ),
    )
    gmap_hash_str_slot_fn = _declare_external("__gmap_hash_str_slot", gmap_hash_fn_ty)
    gmap_eq_str_slot_fn = _declare_external("__gmap_eq_str_slot", gmap_eq_fn_ty)
    gmap_hash_word_slot_fn = _declare_external("__gmap_hash_word_slot", gmap_hash_fn_ty)
    gmap_eq_word_slot_fn = _declare_external("__gmap_eq_word_slot", gmap_eq_fn_ty)

    map_new_fn = _declare_external("__map_new", ir.FunctionType(i64_type, [int_type, int_type]))
    map_free_fn = _declare_external("__map_free", ir.FunctionType(void_type, [i64_type]))
    map_len_fn = _declare_external("__map_len", ir.FunctionType(int_type, [i64_type]))
    map_has_str_fn = _declare_external(
        "__map_has_str",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    map_get_str_int_fn = _declare_external(
        "__map_get_str_int",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, int_type]),
    )
    map_get_str_str_fn = _declare_external(
        "__map_get_str_str",
        ir.FunctionType(char_ptr_type, [i64_type, char_ptr_type, char_ptr_type]),
    )
    map_set_str_int_fn = _declare_external(
        "__map_set_str_int",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, int_type]),
    )
    map_set_str_str_fn = _declare_external(
        "__map_set_str_str",
        ir.FunctionType(int_type, [i64_type, char_ptr_type, char_ptr_type]),
    )
    map_remove_str_fn = _declare_external(
        "__map_remove_str",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    map_has_int_fn = _declare_external(
        "__map_has_int",
        ir.FunctionType(int_type, [i64_type, i64_type]),
    )
    map_set_int_int_fn = _declare_external(
        "__map_set_int_int",
        ir.FunctionType(int_type, [i64_type, i64_type, int_type]),
    )
    map_get_int_int_fn = _declare_external(
        "__map_get_int_int",
        ir.FunctionType(int_type, [i64_type, i64_type, int_type]),
    )
    map_set_int_str_fn = _declare_external(
        "__map_set_int_str",
        ir.FunctionType(int_type, [i64_type, i64_type, char_ptr_type]),
    )
    map_get_int_str_fn = _declare_external(
        "__map_get_int_str",
        ir.FunctionType(char_ptr_type, [i64_type, i64_type, char_ptr_type]),
    )
    map_remove_int_fn = _declare_external(
        "__map_remove_int",
        ir.FunctionType(int_type, [i64_type, i64_type]),
    )
    grapheme_len_fn = _declare_external("__grapheme_len", ir.FunctionType(int_type, [char_ptr_type]))
    grapheme_at_fn = _declare_external(
        "__grapheme_at",
        ir.FunctionType(int_type, [char_ptr_type, int_type]),
    )
    set_new_fn = _declare_external("__set_new", ir.FunctionType(i64_type, [int_type]))
    set_free_fn = _declare_external("__set_free", ir.FunctionType(void_type, [i64_type]))
    set_len_fn = _declare_external("__set_len", ir.FunctionType(int_type, [i64_type]))
    set_contains_int_fn = _declare_external(
        "__set_contains_int",
        ir.FunctionType(int_type, [i64_type, i64_type]),
    )
    set_add_int_fn = _declare_external(
        "__set_add_int",
        ir.FunctionType(void_type, [i64_type, i64_type]),
    )
    set_remove_int_fn = _declare_external(
        "__set_remove_int",
        ir.FunctionType(int_type, [i64_type, i64_type]),
    )
    set_contains_str_fn = _declare_external(
        "__set_contains_str",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )
    set_add_str_fn = _declare_external(
        "__set_add_str",
        ir.FunctionType(void_type, [i64_type, char_ptr_type]),
    )
    set_remove_str_fn = _declare_external(
        "__set_remove_str",
        ir.FunctionType(int_type, [i64_type, char_ptr_type]),
    )

    int64_to_str_fn = _declare_external(
        "__int64_to_str",
        ir.FunctionType(char_ptr_type, [i64_type]),
    )
    str_to_int64_fn = _declare_external(
        "__str_to_int64",
        ir.FunctionType(i64_type, [char_ptr_type]),
    )
    float64_to_str_fn = _declare_external(
        "__float64_to_str",
        ir.FunctionType(char_ptr_type, [double_type]),
    )
    str_to_float64_fn = _declare_external(
        "__str_to_float64",
        ir.FunctionType(double_type, [char_ptr_type]),
    )

    int_fmt_bytes = b"%d\n\x00"
    int_fmt_type = ir.ArrayType(char_type, len(int_fmt_bytes))
    int_fmt_global = ir.GlobalVariable(module, int_fmt_type, name="magic_print_fmt")
    int_fmt_global.linkage = "private"
    int_fmt_global.global_constant = True
    int_fmt_global.initializer = ir.Constant(int_fmt_type, bytearray(int_fmt_bytes))

    uint_fmt_bytes = b"%u\n\x00"
    uint_fmt_type = ir.ArrayType(char_type, len(uint_fmt_bytes))
    uint_fmt_global = ir.GlobalVariable(module, uint_fmt_type, name="magic_print_uint_fmt")
    uint_fmt_global.linkage = "private"
    uint_fmt_global.global_constant = True
    uint_fmt_global.initializer = ir.Constant(uint_fmt_type, bytearray(uint_fmt_bytes))

    i64_fmt_bytes = b"%lld\n\x00"
    i64_fmt_type = ir.ArrayType(char_type, len(i64_fmt_bytes))
    i64_fmt_global = ir.GlobalVariable(module, i64_fmt_type, name="magic_print_i64_fmt")
    i64_fmt_global.linkage = "private"
    i64_fmt_global.global_constant = True
    i64_fmt_global.initializer = ir.Constant(i64_fmt_type, bytearray(i64_fmt_bytes))

    uint64_fmt_bytes = b"%llu\n\x00"
    uint64_fmt_type = ir.ArrayType(char_type, len(uint64_fmt_bytes))
    uint64_fmt_global = ir.GlobalVariable(module, uint64_fmt_type, name="magic_print_uint64_fmt")
    uint64_fmt_global.linkage = "private"
    uint64_fmt_global.global_constant = True
    uint64_fmt_global.initializer = ir.Constant(uint64_fmt_type, bytearray(uint64_fmt_bytes))

    float_fmt_bytes = b"%f\n\x00"
    float_fmt_type = ir.ArrayType(char_type, len(float_fmt_bytes))
    float_fmt_global = ir.GlobalVariable(module, float_fmt_type, name="magic_print_float_fmt")
    float_fmt_global.linkage = "private"
    float_fmt_global.global_constant = True
    float_fmt_global.initializer = ir.Constant(float_fmt_type, bytearray(float_fmt_bytes))

    str_fmt_bytes = b"%s\n\x00"
    str_fmt_type = ir.ArrayType(char_type, len(str_fmt_bytes))
    str_fmt_global = ir.GlobalVariable(module, str_fmt_type, name="magic_print_str_fmt")
    str_fmt_global.linkage = "private"
    str_fmt_global.global_constant = True
    str_fmt_global.initializer = ir.Constant(str_fmt_type, bytearray(str_fmt_bytes))

    empty_str_bytes = b"\x00"
    empty_str_type = ir.ArrayType(char_type, len(empty_str_bytes))
    empty_str_global = ir.GlobalVariable(module, empty_str_type, name="magic_empty_str")
    empty_str_global.linkage = "private"
    empty_str_global.global_constant = True
    empty_str_global.initializer = ir.Constant(empty_str_type, bytearray(empty_str_bytes))

    int_to_str_fmt_bytes = b"%d\x00"
    int_to_str_fmt_type = ir.ArrayType(char_type, len(int_to_str_fmt_bytes))
    int_to_str_fmt_global = ir.GlobalVariable(module, int_to_str_fmt_type, name="magic_int_to_str_fmt")
    int_to_str_fmt_global.linkage = "private"
    int_to_str_fmt_global.global_constant = True
    int_to_str_fmt_global.initializer = ir.Constant(int_to_str_fmt_type, bytearray(int_to_str_fmt_bytes))

    error_global = ir.GlobalVariable(module, int_type, name="magic_error")
    error_global.linkage = "private"
    error_global.initializer = ir.Constant(int_type, 0)

    error_type_global = ir.GlobalVariable(module, int_type, name="magic_error_type")
    error_type_global.linkage = "private"
    error_type_global.initializer = ir.Constant(int_type, 0)

    error_msg_global = ir.GlobalVariable(module, char_ptr_type, name="magic_error_msg")
    error_msg_global.linkage = "private"
    error_msg_global.initializer = ir.Constant(char_ptr_type, None)

    return {
        "printf": printf,
        "malloc": malloc,
        "strlen": strlen,
        "strcpy": strcpy,
        "memmove": memmove,
        "getenv": getenv,
        "strcmp": strcmp,
        "atoi": atoi,
        "rand": rand,
        "srand": srand,
        "time": time_fn,
        "snprintf": snprintf,
        "__http_get": http_get,
        "__http_post": http_post_fn,
        "__http_get_ex": http_get_ex_fn,
        "__http_last_error": http_last_error_fn,
        "__http_last_status": http_last_status_fn,
        "__https_available": https_available_fn,
        "__hash_md5": hash_md5_fn,
        "__hash_sha256": hash_sha256_fn,
        "__sock_connect": sock_connect_fn,
        "__sock_connect_begin": sock_connect_begin_fn,
        "__sock_connect_poll": sock_connect_poll_fn,
        "__sock_ready_read": sock_ready_read_fn,
        "__sock_ready_write": sock_ready_write_fn,
        "__sock_send": sock_send_fn,
        "__sock_recv": sock_recv_fn,
        "__sock_close": sock_close_fn,
        "__sock_set_nonblocking": sock_set_nonblocking_fn,
        "__sock_raw_fd": sock_raw_fd_fn,
        "__sock_listen": sock_listen_fn,
        "__sock_local_port": sock_local_port_fn,
        "__sock_accept": sock_accept_fn,
        "__sock_accept_nb": sock_accept_nb_fn,
        "__sock_accept_timeout": sock_accept_timeout_fn,
        "__sock_ready_accept": sock_ready_accept_fn,
        "__sock_udp_open": sock_udp_open_fn,
        "__sock_udp_connect": sock_udp_connect_fn,
        "__sock_sendto": sock_sendto_fn,
        "__sock_peer_port": sock_peer_port_fn,
        "__sock_peer_ip4": sock_peer_ip4_fn,
        "__sock_set_timeout": sock_set_timeout_fn,
        "__poll_wait_ms": poll_wait_ms_fn,
        "__poll_register_sock": poll_register_sock_fn,
        "__process_run": process_run_fn,
        "__process_run_capture": process_run_capture_fn,
        "__process_run_timeout": process_run_timeout_fn,
        "__log_set_level": log_set_level_fn,
        "__log_get_level": log_get_level_fn,
        "__log_set_sink": log_set_sink_fn,
        "__log_get_sink": log_get_sink_fn,
        "__wh_seed": wh_seed_fn,
        "__wh_next": wh_next_fn,
        "__wh_float": wh_float_fn,
        "__hash_ctx_new": hash_ctx_new_fn,
        "__hash_ctx_update": hash_ctx_update_fn,
        "__hash_ctx_final": hash_ctx_final_fn,
        "__hash_ctx_digest_len": hash_ctx_digest_len_fn,
        "__hash_ctx_digest_byte": hash_ctx_digest_byte_fn,
        "__hash_ctx_free": hash_ctx_free_fn,
        "__tz_local_offset_minutes": tz_local_offset_fn,
        "exit": exit_fn,
        "magic_set_argv": magic_set_argv,
        "magic_argc": magic_argc,
        "magic_argv_strdup": magic_argv_strdup,
        "magic_read_stdin_line": magic_read_stdin_line,
        "magic_get_argv_list": magic_get_argv_list,
        "magic_handle_close": magic_handle_close,
        "__time64": time64_fn,
        "__now_ms": now_ms_fn,
        "__monotonic_ms": monotonic_ms_fn,
        "__perf_counter": perf_counter_fn,
        "__sleep_ms": sleep_ms_fn,
        "__apply_fn_i32_i32": apply_fn_i32_i32,
        "__thread_spawn": thread_spawn_fn,
        "__thread_spawn_env": thread_spawn_env,
        **arena_functions,
        "__thread_join": thread_join_fn,
        "__thread_join_checked": thread_join_checked_fn,
        "__mutex_new": mutex_new_fn,
        "__mutex_lock": mutex_lock_fn,
        "__mutex_unlock": mutex_unlock_fn,
        "__mutex_free": mutex_free_fn,
        "__chan_new": chan_new_fn,
        "__chan_send": chan_send_fn,
        "__chan_recv": chan_recv_fn,
        "__chan_close": chan_close_fn,
        "__par_for_sum_i32": par_for_sum_fn,
        "__executor_submit": executor_submit_fn,
        "__executor_poll": executor_poll_fn,
        "__executor_result": executor_result_fn,
        "magic_sync_bump_arc_i32": sync_bump_arc_i32_fn,
        "magic_obj_ptr_i64": obj_ptr_i64_fn,
        "__getcwd": getcwd_fn,
        "__getpid": getpid_fn,
        "__setenv": setenv_fn,
        "__write_stderr": write_stderr_fn,
        "__write_stdout": write_stdout_fn,
        "__platform": platform_fn,
        "__fs_open": fs_open_fn,
        "__fs_read_all": fs_read_all_fn,
        "__fs_write": fs_write_fn,
        "__fs_close": fs_close_fn,
        "__fs_flush": fs_flush_fn,
        "__fs_seek": fs_seek_fn,
        "__fs_tell": fs_tell_fn,
        "__fs_eof": fs_eof_fn,
        "__fs_read_byte": fs_read_byte_fn,
        "__fs_write_byte": fs_write_byte_fn,
        "__fs_read_line": fs_read_line_fn,
        "__fs_line_byte": fs_line_byte_fn,
        "__fs_exists": fs_exists_fn,
        "__fs_remove": fs_remove_fn,
        "__fs_rmdir": fs_rmdir_fn,
        "__fs_mkdir": fs_mkdir_fn,
        "__fs_list_dir": fs_list_dir_fn,
        "__fs_stat_size": fs_stat_size_fn,
        "__fs_is_dir": fs_is_dir_fn,
        "__fs_mtime": fs_mtime_fn,
        "__fs_rename": fs_rename_fn,
        "__int64_to_str": int64_to_str_fn,
        "__str_to_int64": str_to_int64_fn,
        "__float64_to_str": float64_to_str_fn,
        "__str_to_float64": str_to_float64_fn,
        "__hash_int": hash_int_fn,
        "__hash_str": hash_str_fn,
        "__gmap_new": gmap_new_fn,
        "__gmap_set": gmap_set_fn,
        "__gmap_has": gmap_has_fn,
        "__gmap_get": gmap_get_fn,
        "__gmap_remove": gmap_remove_fn,
        "__gmap_len": gmap_len_fn,
        "__gmap_free": gmap_free_fn,
        "__gmap_iter_next": gmap_iter_next_fn,
        "__gmap_hash_str_slot": gmap_hash_str_slot_fn,
        "__gmap_eq_str_slot": gmap_eq_str_slot_fn,
        "__gmap_hash_word_slot": gmap_hash_word_slot_fn,
        "__gmap_eq_word_slot": gmap_eq_word_slot_fn,
        "__map_new": map_new_fn,
        "__map_free": map_free_fn,
        "__map_len": map_len_fn,
        "__map_has_str": map_has_str_fn,
        "__map_get_str_int": map_get_str_int_fn,
        "__map_get_str_str": map_get_str_str_fn,
        "__map_set_str_int": map_set_str_int_fn,
        "__map_set_str_str": map_set_str_str_fn,
        "__map_remove_str": map_remove_str_fn,
        "__map_has_int": map_has_int_fn,
        "__map_set_int_int": map_set_int_int_fn,
        "__map_get_int_int": map_get_int_int_fn,
        "__map_set_int_str": map_set_int_str_fn,
        "__map_get_int_str": map_get_int_str_fn,
        "__map_remove_int": map_remove_int_fn,
        "grapheme_len": grapheme_len_fn,
        "grapheme_at": grapheme_at_fn,
        "__set_new": set_new_fn,
        "__set_free": set_free_fn,
        "__set_len": set_len_fn,
        "__set_contains_int": set_contains_int_fn,
        "__set_add_int": set_add_int_fn,
        "__set_remove_int": set_remove_int_fn,
        "__set_contains_str": set_contains_str_fn,
        "__set_add_str": set_add_str_fn,
        "__set_remove_str": set_remove_str_fn,
        "int_to_str_fmt": int_to_str_fmt_global,
        "print_fmt": int_fmt_global,
        "print_uint_fmt": uint_fmt_global,
        "print_i64_fmt": i64_fmt_global,
        "print_uint64_fmt": uint64_fmt_global,
        "print_float_fmt": float_fmt_global,
        "print_str_fmt": str_fmt_global,
        "empty_str": empty_str_global,
        "error_global": error_global,
        "error_type_global": error_type_global,
        "error_msg_global": error_msg_global,
    }


def declare_exception_helpers(
    module: ir.Module,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    *,
    threaded: bool = False,
) -> dict[str, ir.Function]:
    """Declare in-module helpers for lightweight exception handling."""
    int_type = ir.IntType(32)
    void_type = ir.VoidType()
    char_ptr_type = ir.IntType(8).as_pointer()
    if threaded:
        # Native TLS works for both GCC AOT and Windows MCJIT, where LLVM
        # cannot allocate module-level thread_local globals.
        signatures = {
            "magic_raise": (void_type, [int_type, int_type, char_ptr_type]),
            "magic_clear_error": (void_type, []),
            "magic_get_error": (int_type, []),
            "magic_get_error_type": (int_type, []),
            "magic_get_error_message": (char_ptr_type, []),
        }
        return {
            name: ir.Function(module, ir.FunctionType(result, args), name=f"__thread_{name}")
            for name, (result, args) in signatures.items()
        }
    error_global = runtime["error_global"]
    error_type_global = runtime["error_type_global"]
    error_msg_global = runtime["error_msg_global"]

    raise_ty = ir.FunctionType(void_type, [int_type, int_type, char_ptr_type])
    magic_raise = ir.Function(module, raise_ty, name="magic_raise")
    raise_block = magic_raise.append_basic_block("entry")
    raise_builder = ir.IRBuilder(raise_block)
    raise_builder.store(magic_raise.args[0], error_global)
    raise_builder.store(magic_raise.args[1], error_type_global)
    raise_builder.store(magic_raise.args[2], error_msg_global)
    raise_builder.ret_void()

    clear_ty = ir.FunctionType(void_type, [])
    magic_clear_error = ir.Function(module, clear_ty, name="magic_clear_error")
    clear_block = magic_clear_error.append_basic_block("entry")
    clear_builder = ir.IRBuilder(clear_block)
    clear_builder.store(ir.Constant(int_type, 0), error_global)
    clear_builder.store(ir.Constant(int_type, 0), error_type_global)
    clear_builder.store(ir.Constant(char_ptr_type, None), error_msg_global)
    clear_builder.ret_void()

    get_error_ty = ir.FunctionType(int_type, [])
    magic_get_error = ir.Function(module, get_error_ty, name="magic_get_error")
    get_block = magic_get_error.append_basic_block("entry")
    get_builder = ir.IRBuilder(get_block)
    value = get_builder.load(error_global, name="err")
    get_builder.ret(value)

    get_error_type_ty = ir.FunctionType(int_type, [])
    magic_get_error_type = ir.Function(module, get_error_type_ty, name="magic_get_error_type")
    get_type_block = magic_get_error_type.append_basic_block("entry")
    get_type_builder = ir.IRBuilder(get_type_block)
    type_value = get_type_builder.load(error_type_global, name="err_type")
    get_type_builder.ret(type_value)

    get_error_msg_ty = ir.FunctionType(char_ptr_type, [])
    magic_get_error_message = ir.Function(module, get_error_msg_ty, name="magic_get_error_message")
    get_msg_block = magic_get_error_message.append_basic_block("entry")
    get_msg_builder = ir.IRBuilder(get_msg_block)
    msg_value = get_msg_builder.load(error_msg_global, name="err_msg")
    get_msg_builder.ret(msg_value)

    return {
        "magic_raise": magic_raise,
        "magic_clear_error": magic_clear_error,
        "magic_get_error": magic_get_error,
        "magic_get_error_type": magic_get_error_type,
        "magic_get_error_message": magic_get_error_message,
    }


def _emit_raise_runtime_error(
    builder: ir.IRBuilder,
    magic_raise: ir.Function,
    int_type: ir.Type,
    char_ptr_type: ir.Type,
    type_id: int,
    code: int = 1,
) -> None:
    builder.call(
        magic_raise,
        [
            ir.Constant(int_type, code),
            ir.Constant(int_type, type_id),
            ir.Constant(char_ptr_type, None),
        ],
    )


def _checked_byte_count(
    builder: ir.IRBuilder,
    fn: ir.Function,
    element_count: ir.Value,
    element_size: int,
    *,
    int_type: ir.Type,
    i64_type: ir.Type,
    magic_raise: ir.Function,
    memory_error_type_id: int,
    char_ptr_type: ir.Type,
    ok_block: ir.Block,
    error_block: ir.Block,
) -> None:
    """Branch to ok_block when element_count * element_size is safe, else error_block."""
    zero_i32 = ir.Constant(int_type, 0)
    zero_i64 = ir.Constant(i64_type, 0)
    max_i64 = ir.Constant(i64_type, MAX_ALLOC_BYTES)
    count_i64 = builder.sext(element_count, i64_type, name="count_i64")
    negative = builder.icmp_signed("<", element_count, zero_i32, name="count_negative")
    bytes_i64 = builder.mul(count_i64, ir.Constant(i64_type, element_size), name="bytes_i64")
    overflow = builder.icmp_unsigned(">", bytes_i64, max_i64, name="bytes_overflow")
    bad = builder.or_(negative, overflow, name="bytes_bad")
    error_phi = builder.append_basic_block("checked.error")
    builder.cbranch(bad, error_phi, ok_block)
    builder.position_at_end(error_phi)
    _emit_raise_runtime_error(
        builder,
        magic_raise,
        int_type,
        char_ptr_type,
        memory_error_type_id,
    )
    builder.branch(error_block)


def _emit_index_bounds_check(
    builder: ir.IRBuilder,
    fn: ir.Function,
    list_arg: ir.Value,
    index: ir.Value,
    *,
    int_type: ir.Type,
    magic_raise: ir.Function,
    index_error_type_id: int,
    char_ptr_type: ir.Type,
    ok_block: ir.Block,
    error_block: ir.Block,
) -> None:
    len_ptr = builder.gep(list_arg, [ir.Constant(int_type, 0), ir.Constant(int_type, 0)])
    length = builder.load(len_ptr, name="list_length")
    index_ok_lower = builder.icmp_signed(">=", index, ir.Constant(int_type, 0), name="index_ge_zero")
    index_ok_upper = builder.icmp_signed("<", index, length, name="index_lt_len")
    in_bounds = builder.and_(index_ok_lower, index_ok_upper, name="index_in_bounds")
    oob_block = builder.append_basic_block("index.oob")
    builder.cbranch(in_bounds, ok_block, oob_block)
    builder.position_at_end(oob_block)
    _emit_raise_runtime_error(
        builder,
        magic_raise,
        int_type,
        char_ptr_type,
        index_error_type_id,
    )
    builder.branch(error_block)


_MATH_UNARY_INTRINSICS: dict[str, str] = {
    "__sin": "llvm.sin",
    "__cos": "llvm.cos",
    "__tan": "llvm.tan",
    "__log": "llvm.log",
    "__log10": "llvm.log10",
    "__exp": "llvm.exp",
    "__sqrt": "llvm.sqrt",
    "__floor": "llvm.floor",
    "__ceil": "llvm.ceil",
}


def _declare_math_intrinsic_wrappers(
    module: ir.Module,
    double_type: ir.DoubleType,
) -> dict[str, ir.Function]:
    """Declare thin __sin/__cos/... wrappers that call LLVM libm intrinsics."""
    wrappers: dict[str, ir.Function] = {}
    unary_ty = ir.FunctionType(double_type, [double_type])
    for name, intrinsic in _MATH_UNARY_INTRINSICS.items():
        wrapper = ir.Function(module, unary_ty, name=name)
        entry = wrapper.append_basic_block("entry")
        builder = ir.IRBuilder(entry)
        intrinsic_fn = module.declare_intrinsic(intrinsic, [double_type])
        result = builder.call(intrinsic_fn, [wrapper.args[0]], name=f"{name[2:]}_result")
        builder.ret(result)
        wrappers[name] = wrapper

    pow_ty = ir.FunctionType(double_type, [double_type, double_type])
    pow_wrapper = ir.Function(module, pow_ty, name="__pow")
    pow_entry = pow_wrapper.append_basic_block("entry")
    pow_builder = ir.IRBuilder(pow_entry)
    pow_intrinsic = module.declare_intrinsic("llvm.pow", [double_type])
    pow_result = pow_builder.call(
        pow_intrinsic,
        [pow_wrapper.args[0], pow_wrapper.args[1]],
        name="pow_result",
    )
    pow_builder.ret(pow_result)
    wrappers["__pow"] = pow_wrapper
    return wrappers


def declare_builtin_functions(
    module: ir.Module,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    list_helpers: dict[str, ir.Function | ir.LiteralStructType],
) -> dict[str, ir.Function]:
    """Declare builtin helper functions wired to C runtime symbols."""
    int_type = ir.IntType(32)
    i64_type = ir.IntType(64)
    void_type = ir.VoidType()
    char_type = ir.IntType(8)
    char_ptr_type = char_type.as_pointer()
    empty_str_global = runtime["empty_str"]
    malloc_fn = runtime["malloc"]

    strlen_fn = runtime["strlen"]
    strlen_ty = ir.FunctionType(int_type, [char_ptr_type])
    builtin_strlen = ir.Function(module, strlen_ty, name="__strlen")
    strlen_block = builtin_strlen.append_basic_block("entry")
    strlen_builder = ir.IRBuilder(strlen_block)
    arg = builtin_strlen.args[0]
    null_ptr = ir.Constant(char_ptr_type, None)
    is_null = strlen_builder.icmp_signed("==", arg, null_ptr, name="strlen_is_null")
    empty_ptr = strlen_builder.gep(
        empty_str_global,
        [ir.Constant(int_type, 0), ir.Constant(int_type, 0)],
        inbounds=True,
        name="strlen_empty_ptr",
    )
    safe_arg = strlen_builder.select(is_null, empty_ptr, arg, name="strlen_safe_arg")
    result = strlen_builder.call(strlen_fn, [safe_arg], name="len")
    strlen_builder.ret(result)

    exit_ty = ir.FunctionType(int_type, [int_type])
    builtin_exit = ir.Function(module, exit_ty, name="__exit")
    exit_block = builtin_exit.append_basic_block("entry")
    exit_builder = ir.IRBuilder(exit_block)
    exit_code = builtin_exit.args[0]
    exit_builder.call(runtime["exit"], [exit_code])
    exit_builder.unreachable()

    getenv_fn = runtime["getenv"]
    getenv_ty = ir.FunctionType(char_ptr_type, [char_ptr_type])
    builtin_getenv = ir.Function(module, getenv_ty, name="__getenv")
    getenv_block = builtin_getenv.append_basic_block("entry")
    getenv_builder = ir.IRBuilder(getenv_block)
    env_result = getenv_builder.call(getenv_fn, [builtin_getenv.args[0]], name="env")
    null_ptr = ir.Constant(char_ptr_type, None)
    has_value = getenv_builder.icmp_signed("!=", env_result, null_ptr, name="has_env")
    empty_ptr = getenv_builder.gep(
        empty_str_global,
        [ir.Constant(int_type, 0), ir.Constant(int_type, 0)],
        inbounds=True,
        name="empty_env_ptr",
    )
    result = getenv_builder.select(has_value, env_result, empty_ptr, name="env_result")
    getenv_builder.ret(result)

    mod_ty = ir.FunctionType(int_type, [int_type, int_type])
    builtin_mod = ir.Function(module, mod_ty, name="__mod")
    mod_block = builtin_mod.append_basic_block("entry")
    mod_builder = ir.IRBuilder(mod_block)
    mod_a = builtin_mod.args[0]
    mod_b = builtin_mod.args[1]
    mod_zero = ir.Constant(int_type, 0)
    mod_is_zero = mod_builder.icmp_signed("==", mod_b, mod_zero, name="mod_divzero")
    mod_ok = builtin_mod.append_basic_block("mod.ok")
    mod_zero_done = builtin_mod.append_basic_block("mod.zero")
    mod_builder.cbranch(mod_is_zero, mod_zero_done, mod_ok)
    mod_builder.position_at_end(mod_zero_done)
    mod_builder.ret(mod_zero)
    mod_builder.position_at_end(mod_ok)
    mod_result = mod_builder.srem(mod_a, mod_b, name="mod_result")
    mod_builder.ret(mod_result)

    strcmp_fn = runtime["strcmp"]
    strcmp_ty = ir.FunctionType(int_type, [char_ptr_type, char_ptr_type])
    builtin_strcmp = ir.Function(module, strcmp_ty, name="__strcmp")
    strcmp_block = builtin_strcmp.append_basic_block("entry")
    strcmp_builder = ir.IRBuilder(strcmp_block)
    strcmp_result = strcmp_builder.call(
        strcmp_fn,
        [builtin_strcmp.args[0], builtin_strcmp.args[1]],
        name="strcmp_result",
    )
    strcmp_builder.ret(strcmp_result)

    streq_ty = ir.FunctionType(int_type, [char_ptr_type, char_ptr_type])
    builtin_streq = ir.Function(module, streq_ty, name="__streq")
    streq_block = builtin_streq.append_basic_block("entry")
    streq_builder = ir.IRBuilder(streq_block)
    streq_cmp = streq_builder.call(
        strcmp_fn,
        [builtin_streq.args[0], builtin_streq.args[1]],
        name="streq_cmp",
    )
    streq_is_eq = streq_builder.icmp_signed("==", streq_cmp, mod_zero, name="streq_is_eq")
    streq_result = streq_builder.zext(streq_is_eq, int_type, name="streq_result")
    streq_builder.ret(streq_result)

    atoi_fn = runtime["atoi"]
    str_to_int_ty = ir.FunctionType(int_type, [char_ptr_type])
    builtin_str_to_int = ir.Function(module, str_to_int_ty, name="__str_to_int")
    str_to_int_block = builtin_str_to_int.append_basic_block("entry")
    str_to_int_builder = ir.IRBuilder(str_to_int_block)
    str_to_int_result = str_to_int_builder.call(atoi_fn, [builtin_str_to_int.args[0]], name="atoi_result")
    str_to_int_builder.ret(str_to_int_result)

    int_to_str_ty = ir.FunctionType(char_ptr_type, [int_type])
    builtin_int_to_str = ir.Function(module, int_to_str_ty, name="__int_to_str")
    int_to_str_entry = builtin_int_to_str.append_basic_block("entry")
    int_to_str_builder = ir.IRBuilder(int_to_str_entry)
    int_to_str_n = builtin_int_to_str.args[0]
    int_to_str_zero = ir.Constant(int_type, 0)
    int_to_str_one = ir.Constant(int_type, 1)
    int_to_str_ten = ir.Constant(int_type, 10)
    int_to_str_write_start = ir.Constant(int_type, 10)
    int_to_str_nul_index = ir.Constant(int_type, 11)
    int_to_str_raw = int_to_str_builder.call(malloc_fn, [ir.Constant(int_type, 12)], name="int_to_str_raw")
    int_to_str_ptr = int_to_str_builder.bitcast(int_to_str_raw, char_ptr_type, name="int_to_str_ptr")
    int_to_str_is_zero = int_to_str_builder.icmp_signed(
        "==", int_to_str_n, int_to_str_zero, name="int_to_str_is_zero"
    )
    int_to_str_zero_block = builtin_int_to_str.append_basic_block("zero")
    int_to_str_prepare = builtin_int_to_str.append_basic_block("prepare")
    int_to_str_builder.cbranch(int_to_str_is_zero, int_to_str_zero_block, int_to_str_prepare)
    int_to_str_builder.position_at_end(int_to_str_zero_block)
    int_to_str_builder.store(
        ir.Constant(char_type, ord("0")),
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_zero], inbounds=False),
    )
    int_to_str_builder.store(
        ir.Constant(char_type, 0),
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_one], inbounds=False),
    )
    int_to_str_builder.ret(int_to_str_ptr)
    int_to_str_builder.position_at_end(int_to_str_prepare)
    int_to_str_neg = int_to_str_builder.icmp_signed("<", int_to_str_n, int_to_str_zero, name="int_to_str_neg")
    int_to_str_abs = int_to_str_builder.select(
        int_to_str_neg,
        int_to_str_builder.sub(int_to_str_zero, int_to_str_n, name="int_to_str_abs"),
        int_to_str_n,
        name="int_to_str_work0",
    )
    int_to_str_loop = builtin_int_to_str.append_basic_block("loop")
    int_to_str_after = builtin_int_to_str.append_basic_block("after")
    int_to_str_builder.branch(int_to_str_loop)
    int_to_str_builder.position_at_end(int_to_str_loop)
    int_to_str_work_phi = int_to_str_builder.phi(int_type, name="int_to_str_work")
    int_to_str_pos_phi = int_to_str_builder.phi(int_type, name="int_to_str_pos")
    int_to_str_work_phi.add_incoming(int_to_str_abs, int_to_str_prepare)
    int_to_str_pos_phi.add_incoming(int_to_str_write_start, int_to_str_prepare)
    int_to_str_next = int_to_str_builder.udiv(int_to_str_work_phi, int_to_str_ten, name="int_to_str_next")
    int_to_str_digit_val = int_to_str_builder.urem(int_to_str_work_phi, int_to_str_ten, name="int_to_str_digit_val")
    int_to_str_digit = int_to_str_builder.trunc(
        int_to_str_builder.add(int_to_str_digit_val, ir.Constant(int_type, ord("0"))),
        char_type,
    )
    int_to_str_builder.store(
        int_to_str_digit,
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_pos_phi], inbounds=False),
    )
    int_to_str_pos_prev = int_to_str_builder.sub(int_to_str_pos_phi, int_to_str_one, name="int_to_str_pos_prev")
    int_to_str_done = int_to_str_builder.icmp_signed(
        "==", int_to_str_next, int_to_str_zero, name="int_to_str_done"
    )
    int_to_str_step = builtin_int_to_str.append_basic_block("step")
    int_to_str_builder.cbranch(int_to_str_done, int_to_str_after, int_to_str_step)
    int_to_str_builder.position_at_end(int_to_str_step)
    int_to_str_builder.branch(int_to_str_loop)
    int_to_str_work_phi.add_incoming(int_to_str_next, int_to_str_step)
    int_to_str_pos_phi.add_incoming(int_to_str_pos_prev, int_to_str_step)
    int_to_str_builder.position_at_end(int_to_str_after)
    int_to_str_sign_block = builtin_int_to_str.append_basic_block("sign")
    int_to_str_positive = builtin_int_to_str.append_basic_block("positive")
    int_to_str_finish = builtin_int_to_str.append_basic_block("finish")
    int_to_str_builder.cbranch(int_to_str_neg, int_to_str_sign_block, int_to_str_positive)
    int_to_str_builder.position_at_end(int_to_str_sign_block)
    int_to_str_builder.store(
        ir.Constant(char_type, ord("-")),
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_pos_prev], inbounds=False),
    )
    int_to_str_neg_start = int_to_str_pos_prev
    int_to_str_builder.branch(int_to_str_finish)
    int_to_str_builder.position_at_end(int_to_str_positive)
    int_to_str_pos_start = int_to_str_builder.add(int_to_str_pos_prev, int_to_str_one, name="int_to_str_pos_start")
    int_to_str_builder.branch(int_to_str_finish)
    int_to_str_builder.position_at_end(int_to_str_finish)
    int_to_str_start_phi = int_to_str_builder.phi(int_type, name="int_to_str_start")
    int_to_str_start_phi.add_incoming(int_to_str_neg_start, int_to_str_sign_block)
    int_to_str_start_phi.add_incoming(int_to_str_pos_start, int_to_str_positive)
    int_to_str_builder.store(
        ir.Constant(char_type, 0),
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_nul_index], inbounds=False),
    )
    int_to_str_len = int_to_str_builder.sub(int_to_str_nul_index, int_to_str_start_phi, name="int_to_str_len")
    int_to_str_move_len = int_to_str_builder.add(int_to_str_len, int_to_str_one, name="int_to_str_move_len")
    int_to_str_src = int_to_str_builder.gep(
        int_to_str_ptr,
        [int_to_str_start_phi],
        inbounds=False,
        name="int_to_str_src",
    )
    int_to_str_builder.call(
        runtime["memmove"],
        [int_to_str_ptr, int_to_str_src, int_to_str_move_len],
        name="int_to_str_move",
    )
    int_to_str_builder.store(
        ir.Constant(char_type, 0),
        int_to_str_builder.gep(int_to_str_ptr, [int_to_str_len], inbounds=False),
    )
    int_to_str_builder.ret(int_to_str_ptr)

    char_at_ty = ir.FunctionType(int_type, [char_ptr_type, int_type])
    builtin_char_at = ir.Function(module, char_at_ty, name="__char_at")
    char_at_block = builtin_char_at.append_basic_block("entry")
    char_at_builder = ir.IRBuilder(char_at_block)
    char_at_s = builtin_char_at.args[0]
    char_at_i = builtin_char_at.args[1]
    char_at_null = ir.Constant(char_ptr_type, None)
    char_at_is_null = char_at_builder.icmp_signed("==", char_at_s, char_at_null, name="char_at_is_null")
    char_at_empty_ptr = char_at_builder.gep(
        empty_str_global,
        [ir.Constant(int_type, 0), ir.Constant(int_type, 0)],
        inbounds=True,
        name="char_at_empty_ptr",
    )
    char_at_safe_s = char_at_builder.select(char_at_is_null, char_at_empty_ptr, char_at_s, name="char_at_safe_s")
    char_at_len = char_at_builder.call(strlen_fn, [char_at_safe_s], name="char_at_len")
    char_at_neg = char_at_builder.icmp_signed("<", char_at_i, mod_zero, name="char_at_neg")
    char_at_oob = char_at_builder.icmp_signed(">=", char_at_i, char_at_len, name="char_at_oob")
    char_at_bad = char_at_builder.or_(char_at_neg, char_at_oob, name="char_at_bad")
    char_at_ok = builtin_char_at.append_basic_block("char_at.ok")
    char_at_fail = builtin_char_at.append_basic_block("char_at.fail")
    char_at_builder.cbranch(char_at_bad, char_at_fail, char_at_ok)
    char_at_builder.position_at_end(char_at_fail)
    char_at_builder.ret(mod_zero)
    char_at_builder.position_at_end(char_at_ok)
    char_at_byte_ptr = char_at_builder.gep(char_at_safe_s, [char_at_i], inbounds=False, name="char_at_byte_ptr")
    char_at_byte = char_at_builder.load(char_at_byte_ptr, name="char_at_byte")
    char_at_result = char_at_builder.zext(char_at_byte, int_type, name="char_at_result")
    char_at_builder.ret(char_at_result)

    chr_ty = ir.FunctionType(char_ptr_type, [int_type])
    builtin_chr = ir.Function(module, chr_ty, name="__chr")
    chr_block = builtin_chr.append_basic_block("entry")
    chr_builder = ir.IRBuilder(chr_block)
    chr_buf_size = ir.Constant(int_type, 2)
    chr_raw = chr_builder.call(malloc_fn, [chr_buf_size], name="chr_raw")
    chr_ptr = chr_builder.bitcast(chr_raw, char_ptr_type, name="chr_ptr")
    chr_code = chr_builder.trunc(builtin_chr.args[0], char_type, name="chr_code")
    chr_builder.store(chr_code, chr_ptr)
    chr_nul_ptr = chr_builder.gep(chr_ptr, [ir.Constant(int_type, 1)], inbounds=False, name="chr_nul_ptr")
    chr_builder.store(ir.Constant(char_type, 0), chr_nul_ptr)
    chr_builder.ret(chr_ptr)

    rand_fn = runtime["rand"]
    builtin_rand = ir.Function(module, ir.FunctionType(int_type, []), name="__rand")
    rand_block = builtin_rand.append_basic_block("entry")
    rand_builder = ir.IRBuilder(rand_block)
    rand_result = rand_builder.call(rand_fn, [], name="rand_result")
    rand_builder.ret(rand_result)

    srand_fn = runtime["srand"]
    srand_ty = ir.FunctionType(int_type, [int_type])
    builtin_srand = ir.Function(module, srand_ty, name="__srand")
    srand_block = builtin_srand.append_basic_block("entry")
    srand_builder = ir.IRBuilder(srand_block)
    srand_seed = builtin_srand.args[0]
    srand_builder.call(srand_fn, [srand_seed], name="srand_call")
    srand_builder.ret(srand_seed)

    time_fn = runtime["time"]
    builtin_time = ir.Function(module, ir.FunctionType(int_type, []), name="__time")
    time_block = builtin_time.append_basic_block("entry")
    time_builder = ir.IRBuilder(time_block)
    time_raw = time_builder.call(time_fn, [ir.Constant(i64_type.as_pointer(), None)], name="time_raw")
    time_result = time_builder.trunc(time_raw, int_type, name="time_result")
    time_builder.ret(time_result)

    list_ptr_type = list_helpers["list_ptr_type"]  # type: ignore[assignment]
    argv_ty = ir.FunctionType(list_ptr_type, [])
    builtin_argv = ir.Function(module, argv_ty, name="__argv")
    argv_entry = builtin_argv.append_basic_block("entry")
    argv_builder = ir.IRBuilder(argv_entry)
    argv_list = argv_builder.call(
        runtime["magic_get_argv_list"],
        [],
        name="argv_list",
    )
    argv_builder.ret(argv_builder.bitcast(argv_list, list_ptr_type, name="argv_cast"))

    argc_ty = ir.FunctionType(int_type, [])
    builtin_argc = ir.Function(module, argc_ty, name="__argc")
    argc_block = builtin_argc.append_basic_block("entry")
    argc_builder = ir.IRBuilder(argc_block)
    argc_val = argc_builder.call(runtime["magic_argc"], [], name="argc_val")
    argc_builder.ret(argc_val)

    stdin_ty = ir.FunctionType(char_ptr_type, [])
    builtin_read_stdin = ir.Function(module, stdin_ty, name="__read_stdin_line")
    stdin_block = builtin_read_stdin.append_basic_block("entry")
    stdin_builder = ir.IRBuilder(stdin_block)
    stdin_line = stdin_builder.call(runtime["magic_read_stdin_line"], [], name="stdin_line")
    stdin_builder.ret(stdin_line)

    http_get_fn = runtime["__http_get"]
    double_type = ir.DoubleType()
    math_wrappers = _declare_math_intrinsic_wrappers(module, double_type)

    sync_bump_ty = ir.FunctionType(int_type, [i64_type, int_type, int_type])
    builtin_sync_bump = ir.Function(module, sync_bump_ty, name="__sync_bump_arc_i32")
    sync_bump_block = builtin_sync_bump.append_basic_block("entry")
    sync_bump_builder = ir.IRBuilder(sync_bump_block)
    sync_bump_result = sync_bump_builder.call(
        runtime["magic_sync_bump_arc_i32"],
        list(builtin_sync_bump.args),
        name="sync_bump",
    )
    sync_bump_builder.ret(sync_bump_result)

    arc_obj_ty = ir.FunctionType(i64_type, [char_ptr_type])
    builtin_arc_obj = ir.Function(module, arc_obj_ty, name="__arc_obj_ptr")
    arc_obj_block = builtin_arc_obj.append_basic_block("entry")
    arc_obj_builder = ir.IRBuilder(arc_obj_block)
    arc_obj_result = arc_obj_builder.call(
        runtime["magic_obj_ptr_i64"],
        [builtin_arc_obj.args[0]],
        name="arc_obj_i64",
    )
    arc_obj_builder.ret(arc_obj_result)

    external_names = [
        "__time64",
        "__now_ms",
        "__monotonic_ms",
        "__perf_counter",
        "__sleep_ms",
        "__getcwd",
        "__getpid",
        "__setenv",
        "__write_stderr",
        "__write_stdout",
        "__platform",
        "__fs_open",
        "__fs_read_all",
        "__fs_write",
        "__fs_close",
        "__fs_flush",
        "__fs_seek",
        "__fs_tell",
        "__fs_eof",
        "__fs_read_byte",
        "__fs_write_byte",
        "__fs_read_line",
        "__fs_line_byte",
        "__fs_exists",
        "__fs_remove",
        "__fs_rmdir",
        "__fs_mkdir",
        "__fs_list_dir",
        "__fs_stat_size",
        "__fs_is_dir",
        "__fs_mtime",
        "__fs_rename",
        "__arena_new",
        "__arena_free",
        "__arena_alloc_str",
        "__arena_alloc_list",
        "__arena_live",
        "__arena_str_copy",
        "__arena_list_get",
        "__int64_to_str",
        "__str_to_int64",
        "__float64_to_str",
        "__str_to_float64",
        "__apply_fn_i32_i32",
        "__thread_spawn",
        "__thread_join",
        "__mutex_new",
        "__mutex_lock",
        "__mutex_unlock",
        "__mutex_free",
        "__chan_new",
        "__chan_send",
        "__chan_recv",
        "__chan_close",
        "__par_for_sum_i32",
        "__executor_submit",
        "__executor_poll",
        "__executor_result",
        "__http_post",
        "__http_get_ex",
        "__http_last_error",
        "__http_last_status",
        "__https_available",
        "__hash_md5",
        "__hash_sha256",
        "__hash_ctx_new",
        "__hash_ctx_update",
        "__hash_ctx_final",
        "__hash_ctx_digest_len",
        "__hash_ctx_digest_byte",
        "__hash_ctx_free",
        "__sock_connect",
        "__sock_connect_begin",
        "__sock_connect_poll",
        "__sock_ready_read",
        "__sock_ready_write",
        "__sock_send",
        "__sock_recv",
        "__sock_close",
        "__sock_set_nonblocking",
        "__sock_raw_fd",
        "__sock_listen",
        "__sock_local_port",
        "__sock_accept",
        "__sock_accept_nb",
        "__sock_accept_timeout",
        "__sock_ready_accept",
        "__sock_udp_open",
        "__sock_udp_connect",
        "__sock_sendto",
        "__sock_peer_port",
        "__sock_peer_ip4",
        "__sock_set_timeout",
        "__poll_wait_ms",
        "__poll_register_sock",
        "__process_run",
        "__process_run_capture",
        "__process_run_timeout",
        "__log_set_level",
        "__log_get_level",
        "__log_set_sink",
        "__log_get_sink",
        "__wh_seed",
        "__wh_next",
        "__wh_float",
        "__tz_local_offset_minutes",
        "__hash_int",
        "__hash_str",
        "__map_new",
        "__map_free",
        "__map_len",
        "__map_has_str",
        "__map_get_str_int",
        "__map_get_str_str",
        "__map_set_str_int",
        "__map_set_str_str",
        "__map_remove_str",
        "__map_has_int",
        "__map_set_int_int",
        "__map_get_int_int",
        "__map_set_int_str",
        "__map_get_int_str",
        "__map_remove_int",
        "__set_new",
        "__set_free",
        "__set_len",
        "__set_contains_int",
        "__set_add_int",
        "__set_remove_int",
        "__set_contains_str",
        "__set_add_str",
        "__set_remove_str",
    ]

    return {
        "__strlen": builtin_strlen,
        "__exit": builtin_exit,
        "__getenv": builtin_getenv,
        "__mod": builtin_mod,
        "__strcmp": builtin_strcmp,
        "__streq": builtin_streq,
        "__str_to_int": builtin_str_to_int,
        "__int_to_str": builtin_int_to_str,
        "__char_at": builtin_char_at,
        "__grapheme_len": runtime["grapheme_len"],  # type: ignore[assignment]
        "__grapheme_at": runtime["grapheme_at"],  # type: ignore[assignment]
        "__chr": builtin_chr,
        "__rand": builtin_rand,
        "__srand": builtin_srand,
        "__time": builtin_time,
        "__argv": builtin_argv,
        "__argc": builtin_argc,
        "__read_stdin_line": builtin_read_stdin,
        "__http_get": http_get_fn,
        **math_wrappers,
        "__sync_bump_arc_i32": builtin_sync_bump,
        "__arc_obj_ptr": builtin_arc_obj,
        **{name: runtime[name] for name in external_names},
    }


def declare_list_helpers(
    module: ir.Module,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    exception_helpers: dict[str, ir.Function],
    *,
    index_error_type_id: int,
    memory_error_type_id: int,
) -> dict[str, ir.Function | ir.LiteralStructType]:
    """Declare list struct type and helper functions for int lists."""
    int_type = ir.IntType(32)
    i64_type = ir.IntType(64)
    void_type = ir.VoidType()
    void_ptr_type = ir.IntType(8).as_pointer()
    char_ptr_type = void_ptr_type
    malloc_fn = runtime["malloc"]
    magic_raise = exception_helpers["magic_raise"]
    list_data_ptr_type = i64_type.as_pointer()
    list_struct = ir.LiteralStructType(
        [int_type, int_type, list_data_ptr_type],
        packed=False,
    )
    list_struct.name = "MagicList"
    list_ptr_type = list_struct.as_pointer()
    struct_size = ir.Constant(int_type, struct_abi_size(list_struct))

    list_new_ty = ir.FunctionType(list_ptr_type, [int_type])
    list_new = ir.Function(module, list_new_ty, name="__list_new")
    entry = list_new.append_basic_block("entry")
    builder = ir.IRBuilder(entry)
    count = list_new.args[0]
    new_ok = list_new.append_basic_block("new.ok")
    new_fail = list_new.append_basic_block("new.fail")
    alloc_data = list_new.append_basic_block("new.alloc_data")
    empty_done = list_new.append_basic_block("new.empty_done")
    _checked_byte_count(
        builder,
        list_new,
        count,
        8,
        int_type=int_type,
        i64_type=i64_type,
        magic_raise=magic_raise,
        memory_error_type_id=memory_error_type_id,
        char_ptr_type=char_ptr_type,
        ok_block=new_ok,
        error_block=new_fail,
    )
    builder.position_at_end(new_ok)
    raw = builder.call(malloc_fn, [struct_size], name="list_struct_raw")
    list_ptr = builder.bitcast(raw, list_ptr_type, name="list_ptr")
    builder.store(count, builder.gep(list_ptr, [ir.Constant(int_type, 0), ir.Constant(int_type, 0)]))
    builder.store(count, builder.gep(list_ptr, [ir.Constant(int_type, 0), ir.Constant(int_type, 1)]))
    is_empty = builder.icmp_signed("==", count, ir.Constant(int_type, 0), name="is_empty_list")
    builder.cbranch(is_empty, empty_done, alloc_data)
    builder.position_at_end(empty_done)
    builder.store(
        ir.Constant(list_data_ptr_type, None),
        builder.gep(list_ptr, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]),
    )
    builder.ret(list_ptr)
    builder.position_at_end(alloc_data)
    count_i64 = builder.sext(count, i64_type, name="new_count_i64")
    data_bytes_i64 = builder.mul(count_i64, ir.Constant(i64_type, 8), name="data_bytes_i64")
    data_bytes = builder.trunc(data_bytes_i64, int_type, name="data_bytes")
    data_raw = builder.call(malloc_fn, [data_bytes], name="data_raw")
    data_ptr = builder.bitcast(data_raw, list_data_ptr_type, name="data_ptr")
    builder.store(data_ptr, builder.gep(list_ptr, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]))
    builder.ret(list_ptr)
    builder.position_at_end(new_fail)
    builder.ret(ir.Constant(list_ptr_type, None))

    list_get_ty = ir.FunctionType(i64_type, [list_ptr_type, int_type])
    list_get = ir.Function(module, list_get_ty, name="__list_get")
    get_entry = list_get.append_basic_block("entry")
    get_builder = ir.IRBuilder(get_entry)
    list_arg = list_get.args[0]
    index = list_get.args[1]
    get_ok = list_get.append_basic_block("get.ok")
    get_fail = list_get.append_basic_block("get.fail")
    _emit_index_bounds_check(
        get_builder,
        list_get,
        list_arg,
        index,
        int_type=int_type,
        magic_raise=magic_raise,
        index_error_type_id=index_error_type_id,
        char_ptr_type=char_ptr_type,
        ok_block=get_ok,
        error_block=get_fail,
    )
    get_builder.position_at_end(get_ok)
    data_ptr = get_builder.load(
        get_builder.gep(list_arg, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]),
        name="data",
    )
    elem_ptr = get_builder.gep(data_ptr, [index], inbounds=False, name="elem_ptr")
    get_builder.ret(get_builder.load(elem_ptr, name="elem"))
    get_builder.position_at_end(get_fail)
    get_builder.ret(ir.Constant(i64_type, 0))

    list_set_ty = ir.FunctionType(void_type, [list_ptr_type, int_type, i64_type])
    list_set = ir.Function(module, list_set_ty, name="__list_set")
    set_entry = list_set.append_basic_block("entry")
    set_builder = ir.IRBuilder(set_entry)
    set_list = list_set.args[0]
    set_index = list_set.args[1]
    set_value = list_set.args[2]
    set_ok = list_set.append_basic_block("set.ok")
    set_fail = list_set.append_basic_block("set.fail")
    _emit_index_bounds_check(
        set_builder,
        list_set,
        set_list,
        set_index,
        int_type=int_type,
        magic_raise=magic_raise,
        index_error_type_id=index_error_type_id,
        char_ptr_type=char_ptr_type,
        ok_block=set_ok,
        error_block=set_fail,
    )
    set_builder.position_at_end(set_ok)
    set_data = set_builder.load(
        set_builder.gep(set_list, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]),
        name="set_data",
    )
    set_elem_ptr = set_builder.gep(set_data, [set_index], inbounds=False, name="set_elem_ptr")
    set_builder.store(set_value, set_elem_ptr)
    set_builder.ret_void()
    set_builder.position_at_end(set_fail)
    set_builder.ret_void()

    list_len_ty = ir.FunctionType(int_type, [list_ptr_type])
    list_len = ir.Function(module, list_len_ty, name="__list_len_impl")
    len_entry = list_len.append_basic_block("entry")
    len_builder = ir.IRBuilder(len_entry)
    len_val = len_builder.load(
        len_builder.gep(list_len.args[0], [ir.Constant(int_type, 0), ir.Constant(int_type, 0)]),
        name="len_val",
    )
    len_builder.ret(len_val)

    realloc_ty = ir.FunctionType(void_ptr_type, [void_ptr_type, int_type])
    realloc_fn = ir.Function(module, realloc_ty, name="realloc")
    realloc_fn.linkage = "external"

    list_append_ty = ir.FunctionType(void_type, [list_ptr_type, i64_type])
    list_append = ir.Function(module, list_append_ty, name="__list_append_impl")
    append_entry = list_append.append_basic_block("entry")
    append_builder = ir.IRBuilder(append_entry)
    append_list = list_append.args[0]
    append_value = list_append.args[1]
    len_ptr = append_builder.gep(append_list, [ir.Constant(int_type, 0), ir.Constant(int_type, 0)])
    cap_ptr = append_builder.gep(append_list, [ir.Constant(int_type, 0), ir.Constant(int_type, 1)])
    data_field_ptr = append_builder.gep(
        append_list, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]
    )
    current_len = append_builder.load(len_ptr, name="current_len")
    current_cap = append_builder.load(cap_ptr, name="current_cap")
    needs_grow = append_builder.icmp_signed(
        ">=",
        current_len,
        current_cap,
        name="needs_grow",
    )
    grow_block = list_append.append_basic_block("grow")
    store_block = list_append.append_basic_block("store")
    grow_bytes_ok = list_append.append_basic_block("grow.bytes_ok")
    grow_fail = list_append.append_basic_block("grow.fail")
    append_builder.cbranch(needs_grow, grow_block, store_block)

    append_builder.position_at_end(grow_block)
    zero = ir.Constant(int_type, 0)
    new_cap = append_builder.select(
        append_builder.icmp_signed("==", current_cap, zero),
        ir.Constant(int_type, 4),
        append_builder.mul(current_cap, ir.Constant(int_type, 2), name="double_cap"),
        name="new_cap",
    )
    _checked_byte_count(
        append_builder,
        list_append,
        new_cap,
        8,
        int_type=int_type,
        i64_type=i64_type,
        magic_raise=magic_raise,
        memory_error_type_id=memory_error_type_id,
        char_ptr_type=char_ptr_type,
        ok_block=grow_bytes_ok,
        error_block=grow_fail,
    )
    append_builder.position_at_end(grow_bytes_ok)
    new_cap_i64 = append_builder.sext(new_cap, i64_type, name="grow_cap_i64")
    new_bytes_i64 = append_builder.mul(new_cap_i64, ir.Constant(i64_type, 8), name="new_bytes_i64")
    new_bytes = append_builder.trunc(new_bytes_i64, int_type, name="new_bytes")
    old_data = append_builder.load(data_field_ptr, name="old_data")
    old_raw = append_builder.bitcast(old_data, void_ptr_type, name="old_raw")
    new_raw = append_builder.call(realloc_fn, [old_raw, new_bytes], name="new_raw")
    new_data = append_builder.bitcast(new_raw, list_data_ptr_type, name="new_data")
    append_builder.store(new_data, data_field_ptr)
    append_builder.store(new_cap, cap_ptr)
    append_builder.branch(store_block)
    append_builder.position_at_end(grow_fail)
    append_builder.ret_void()

    append_builder.position_at_end(store_block)
    final_len = append_builder.load(len_ptr, name="final_len")
    final_data = append_builder.load(data_field_ptr, name="final_data")
    elem_ptr = append_builder.gep(final_data, [final_len], inbounds=False, name="append_elem_ptr")
    append_builder.store(append_value, elem_ptr)
    new_len = append_builder.add(final_len, ir.Constant(int_type, 1), name="new_len")
    append_builder.store(new_len, len_ptr)
    append_builder.ret_void()

    return {
        "list_struct": list_struct,
        "list_ptr_type": list_ptr_type,
        "__list_new": list_new,
        "__list_get": list_get,
        "__list_set": list_set,
        "__list_len_impl": list_len,
        "__list_append_impl": list_append,
    }


def _list_elem_kind(element: MagicType) -> int:
    if element == MagicType.STR:
        return 1
    if element == MagicType.LIST:
        return 2
    if element == MagicType.CLASS:
        return 3
    if element == MagicType.FN:
        return 4
    return 0


def _field_list_elem_kind(annotation: TypeAnnotation) -> int:
    if isinstance(annotation, ListType):
        return _list_elem_kind(list_element_type(annotation))
    if annotation == MagicType.LIST:
        return 0
    return 0


def _field_class_name(annotation: TypeAnnotation) -> str | None:
    if isinstance(annotation, TypeParam):
        return annotation.name
    if isinstance(annotation, ListType):
        inner = annotation.element
        if inner == MagicType.CLASS:
            return annotation.element_class
    return None


def _is_move_field(annotation: TypeAnnotation) -> bool:
    if isinstance(annotation, ListType):
        return True
    if isinstance(annotation, TypeParam):
        return True
    return annotation in {MagicType.STR, MagicType.LIST, MagicType.CLASS}


def _handle_int64_field_drop_fn(
    class_name: str,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    gmap_classes: set[str],
) -> ir.Function | None:
    """Pick the native release function for a class `handle: int64` field."""
    if class_name == "arena__Arena":
        return runtime["__arena_free"]  # type: ignore[return-value]
    if class_name in gmap_classes:
        return runtime["__gmap_free"]  # type: ignore[return-value]
    if "HashMap" in class_name:
        return runtime["__map_free"]  # type: ignore[return-value]
    if "HashSet" in class_name or "Set__" in class_name:
        return runtime["__set_free"]  # type: ignore[return-value]
    if class_name.endswith("__JoinHandle") or class_name == "JoinHandle":
        return None
    if class_name.endswith("__Mutex") or class_name == "Mutex":
        return None
    if class_name.endswith("__Channel") or class_name == "Channel":
        return None
    return runtime["magic_handle_close"]  # type: ignore[return-value]


def _emit_obj_field_drops(
    builder: ir.IRBuilder,
    *,
    struct_ptr: ir.Value,
    class_name: str,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]],
    class_field_borrows: dict[str, dict[str, str | None]],
    class_type_ids: dict[str, int],
    gmap_classes: set[str],
    drop_str: ir.Function,
    drop_list: ir.Function,
    drop_obj: ir.Function,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    int_type: ir.Type,
    i64_type: ir.Type,
    void_ptr_type: ir.Type,
) -> None:
    """Emit recursive field drops for a class instance payload (no free)."""
    field_borrows = class_field_borrows.get(class_name, {})
    for field_index, (field_name, field_ann) in enumerate(
        class_field_annotations.get(class_name, [])
    ):
        if field_borrows.get(field_name) in {"ref", "mut"}:
            continue
        struct_field_index = field_index + 1 + OBJ_TYPE_ID_FIELD
        field_ptr = builder.gep(
            struct_ptr,
            [ir.Constant(int_type, 0), ir.Constant(int_type, struct_field_index)],
            name=f"{field_name}_drop_ptr",
        )
        field_val = builder.load(field_ptr, name=f"{field_name}_drop_val")
        if isinstance(field_ann, FnType) or field_ann == MagicType.FN:
            builder.call(builder.function.module.get_global("magic_callable_release"), [field_val])
            continue
        if field_name == "handle" and field_ann == MagicType.INT64:
            zero_handle = ir.Constant(i64_type, 0)
            has_handle = builder.icmp_signed("!=", field_val, zero_handle, name="has_handle")
            close_block = builder.append_basic_block(f"{field_name}_close")
            after_close = builder.append_basic_block(f"{field_name}_after_close")
            builder.cbranch(has_handle, close_block, after_close)
            builder.position_at_end(close_block)
            handle_drop_fn = _handle_int64_field_drop_fn(class_name, runtime, gmap_classes)
            if handle_drop_fn is not None:
                builder.call(handle_drop_fn, [field_val])
            builder.branch(after_close)
            builder.position_at_end(after_close)
            continue
        if not _is_move_field(field_ann):
            continue
        if field_ann == MagicType.STR:
            builder.call(drop_str, [field_val])
        elif isinstance(field_ann, ListType) or field_ann == MagicType.LIST:
            if isinstance(field_ann, ListType):
                elem_kind, nested_type_id, nested_elem_kind = list_drop_metadata(
                    field_ann, class_type_ids
                )
            else:
                elem_kind, nested_type_id, nested_elem_kind = 0, 0, 0
            builder.call(
                drop_list,
                [
                    field_val,
                    ir.Constant(int_type, elem_kind),
                    ir.Constant(int_type, nested_type_id),
                    ir.Constant(int_type, nested_elem_kind),
                ],
            )
        elif isinstance(field_ann, TypeParam):
            nested_name = field_ann.name
            nested_id = class_type_ids.get(nested_name, 0)
            nested_raw = builder.bitcast(field_val, void_ptr_type, name=f"{field_name}_obj_raw")
            builder.call(drop_obj, [nested_raw, ir.Constant(int_type, nested_id)])
        elif field_ann == MagicType.CLASS:
            zero_ptr = ir.Constant(field_val.type, None)
            is_non_null = builder.icmp_unsigned(
                "!=",
                field_val,
                zero_ptr,
                name=f"{field_name}_nonnull",
            )
            drop_block = builder.append_basic_block(f"{field_name}_drop")
            after_drop = builder.append_basic_block(f"{field_name}_after_drop")
            builder.cbranch(is_non_null, drop_block, after_drop)
            builder.position_at_end(drop_block)
            nested_name = _field_class_name(field_ann)
            nested_id = class_type_ids.get(nested_name, 0) if nested_name else 0
            nested_raw = builder.bitcast(field_val, void_ptr_type, name=f"{field_name}_obj_raw")
            builder.call(drop_obj, [nested_raw, ir.Constant(int_type, nested_id)])
            builder.branch(after_drop)
            builder.position_at_end(after_drop)


def _emit_obj_type_dispatch(
    module: ir.Module,
    *,
    fn: ir.Function,
    entry_builder: ir.IRBuilder,
    raw_arg: ir.Value,
    type_id_arg: ir.Value,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]],
    class_field_borrows: dict[str, dict[str, str | None]],
    class_structs: dict[str, ir.LiteralStructType],
    class_type_ids: dict[str, int],
    user_drops: dict[str, tuple[ir.Function, ...]],
    exception_helpers: dict[str, ir.Function],
    gmap_classes: set[str],
    drop_str: ir.Function,
    drop_list: ir.Function,
    drop_obj: ir.Function,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    int_type: ir.Type,
    i64_type: ir.Type,
    void_ptr_type: ir.Type,
    free_after: bool,
    free_fn: ir.Function | None,
) -> None:
    """Run the user hooks before dropping the fields and optionally freeing the payload."""
    obj_done = fn.append_basic_block("done")
    raw_null = entry_builder.icmp_signed(
        "==", raw_arg, ir.Constant(void_ptr_type, None), name="obj_null"
    )
    dispatch_block = fn.append_basic_block("dispatch")
    entry_builder.cbranch(raw_null, obj_done, dispatch_block)

    if user_drops:
        # A base-typed binding or list may hold a derived instance. Drop the
        # concrete payload, including any more-derived hook and owned fields.
        entry_builder.position_at_end(dispatch_block)
        header = entry_builder.bitcast(raw_arg, int_type.as_pointer())
        actual_id = entry_builder.load(header, name="payload_type_id")
        known = entry_builder.icmp_unsigned("!=", actual_id, ir.Constant(int_type, 0))
        type_id_arg = entry_builder.select(known, actual_id, type_id_arg)

    chain_block = dispatch_block
    sorted_classes = sorted(class_type_ids.items(), key=lambda item: item[1])
    for index, (class_name, type_id) in enumerate(sorted_classes):
        body_block = fn.append_basic_block(f"drop_{class_name}")
        next_block = (
            fn.append_basic_block("drop_fallback")
            if index + 1 == len(sorted_classes)
            else fn.append_basic_block(f"drop_chain_{type_id}")
        )
        entry_builder.position_at_end(chain_block)
        is_match = entry_builder.icmp_signed(
            "==",
            type_id_arg,
            ir.Constant(int_type, type_id),
            name=f"is_{class_name}",
        )
        entry_builder.cbranch(is_match, body_block, next_block)
        entry_builder.position_at_end(body_block)
        struct_type = class_structs[class_name]
        struct_ptr = entry_builder.bitcast(
            raw_arg, struct_type.as_pointer(), name=f"{class_name}_ptr"
        )
        for hook in user_drops.get(class_name, ()):
            # Drop can run while unwinding. The hook sees a clear error state
            # and cannot replace the original exception or interrupt cleanup.
            saved_error = [
                entry_builder.call(exception_helpers[name], [])
                for name in ("magic_get_error", "magic_get_error_type", "magic_get_error_message")
            ]
            entry_builder.call(exception_helpers["magic_clear_error"], [])
            entry_builder.call(hook, [entry_builder.bitcast(raw_arg, hook.args[0].type)])
            entry_builder.call(exception_helpers["magic_raise"], saved_error)
        _emit_obj_field_drops(
            entry_builder,
            struct_ptr=struct_ptr,
            class_name=class_name,
            class_field_annotations=class_field_annotations,
            class_field_borrows=class_field_borrows,
            class_type_ids=class_type_ids,
            gmap_classes=gmap_classes,
            drop_str=drop_str,
            drop_list=drop_list,
            drop_obj=drop_obj,
            runtime=runtime,
            int_type=int_type,
            i64_type=i64_type,
            void_ptr_type=void_ptr_type,
        )
        if free_after and free_fn is not None:
            entry_builder.call(free_fn, [raw_arg])
        entry_builder.branch(obj_done)
        chain_block = next_block

    entry_builder.position_at_end(chain_block)
    if free_after and free_fn is not None:
        entry_builder.call(free_fn, [raw_arg])
    entry_builder.branch(obj_done)
    entry_builder.position_at_end(obj_done)
    entry_builder.ret_void()


def declare_drop_helpers(
    module: ir.Module,
    runtime: dict[str, ir.Function | ir.GlobalVariable],
    list_helpers: dict[str, ir.Function | ir.LiteralStructType],
    *,
    class_field_annotations: dict[str, list[tuple[str, TypeAnnotation]]],
    class_field_borrows: dict[str, dict[str, str | None]],
    class_structs: dict[str, ir.LiteralStructType],
    class_type_ids: dict[str, int],
    gmap_classes: set[str],
    user_drops: dict[str, tuple[ir.Function, ...]],
    exception_helpers: dict[str, ir.Function],
) -> dict[str, ir.Function]:
    """Declare heap reclamation helpers used by generated Magic code."""
    int_type = ir.IntType(32)
    i64_type = ir.IntType(64)
    void_type = ir.VoidType()
    char_type = ir.IntType(8)
    char_ptr_type = char_type.as_pointer()
    void_ptr_type = char_ptr_type
    list_ptr_type = list_helpers["list_ptr_type"]  # type: ignore[assignment]
    empty_str_global = runtime["empty_str"]

    free_ty = ir.FunctionType(void_type, [void_ptr_type])
    free_fn = ir.Function(module, free_ty, name="free")
    free_fn.linkage = "external"
    callable_helpers = declare_callable_refcounts(module, free_fn)

    drop_str_ty = ir.FunctionType(void_type, [char_ptr_type])
    drop_str = ir.Function(module, drop_str_ty, name="magic_drop_str")
    entry = drop_str.append_basic_block("entry")
    builder = ir.IRBuilder(entry)
    arg = drop_str.args[0]
    null_ptr = ir.Constant(char_ptr_type, None)
    is_null = builder.icmp_signed("==", arg, null_ptr, name="str_null")
    empty_ptr = builder.gep(
        empty_str_global,
        [ir.Constant(int_type, 0), ir.Constant(int_type, 0)],
        inbounds=True,
        name="empty_str_ptr",
    )
    is_empty = builder.icmp_signed("==", arg, empty_ptr, name="str_empty")
    skip = builder.or_(is_null, is_empty, name="str_skip")
    do_free = drop_str.append_basic_block("do_free")
    done = drop_str.append_basic_block("done")
    builder.cbranch(skip, done, do_free)
    builder.position_at_end(do_free)
    builder.call(free_fn, [builder.bitcast(arg, void_ptr_type, name="str_raw")])
    builder.branch(done)
    builder.position_at_end(done)
    builder.ret_void()

    drop_obj_ty = ir.FunctionType(void_type, [void_ptr_type, int_type])
    drop_obj = ir.Function(module, drop_obj_ty, name="magic_drop_obj")
    drop_obj_payload = ir.Function(module, drop_obj_ty, name="magic_drop_obj_payload")

    drop_list_ty = ir.FunctionType(void_type, [list_ptr_type, int_type, int_type, int_type])
    drop_list = ir.Function(module, drop_list_ty, name="magic_drop_list")
    list_entry = drop_list.append_basic_block("entry")
    list_builder = ir.IRBuilder(list_entry)
    list_arg = drop_list.args[0]
    elem_kind_arg = drop_list.args[1]
    elem_type_id_arg = drop_list.args[2]
    nested_elem_kind_arg = drop_list.args[3]
    list_null = list_builder.icmp_signed(
        "==", list_arg, ir.Constant(list_ptr_type, None), name="list_null"
    )
    list_done = drop_list.append_basic_block("done")
    list_body = drop_list.append_basic_block("body")
    list_builder.cbranch(list_null, list_done, list_body)
    list_builder.position_at_end(list_body)
    len_ptr = list_builder.gep(list_arg, [ir.Constant(int_type, 0), ir.Constant(int_type, 0)])
    data_field_ptr = list_builder.gep(
        list_arg, [ir.Constant(int_type, 0), ir.Constant(int_type, 2)]
    )
    list_len = list_builder.load(len_ptr, name="drop_list_len")
    data_ptr = list_builder.load(data_field_ptr, name="list_data")
    data_null = list_builder.icmp_signed(
        "==", data_ptr, ir.Constant(data_ptr.type, None), name="data_null"
    )
    skip_elems = drop_list.append_basic_block("skip_elems")
    elem_loop = drop_list.append_basic_block("elem_loop")
    list_empty = list_builder.icmp_signed("==", list_len, ir.Constant(int_type, 0))
    list_builder.cbranch(list_builder.or_(data_null, list_empty), skip_elems, elem_loop)
    list_builder.position_at_end(elem_loop)
    elem_index_phi = list_builder.phi(i64_type, name="elem_idx")
    elem_index_i32 = list_builder.trunc(elem_index_phi, int_type, name="elem_idx_i32")
    elem_ptr = list_builder.gep(data_ptr, [elem_index_i32], inbounds=False, name="elem_slot_ptr")
    elem_raw = list_builder.load(elem_ptr, name="elem_raw")
    is_int = list_builder.icmp_signed("==", elem_kind_arg, ir.Constant(int_type, 0), name="kind_int")
    is_str = list_builder.icmp_signed("==", elem_kind_arg, ir.Constant(int_type, 1), name="kind_str")
    is_list = list_builder.icmp_signed("==", elem_kind_arg, ir.Constant(int_type, 2), name="kind_list")
    is_obj = list_builder.icmp_signed("==", elem_kind_arg, ir.Constant(int_type, 3), name="kind_obj")
    kind_check_list = drop_list.append_basic_block("kind_check_list")
    kind_check_obj = drop_list.append_basic_block("kind_check_obj")
    drop_elem_str = drop_list.append_basic_block("drop_elem_str")
    drop_elem_list = drop_list.append_basic_block("drop_elem_list")
    drop_elem_obj_do = drop_list.append_basic_block("drop_elem_obj_do")
    drop_elem_obj_body = drop_list.append_basic_block("drop_elem_obj_body")
    elem_step = drop_list.append_basic_block("elem_step")
    list_builder.cbranch(is_int, elem_step, kind_check_list)
    list_builder.position_at_end(kind_check_list)
    list_builder.cbranch(is_str, drop_elem_str, kind_check_obj)
    list_builder.position_at_end(kind_check_obj)
    list_builder.cbranch(is_list, drop_elem_list, drop_elem_obj_do)
    list_builder.position_at_end(drop_elem_str)
    str_ptr = list_builder.inttoptr(elem_raw, char_ptr_type, name="elem_str")
    list_builder.call(drop_str, [str_ptr])
    list_builder.branch(elem_step)
    list_builder.position_at_end(drop_elem_list)
    nested_list_ptr = list_builder.inttoptr(elem_raw, list_ptr_type, name="elem_list")
    list_builder.call(
        drop_list,
        [nested_list_ptr, nested_elem_kind_arg, elem_type_id_arg, ir.Constant(int_type, 0)],
    )
    list_builder.branch(elem_step)
    list_builder.position_at_end(drop_elem_obj_do)
    check_fn = drop_list.append_basic_block("check_fn")
    list_builder.cbranch(is_obj, drop_elem_obj_body, check_fn)
    list_builder.position_at_end(check_fn)
    is_fn = list_builder.icmp_signed("==", elem_kind_arg, ir.Constant(int_type, 4))
    with list_builder.if_then(is_fn):
        elem_fn = list_builder.inttoptr(elem_raw, void_ptr_type)
        list_builder.call(callable_helpers["magic_callable_release"], [elem_fn])
    list_builder.branch(elem_step)
    list_builder.position_at_end(drop_elem_obj_body)
    obj_raw = list_builder.inttoptr(elem_raw, void_ptr_type, name="elem_obj_raw")
    list_builder.call(drop_obj, [obj_raw, elem_type_id_arg])
    list_builder.branch(elem_step)
    list_builder.position_at_end(elem_step)
    elem_index_next = list_builder.add(elem_index_phi, ir.Constant(i64_type, 1), name="elem_idx_next")
    elem_done = list_builder.icmp_signed(
        ">=",
        elem_index_next,
        list_builder.sext(list_len, i64_type, name="drop_list_len_i64"),
        name="elem_done",
    )
    elem_continue = drop_list.append_basic_block("elem_continue")
    list_builder.cbranch(elem_done, skip_elems, elem_continue)
    list_builder.position_at_end(elem_continue)
    elem_index_phi.add_incoming(ir.Constant(i64_type, 0), list_body)
    elem_index_phi.add_incoming(elem_index_next, elem_continue)
    list_builder.branch(elem_loop)
    list_builder.position_at_end(skip_elems)
    list_free_data = drop_list.append_basic_block("free_data")
    list_free_struct = drop_list.append_basic_block("free_struct")
    list_builder.cbranch(data_null, list_free_struct, list_free_data)
    list_builder.position_at_end(list_free_data)
    list_builder.call(
        free_fn, [list_builder.bitcast(data_ptr, void_ptr_type, name="data_raw")]
    )
    list_builder.branch(list_free_struct)
    list_builder.position_at_end(list_free_struct)
    list_builder.call(
        free_fn, [list_builder.bitcast(list_arg, void_ptr_type, name="list_raw")]
    )
    list_builder.branch(list_done)
    list_builder.position_at_end(list_done)
    list_builder.ret_void()

    obj_entry = drop_obj.append_basic_block("entry")
    obj_builder = ir.IRBuilder(obj_entry)
    _emit_obj_type_dispatch(
        module,
        fn=drop_obj,
        entry_builder=obj_builder,
        raw_arg=drop_obj.args[0],
        type_id_arg=drop_obj.args[1],
        class_field_annotations=class_field_annotations,
        class_field_borrows=class_field_borrows,
        class_structs=class_structs,
        class_type_ids=class_type_ids,
        user_drops=user_drops,
        exception_helpers=exception_helpers,
        gmap_classes=gmap_classes,
        drop_str=drop_str,
        drop_list=drop_list,
        drop_obj=drop_obj,
        runtime=runtime,
        int_type=int_type,
        i64_type=i64_type,
        void_ptr_type=void_ptr_type,
        free_after=True,
        free_fn=free_fn,
    )

    payload_entry = drop_obj_payload.append_basic_block("entry")
    payload_builder = ir.IRBuilder(payload_entry)
    _emit_obj_type_dispatch(
        module,
        fn=drop_obj_payload,
        entry_builder=payload_builder,
        raw_arg=drop_obj_payload.args[0],
        type_id_arg=drop_obj_payload.args[1],
        class_field_annotations=class_field_annotations,
        class_field_borrows=class_field_borrows,
        class_structs=class_structs,
        class_type_ids=class_type_ids,
        user_drops=user_drops,
        exception_helpers=exception_helpers,
        gmap_classes=gmap_classes,
        drop_str=drop_str,
        drop_list=drop_list,
        drop_obj=drop_obj,
        runtime=runtime,
        int_type=int_type,
        i64_type=i64_type,
        void_ptr_type=void_ptr_type,
        free_after=False,
        free_fn=None,
    )

    rc_helpers = declare_rc_helpers(
        module,
        free_fn=free_fn,
        drop_obj_payload=drop_obj_payload,
        int_type=int_type,
        void_ptr_type=void_ptr_type,
        char_ptr_type=char_ptr_type,
    )
    arc_helpers = declare_arc_helpers(
        module,
        free_fn=free_fn,
        drop_obj_payload=drop_obj_payload,
        int_type=int_type,
        void_ptr_type=void_ptr_type,
        char_ptr_type=char_ptr_type,
    )

    return {
        "free": free_fn,
        "magic_drop_str": drop_str,
        "magic_drop_list": drop_list,
        "magic_drop_obj": drop_obj,
        "magic_drop_obj_payload": drop_obj_payload,
        **callable_helpers,
        **rc_helpers,
        **arc_helpers,
    }


def declare_rc_helpers(
    module: ir.Module,
    *,
    free_fn: ir.Function,
    drop_obj_payload: ir.Function,
    int_type: ir.Type,
    void_ptr_type: ir.Type,
    char_ptr_type: ir.Type,
) -> dict[str, ir.Function]:
    """Declare reference-count helpers for Rc[T] and weak[T]."""
    void_type = ir.VoidType()
    header_size = ir.Constant(int_type, RC_HEADER_SIZE)
    zero = ir.Constant(int_type, 0)
    one = ir.Constant(int_type, 1)
    null_ptr = ir.Constant(void_ptr_type, None)
    null_payload = ir.Constant(char_ptr_type, None)

    def payload_header_ptr(builder: ir.IRBuilder, payload: ir.Value) -> ir.Value:
        raw = builder.bitcast(payload, void_ptr_type, name="rc_payload_raw")
        header = builder.gep(
            raw,
            [ir.Constant(int_type, -RC_HEADER_SIZE)],
            inbounds=True,
            name="rc_header_ptr",
        )
        return header

    def header_field_ptr(builder: ir.IRBuilder, header: ir.Value, index: int) -> ir.Value:
        header_i32 = builder.bitcast(header, int_type.as_pointer(), name="rc_header_i32")
        return builder.gep(
            header_i32,
            [ir.Constant(int_type, index)],
            inbounds=True,
            name=f"rc_hdr_{index}",
        )

    retain_ty = ir.FunctionType(char_ptr_type, [char_ptr_type, int_type])
    retain = ir.Function(module, retain_ty, name="magic_rc_retain")
    retain_entry = retain.append_basic_block("entry")
    rb = ir.IRBuilder(retain_entry)
    payload_arg = retain.args[0]
    is_null = rb.icmp_signed("==", payload_arg, null_payload, name="retain_null")
    null_done = retain.append_basic_block("null_done")
    do_retain = retain.append_basic_block("do_retain")
    retain_done = retain.append_basic_block("done")
    rb.cbranch(is_null, null_done, do_retain)
    rb.position_at_end(null_done)
    rb.ret(null_payload)
    rb.position_at_end(do_retain)
    header = payload_header_ptr(rb, payload_arg)
    strong_ptr = header_field_ptr(rb, header, 0)
    strong_val = rb.load(strong_ptr, name="strong_before")
    rb.store(rb.add(strong_val, one, name="strong_after"), strong_ptr)
    rb.branch(retain_done)
    rb.position_at_end(retain_done)
    rb.ret(payload_arg)

    release_ty = ir.FunctionType(void_type, [char_ptr_type, int_type])
    release = ir.Function(module, release_ty, name="magic_rc_release")
    release_entry = release.append_basic_block("entry")
    rel_b = ir.IRBuilder(release_entry)
    rel_payload = release.args[0]
    rel_type_id = release.args[1]
    rel_null = rel_b.icmp_signed("==", rel_payload, null_payload, name="release_null")
    rel_done = release.append_basic_block("done")
    rel_body = release.append_basic_block("body")
    rel_b.cbranch(rel_null, rel_done, rel_body)
    rel_b.position_at_end(rel_body)
    rel_header = payload_header_ptr(rel_b, rel_payload)
    rel_strong_ptr = header_field_ptr(rel_b, rel_header, 0)
    rel_weak_ptr = header_field_ptr(rel_b, rel_header, 1)
    rel_strong = rel_b.load(rel_strong_ptr, name="rel_strong")
    rel_strong_new = rel_b.sub(rel_strong, one, name="rel_strong_new")
    rel_b.store(rel_strong_new, rel_strong_ptr)
    still_alive = rel_b.icmp_signed(">", rel_strong_new, zero, name="rel_still_alive")
    drop_block = release.append_basic_block("drop_payload")
    rel_b.cbranch(still_alive, rel_done, drop_block)
    rel_b.position_at_end(drop_block)
    rel_b.call(drop_obj_payload, [rel_b.bitcast(rel_payload, void_ptr_type), rel_type_id])
    rel_weak = rel_b.load(rel_weak_ptr, name="rel_weak")
    free_block = release.append_basic_block("free_block")
    rel_b.cbranch(rel_b.icmp_signed("==", rel_weak, zero, name="rel_weak_zero"), free_block, rel_done)
    rel_b.position_at_end(free_block)
    rel_b.call(free_fn, [rel_header])
    rel_b.branch(rel_done)
    rel_b.position_at_end(rel_done)
    rel_b.ret_void()

    upgrade_ty = ir.FunctionType(char_ptr_type, [char_ptr_type, int_type])
    upgrade = ir.Function(module, upgrade_ty, name="magic_weak_upgrade")
    up_entry = upgrade.append_basic_block("entry")
    up_b = ir.IRBuilder(up_entry)
    up_payload = upgrade.args[0]
    up_null = up_b.icmp_signed("==", up_payload, null_payload, name="upgrade_null")
    up_null_done = upgrade.append_basic_block("null_done")
    up_body = upgrade.append_basic_block("body")
    up_done = upgrade.append_basic_block("done")
    up_b.cbranch(up_null, up_null_done, up_body)
    up_b.position_at_end(up_null_done)
    up_b.ret(null_payload)
    up_b.position_at_end(up_body)
    up_header = payload_header_ptr(up_b, up_payload)
    up_strong_ptr = header_field_ptr(up_b, up_header, 0)
    up_strong = up_b.load(up_strong_ptr, name="up_strong")
    up_alive = up_b.icmp_signed(">", up_strong, zero, name="up_alive")
    up_ok = upgrade.append_basic_block("upgrade_ok")
    up_dead = upgrade.append_basic_block("dead")
    up_b.cbranch(up_alive, up_ok, up_dead)
    up_b.position_at_end(up_ok)
    up_b.store(up_b.add(up_strong, one, name="up_strong_new"), up_strong_ptr)
    up_b.branch(up_done)
    up_b.position_at_end(up_dead)
    up_b.ret(null_payload)
    up_b.position_at_end(up_done)
    up_b.ret(up_payload)

    weak_drop_ty = ir.FunctionType(void_type, [char_ptr_type])
    weak_drop = ir.Function(module, weak_drop_ty, name="magic_weak_drop")
    wd_entry = weak_drop.append_basic_block("entry")
    wd_b = ir.IRBuilder(wd_entry)
    wd_payload = weak_drop.args[0]
    wd_null = wd_b.icmp_signed("==", wd_payload, null_payload, name="weak_drop_null")
    wd_done = weak_drop.append_basic_block("done")
    wd_body = weak_drop.append_basic_block("body")
    wd_b.cbranch(wd_null, wd_done, wd_body)
    wd_b.position_at_end(wd_body)
    wd_header = payload_header_ptr(wd_b, wd_payload)
    wd_weak_ptr = header_field_ptr(wd_b, wd_header, 1)
    wd_strong_ptr = header_field_ptr(wd_b, wd_header, 0)
    wd_weak = wd_b.load(wd_weak_ptr, name="wd_weak")
    wd_b.store(wd_b.sub(wd_weak, one, name="wd_weak_new"), wd_weak_ptr)
    wd_weak_new = wd_b.sub(wd_weak, one, name="wd_weak_new_val")
    wd_strong = wd_b.load(wd_strong_ptr, name="wd_strong")
    wd_free = wd_b.and_(
        wd_b.icmp_signed("==", wd_weak_new, zero, name="wd_weak_zero"),
        wd_b.icmp_signed("==", wd_strong, zero, name="wd_strong_zero"),
        name="wd_should_free",
    )
    wd_free_block = weak_drop.append_basic_block("free")
    wd_b.cbranch(wd_free, wd_free_block, wd_done)
    wd_b.position_at_end(wd_free_block)
    wd_b.call(free_fn, [wd_header])
    wd_b.branch(wd_done)
    wd_b.position_at_end(wd_done)
    wd_b.ret_void()

    weak_inc_ty = ir.FunctionType(void_type, [char_ptr_type])
    weak_inc = ir.Function(module, weak_inc_ty, name="magic_weak_increment")
    wi_entry = weak_inc.append_basic_block("entry")
    wi_b = ir.IRBuilder(wi_entry)
    wi_payload = weak_inc.args[0]
    wi_null = wi_b.icmp_signed("==", wi_payload, null_payload, name="weak_inc_null")
    wi_done = weak_inc.append_basic_block("wi_done")
    wi_body = weak_inc.append_basic_block("body")
    wi_b.cbranch(wi_null, wi_done, wi_body)
    wi_b.position_at_end(wi_body)
    wi_header = payload_header_ptr(wi_b, wi_payload)
    wi_weak_ptr = header_field_ptr(wi_b, wi_header, 1)
    wi_weak = wi_b.load(wi_weak_ptr, name="wi_weak")
    wi_b.store(wi_b.add(wi_weak, one, name="wi_weak_new"), wi_weak_ptr)
    wi_b.branch(wi_done)
    wi_b.position_at_end(wi_done)
    wi_b.ret_void()

    return {
        "magic_rc_retain": retain,
        "magic_rc_release": release,
        "magic_weak_upgrade": upgrade,
        "magic_weak_drop": weak_drop,
        "magic_weak_increment": weak_inc,
    }


def declare_arc_helpers(
    module: ir.Module,
    *,
    free_fn: ir.Function,
    drop_obj_payload: ir.Function,
    int_type: ir.Type,
    void_ptr_type: ir.Type,
    char_ptr_type: ir.Type,
) -> dict[str, ir.Function]:
    """Declare atomic reference-count helpers for Arc[T] (same header layout as Rc)."""
    void_type = ir.VoidType()
    zero = ir.Constant(int_type, 0)
    one = ir.Constant(int_type, 1)
    null_payload = ir.Constant(char_ptr_type, None)

    def payload_header_ptr(builder: ir.IRBuilder, payload: ir.Value) -> ir.Value:
        raw = builder.bitcast(payload, void_ptr_type, name="arc_payload_raw")
        header = builder.gep(
            raw,
            [ir.Constant(int_type, -RC_HEADER_SIZE)],
            inbounds=True,
            name="arc_header_ptr",
        )
        return header

    def header_field_ptr(builder: ir.IRBuilder, header: ir.Value, index: int) -> ir.Value:
        header_i32 = builder.bitcast(header, int_type.as_pointer(), name="arc_header_i32")
        return builder.gep(
            header_i32,
            [ir.Constant(int_type, index)],
            inbounds=True,
            name=f"arc_hdr_{index}",
        )

    retain_ty = ir.FunctionType(char_ptr_type, [char_ptr_type, int_type])
    retain = ir.Function(module, retain_ty, name="magic_arc_retain")
    retain_entry = retain.append_basic_block("entry")
    rb = ir.IRBuilder(retain_entry)
    payload_arg = retain.args[0]
    is_null = rb.icmp_signed("==", payload_arg, null_payload, name="arc_retain_null")
    null_done = retain.append_basic_block("null_done")
    do_retain = retain.append_basic_block("do_retain")
    retain_done = retain.append_basic_block("done")
    rb.cbranch(is_null, null_done, do_retain)
    rb.position_at_end(null_done)
    rb.ret(null_payload)
    rb.position_at_end(do_retain)
    header = payload_header_ptr(rb, payload_arg)
    strong_ptr = header_field_ptr(rb, header, 0)
    rb.atomic_rmw("add", strong_ptr, one, ordering="monotonic")
    rb.branch(retain_done)
    rb.position_at_end(retain_done)
    rb.ret(payload_arg)

    release_ty = ir.FunctionType(void_type, [char_ptr_type, int_type])
    release = ir.Function(module, release_ty, name="magic_arc_release")
    release_entry = release.append_basic_block("entry")
    rel_b = ir.IRBuilder(release_entry)
    rel_payload = release.args[0]
    rel_type_id = release.args[1]
    rel_null = rel_b.icmp_signed("==", rel_payload, null_payload, name="arc_release_null")
    rel_done = release.append_basic_block("done")
    rel_body = release.append_basic_block("body")
    rel_b.cbranch(rel_null, rel_done, rel_body)
    rel_b.position_at_end(rel_body)
    rel_header = payload_header_ptr(rel_b, rel_payload)
    rel_strong_ptr = header_field_ptr(rel_b, rel_header, 0)
    rel_weak_ptr = header_field_ptr(rel_b, rel_header, 1)
    prev_strong = rel_b.atomic_rmw("sub", rel_strong_ptr, one, ordering="monotonic", name="arc_prev_strong")
    still_alive = rel_b.icmp_signed(">", prev_strong, one, name="arc_still_alive")
    drop_block = release.append_basic_block("drop_payload")
    rel_b.cbranch(still_alive, rel_done, drop_block)
    rel_b.position_at_end(drop_block)
    rel_b.call(drop_obj_payload, [rel_b.bitcast(rel_payload, void_ptr_type), rel_type_id])
    rel_weak = rel_b.load(rel_weak_ptr, name="arc_rel_weak")
    free_block = release.append_basic_block("free_block")
    rel_b.cbranch(rel_b.icmp_signed("==", rel_weak, zero, name="arc_weak_zero"), free_block, rel_done)
    rel_b.position_at_end(free_block)
    rel_b.call(free_fn, [rel_header])
    rel_b.branch(rel_done)
    rel_b.position_at_end(rel_done)
    rel_b.ret_void()

    return {
        "magic_arc_retain": retain,
        "magic_arc_release": release,
    }
