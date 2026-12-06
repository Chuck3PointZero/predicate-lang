from predicate.ffi import pure_pred


@pure_pred
def p_is_test_file(path):
    return path.startswith("tests/") or path.rsplit("/", 1)[-1].startswith("test_")
