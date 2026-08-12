from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Mapping, MutableMapping


_RUNTIME_SECRET_FILENAME = ".barsan-runtime-secrets.json"


def _port(value: str) -> str:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError("PORT must be an integer between 1 and 65535.") from exc
    if not 1 <= parsed <= 65535:
        raise RuntimeError("PORT must be an integer between 1 and 65535.")
    return str(parsed)


def _identity(value: str, name: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a positive integer.") from exc
    if not 1 <= parsed <= 2_147_483_647:
        raise RuntimeError(f"{name} must be a positive integer.")
    return parsed


def _truthy(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def configure_runtime(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if environment is None else environment)
    raw_data_root = (env.get("RAILWAY_VOLUME_MOUNT_PATH") or env.get("DATA_DIR") or "/data").rstrip("/")
    if not raw_data_root or raw_data_root == "/":
        raise RuntimeError("DATA_DIR must be an absolute directory other than filesystem root.")
    if os.name == "posix" and not raw_data_root.startswith("/"):
        raise RuntimeError("DATA_DIR must be an absolute path on Linux.")
    data_root = PurePosixPath(raw_data_root) if raw_data_root.startswith("/") else Path(raw_data_root)
    env["DATA_DIR"] = str(data_root)

    if env.get("DATABASE_URL", "") in {"", "sqlite:////data/barsan.db"}:
        env["DATABASE_URL"] = f"sqlite:///{(data_root / 'barsan.db').as_posix()}"
    defaults = {
        "UPLOAD_DIR": ("/data/uploads", data_root / "uploads"),
        "UPLOAD_SESSION_DIR": ("/data/upload-sessions", data_root / "upload-sessions"),
        "BACKUP_DIR": ("/data/backups", data_root / "backups"),
    }
    for name, (legacy, target) in defaults.items():
        if env.get(name, "") in {"", legacy}:
            env[name] = str(target)

    # Railway injects PORT at runtime. Keep 8080 only as a non-Railway/local fallback.
    env["PORT"] = _port(env.get("PORT", "8080"))
    env.setdefault("TRUSTED_PROXY_IPS", "127.0.0.1")
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    return env


def _chown_if_exists(path: Path, uid: int, gid: int) -> None:
    try:
        if path.exists() or path.is_symlink():
            os.chown(path, uid, gid, follow_symlinks=False)
    except FileNotFoundError:
        pass


def prepare_storage(env: Mapping[str, str]) -> None:
    """Prepare the Railway volume without recursively scanning it on every deploy.

    Normal startup only touches boot-critical directories/files, so a large upload
    corpus cannot delay the HTTP socket. Full recursive ownership repair remains an
    explicit one-off operation through BARSAN_REPAIR_VOLUME_OWNERSHIP=true.
    """
    paths = {
        Path(env["DATA_DIR"]),
        Path(env["UPLOAD_DIR"]),
        Path(env["UPLOAD_SESSION_DIR"]),
        Path(env["BACKUP_DIR"]),
    }
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(0o700)

    if os.name != "posix" or os.geteuid() != 0:
        return

    uid = _identity(env.get("BARSAN_RUN_UID", "10001"), "BARSAN_RUN_UID")
    gid = _identity(env.get("BARSAN_RUN_GID", "10001"), "BARSAN_RUN_GID")
    data_root = Path(env["DATA_DIR"])
    ownership_marker = data_root / f".barsan-owner-{uid}-{gid}-fast-v3"
    repair_all = _truthy(env.get("BARSAN_REPAIR_VOLUME_OWNERSHIP"), False)

    for path in paths:
        os.chown(path, uid, gid, follow_symlinks=False)
    for name in (
        "barsan.db", "barsan.db-wal", "barsan.db-shm",
        ".barsan-sqlite-single-replica.lock", _RUNTIME_SECRET_FILENAME,
    ):
        _chown_if_exists(data_root / name, uid, gid)

    if repair_all:
        for current_root, directories, files in os.walk(data_root, followlinks=False):
            _chown_if_exists(Path(current_root), uid, gid)
            for name in directories:
                _chown_if_exists(Path(current_root) / name, uid, gid)
            for name in files:
                _chown_if_exists(Path(current_root) / name, uid, gid)

    ownership_marker.touch(exist_ok=True)
    os.chown(ownership_marker, uid, gid, follow_symlinks=False)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def _read_secret_store(path: Path) -> dict[str, str]:
    try:
        if not path.exists():
            return {}
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"Runtime secret store is not a regular file: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
    except (OSError, json.JSONDecodeError) as exc:
        print(f"BARSAN_RUNTIME_SECRET_STORE warning=read_failed type={type(exc).__name__}", flush=True)
        return {}


def _write_secret_store(path: Path, data: Mapping[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{secrets.token_hex(4)}")
    payload = json.dumps(dict(data), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        try:
            path.chmod(0o600)
        except OSError:
            pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def ensure_runtime_credentials(env: MutableMapping[str, str]) -> dict[str, str]:
    """Make production boot resilient to missing generated secrets.

    Explicit Railway Variables always win. When JWT/provider-encryption secrets are
    absent, strong values are generated once and persisted on the attached volume so
    sessions and encrypted provider keys survive redeploys. A missing initial admin
    password also receives a strong fallback; it is used only when seed_admin really
    needs to create an owner.
    """
    if env.get("ENVIRONMENT", "production").strip().lower() != "production":
        return {"jwt": "not_required", "provider": "not_required", "admin": "not_required"}

    auto_secrets = _truthy(env.get("BARSAN_AUTO_GENERATE_RUNTIME_SECRETS"), True)
    auto_admin = _truthy(env.get("BARSAN_AUTO_GENERATE_INITIAL_ADMIN_PASSWORD"), True)
    store_path = Path(env["DATA_DIR"]) / _RUNTIME_SECRET_FILENAME
    store = _read_secret_store(store_path)
    changed = False
    generated_admin = False

    def resolve(env_key: str, store_key: str, min_len: int, token_bytes: int, *, enabled: bool = True) -> str:
        nonlocal changed
        current = str(env.get(env_key, "") or "").strip()
        if len(current) >= min_len:
            return "provided"
        persisted = str(store.get(store_key, "") or "")
        if len(persisted) >= min_len:
            env[env_key] = persisted
            return "persisted"
        if not enabled:
            return "missing"
        value = secrets.token_urlsafe(token_bytes)
        while len(value) < min_len:
            value += secrets.token_urlsafe(token_bytes)
        env[env_key] = value
        store[store_key] = value
        changed = True
        return "generated"

    jwt_state = resolve("JWT_SECRET", "jwt_secret", 32, 48, enabled=auto_secrets)

    # Backward compatibility: older Barsan releases encrypted dynamic provider keys
    # with JWT_SECRET whenever PROVIDER_KEY_ENCRYPTION_SECRET was unset. Reusing JWT
    # here prevents a redeploy from making already-stored API keys undecryptable.
    provider_current = str(env.get("PROVIDER_KEY_ENCRYPTION_SECRET", "") or "").strip()
    provider_persisted = str(store.get("provider_key_encryption_secret", "") or "")
    if len(provider_current) >= 32:
        provider_state = "provided"
    elif len(provider_persisted) >= 32:
        env["PROVIDER_KEY_ENCRYPTION_SECRET"] = provider_persisted
        provider_state = "persisted"
    elif len(str(env.get("JWT_SECRET", "") or "")) >= 32:
        env["PROVIDER_KEY_ENCRYPTION_SECRET"] = env["JWT_SECRET"]
        store["provider_key_encryption_secret"] = env["JWT_SECRET"]
        changed = True
        provider_state = "derived_jwt"
    else:
        provider_state = resolve(
            "PROVIDER_KEY_ENCRYPTION_SECRET", "provider_key_encryption_secret", 32, 48, enabled=auto_secrets
        )

    admin_state = resolve(
        "INITIAL_ADMIN_PASSWORD", "initial_admin_password", 12, 24, enabled=auto_admin
    )
    generated_admin = admin_state == "generated"

    if changed:
        try:
            _write_secret_store(store_path, store)
        except OSError as exc:
            # Boot remains possible even without persistence; make the durability issue
            # explicit in logs rather than turning it into a network-healthcheck loop.
            print(f"BARSAN_RUNTIME_SECRET_STORE warning=write_failed type={type(exc).__name__} detail={exc}", flush=True)

    print(
        f"BARSAN_RUNTIME_CREDENTIALS jwt={jwt_state} provider={provider_state} admin={admin_state} store={store_path}",
        flush=True,
    )
    if generated_admin:
        print(
            "BARSAN_BOOTSTRAP_ADMIN_PASSWORD_GENERATED "
            f"username={env.get('MASTER_ADMIN_USERNAME') or env.get('INITIAL_ADMIN_USERNAME') or 'admin'} "
            f"password={env['INITIAL_ADMIN_PASSWORD']} "
            "note=save-this-password;it-is-only-used-if-an-owner-must-be-created",
            flush=True,
        )
    return {"jwt": jwt_state, "provider": provider_state, "admin": admin_state}


def uvicorn_command(env: Mapping[str, str]) -> list[str]:
    return [
        sys.executable,
        "-m",
        "uvicorn",
        "main:app",
        "--host",
        "0.0.0.0",
        "--port",
        env["PORT"],
        "--proxy-headers",
        "--forwarded-allow-ips",
        env["TRUSTED_PROXY_IPS"],
        "--timeout-keep-alive",
        "5",
    ]


def main() -> None:
    env = configure_runtime()
    try:
        prepare_storage(env)
        storage_prep = "ok"
    except Exception as exc:
        storage_prep = f"deferred:{type(exc).__name__}"
        print(f"BARSAN_STORAGE_PREP warning={storage_prep} detail={exc}", flush=True)

    # This happens before importing main.py inside Uvicorn, so generated/persisted
    # secrets are visible to all module-level configuration reads.
    ensure_runtime_credentials(env)

    print(
        f"BARSAN_START mode=docker port={env['PORT']} "
        f"data_root={env['DATA_DIR']} storage_prep={storage_prep} trusted_proxies={env['TRUSTED_PROXY_IPS']}",
        flush=True,
    )
    command = uvicorn_command(env)
    if os.name == "posix":
        os.execvpe(sys.executable, command, env)
    raise SystemExit(subprocess.call(command, env=env))


if __name__ == "__main__":
    main()
