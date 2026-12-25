from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.auth import get_current_admin
from app.notify import fire_event
import hashlib, os, re, tempfile

router = APIRouter()

AUTH_KEYS_PATH = "/host/.ssh/authorized_keys"
VALID_KEY_TYPES = {
    "ssh-rsa", "ssh-ed25519", "ssh-dss",
    "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com",
}

def _key_id(key_type: str, key_b64: str) -> str:
    return hashlib.sha256(f"{key_type} {key_b64}".encode()).hexdigest()[:16]

def _parse_line(raw: str):
    """Returns parsed key dict or None if line is not a recognized key."""
    line = raw.strip()
    if not line:
        return None
    disabled = False
    actual = line
    if line.startswith("#DISABLED# "):
        disabled = True
        actual = line[len("#DISABLED# "):]
    elif line.startswith("#"):
        return None

    parts = actual.split(None, 2)
    if len(parts) < 2:
        return None

    key_type, key_b64 = parts[0], parts[1]
    comment = parts[2].strip() if len(parts) > 2 else ""

    if key_type not in VALID_KEY_TYPES:
        # Could have options prefix: permit-* or restrict,...
        if len(parts) >= 3 and parts[1] in VALID_KEY_TYPES:
            key_type = parts[1]
            rest = actual.split(None, 3)
            key_b64 = rest[2] if len(rest) > 2 else ""
            comment = rest[3].strip() if len(rest) > 3 else ""
        else:
            return None

    if not re.match(r'^[A-Za-z0-9+/=]+$', key_b64):
        return None

    return {
        "disabled": disabled,
        "key_type": key_type,
        "key_b64": key_b64,
        "comment": comment,
        "id": _key_id(key_type, key_b64),
        "full_key": actual.strip(),
    }

def read_all_keys():
    if not os.path.exists(AUTH_KEYS_PATH):
        return []
    keys = []
    with open(AUTH_KEYS_PATH) as f:
        for raw in f:
            p = _parse_line(raw.rstrip("\n"))
            if p:
                keys.append({
                    "id": p["id"],
                    "type": p["key_type"],
                    "comment": p["comment"],
                    "key_preview": p["key_b64"][:24] + "..." + p["key_b64"][-8:],
                    "full_key": p["full_key"],
                    "enabled": not p["disabled"],
                })
    return keys

def write_all_keys(keys):
    dir_path = os.path.dirname(AUTH_KEYS_PATH)
    os.makedirs(dir_path, exist_ok=True)
    lines = []
    for k in keys:
        lines.append(k["full_key"] if k["enabled"] else f"#DISABLED# {k['full_key']}")
    content = "\n".join(lines) + ("\n" if lines else "")
    fd, tmp = tempfile.mkstemp(dir=dir_path)
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(content)
        os.chmod(tmp, 0o600)
        os.replace(tmp, AUTH_KEYS_PATH)
    except Exception:
        os.unlink(tmp)
        raise

@router.get("/api/ssh-keys")
async def list_ssh_keys(_=Depends(get_current_admin)):
    return {"keys": read_all_keys()}

class AddKeyRequest(BaseModel):
    key: str
    label: str = ""

@router.post("/api/ssh-keys")
async def add_ssh_key(body: AddKeyRequest, _=Depends(get_current_admin)):
    p = _parse_line(body.key.strip())
    if not p:
        raise HTTPException(400, "Invalid SSH public key format")
    keys = read_all_keys()
    if any(k["id"] == p["id"] for k in keys):
        raise HTTPException(409, "Key already exists")
    full_key = p["full_key"]
    comment = body.label.strip() or p["comment"]
    if body.label.strip() and not p["comment"]:
        full_key = f"{full_key} {body.label.strip()}"
    keys.append({
        "id": p["id"],
        "type": p["key_type"],
        "comment": comment,
        "key_preview": p["key_b64"][:24] + "..." + p["key_b64"][-8:],
        "full_key": full_key,
        "enabled": True,
    })
    write_all_keys(keys)
    label = comment or p["key_type"]
    fire_event("ssh_key_added", f"🔑 *SSH Key Added*\nLabel: `{label}`\nType: `{p['key_type']}`")
    return {"success": True, "id": p["id"]}

@router.delete("/api/ssh-keys/{key_id}")
async def delete_ssh_key(key_id: str, _=Depends(get_current_admin)):
    keys = read_all_keys()
    removed = next((k for k in keys if k["id"] == key_id), None)
    new_keys = [k for k in keys if k["id"] != key_id]
    if len(new_keys) == len(keys):
        raise HTTPException(404, "Key not found")
    write_all_keys(new_keys)
    label = removed["comment"] or removed["type"] if removed else key_id
    fire_event("ssh_key_removed", f"🗑 *SSH Key Removed*\nLabel: `{label}`")
    return {"success": True}

@router.patch("/api/ssh-keys/{key_id}/toggle")
async def toggle_ssh_key(key_id: str, _=Depends(get_current_admin)):
    keys = read_all_keys()
    found = False
    new_state = None
    toggled_key = None
    for k in keys:
        if k["id"] == key_id:
            k["enabled"] = not k["enabled"]
            new_state = k["enabled"]
            toggled_key = k
            found = True
            break
    if not found:
        raise HTTPException(404, "Key not found")
    write_all_keys(keys)
    label = toggled_key["comment"] or toggled_key["type"] if toggled_key else key_id
    status = "✅ Unblocked" if new_state else "🔴 Blocked"
    fire_event("ssh_key_toggled", f"🔐 *SSH Key {status}*\nLabel: `{label}`")
    return {"success": True, "enabled": new_state}
