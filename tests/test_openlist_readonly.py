"""守护 OpenList 客户端严格只读：禁止存在任何写方法。"""
from backend.openlist import client as ol_client

_FORBIDDEN_WRITE_VERBS = (
    "mkdir",
    "move",
    "rename",
    "remove",
    "delete",
    "upload",
    "write",
    "create",
    "update",
    "put",
    "copy",
)


def test_openlist_client_is_strictly_readonly():
    public_methods = [
        name
        for name in dir(ol_client.OpenListClient)
        if not name.startswith("_") and callable(getattr(ol_client.OpenListClient, name))
    ]
    allowed = {"ping", "login", "storage_list", "fs_list", "fs_get", "probe_direct_link"}
    assert set(public_methods) == allowed
    for name in public_methods:
        low = name.lower()
        assert not any(v in low for v in _FORBIDDEN_WRITE_VERBS), f"forbidden write method: {name}"
