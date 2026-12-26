/*
 * Magic runtime: invoke a C-callable function pointer (callback POC).
 */

int __apply_fn_i32_i32(void* fn, int a, int b) {
    int (*callback)(int, int) = (int (*)(int, int))fn;
    return callback ? callback(a, b) : 0;
}
