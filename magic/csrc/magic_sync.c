/* Sync helpers for Magic runtime (atomic field updates, pointer handoff). */

#include <stdint.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <stdatomic.h>
#endif

/* Atomically increment an i32 field in a class payload (offset bytes from payload start). */
int32_t magic_sync_bump_arc_i32(int64_t payload_i64, int32_t field_offset, int32_t delta) {
    if (payload_i64 == 0) {
        return 0;
    }
    char* payload = (char*)(uintptr_t)payload_i64;
    int32_t* field = (int32_t*)(payload + field_offset);
#ifdef _WIN32
    return (int32_t)InterlockedExchangeAdd((volatile LONG*)field, (LONG)delta) + delta;
#else
    return __atomic_fetch_add(field, delta, __ATOMIC_SEQ_CST) + delta;
#endif
}

/* Return a class payload pointer as int64 (spawn handoff for Send-checked Arc). */
int64_t magic_obj_ptr_i64(char* payload) {
    if (payload == NULL) {
        return 0;
    }
    return (int64_t)(uintptr_t)payload;
}
