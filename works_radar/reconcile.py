def _ids(values, name):
    """接收 ID 可迭代对象，保持字符串原值并校验。"""
    if values is None or isinstance(values, (str, bytes)):
        raise ValueError(f"{name} must be an iterable of string IDs")
    try:
        items = list(values)
    except TypeError as exc:
        raise ValueError(f"{name} must be iterable") from exc
    for item in items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{name} contains an invalid ID")
    return items


def reconcile(previous, current, displayed, *, end_proof, interrupted=False, reference=None):
    """对比历史/当前快照，返回纯 JSON 可序列化结果。"""
    prev = _ids(previous, "previous")
    cur = _ids(current, "current")
    if displayed is not None:
        if isinstance(displayed, bool) or not isinstance(displayed, int) or displayed < 0:
            raise ValueError("displayed must be a non-negative int or None")
    ref = None if reference is None else _ids(reference, "reference")

    prev_set, cur_set = set(prev), set(cur)
    unique = len(cur_set)
    duplicates = len(cur) - unique  # 重复出现多出的条数
    gap = None if displayed is None else displayed - unique
    added = sorted(cur_set - prev_set)
    absent = sorted(prev_set - cur_set)

    if ref is None:
        missing = extra = None
        ref_mismatch = False
    else:
        ref_set = set(ref)
        missing = sorted(ref_set - cur_set)
        extra = sorted(cur_set - ref_set)
        ref_mismatch = bool(missing or extra)

    number_mismatch = gap is not None and gap != 0
    if not end_proof or interrupted:
        status = "incomplete"
    elif number_mismatch or ref_mismatch:
        status = "mismatch"
    elif ref is not None:
        status = "verified"
    else:
        status = "traversed"

    return {
        "unique": unique,
        "duplicates": duplicates,
        "gap": gap,
        "added": added,
        "absent": absent,
        "missing": missing,
        "extra": extra,
        "status": status,
    }
