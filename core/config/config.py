import json
import re
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class BackendConfig:
    base_url: str
    publishable_key: str


def load_backend_config() -> BackendConfig:
    root = Path(__file__).resolve().parents[2]
    local = root / "config.json"
    path = local if local.is_file() else root / "backend.json"
    with path.open(encoding="utf-8") as stream:
        return parse_backend_config(json.load(stream))


def _validate_backend_url(base_url: str) -> None:
    invalid_url = "Invalid AtlasPress backend URL."
    if (
        not base_url.isascii()
        or "?" in base_url
        or "#" in base_url
        or any(ord(char) <= 32 or ord(char) == 127 for char in base_url)
    ):
        raise ValueError(invalid_url)

    url = urlsplit(base_url)
    hostname = url.hostname
    authority = re.fullmatch(r"(\[[^\]]+\]|[^:\[\]]+)(?::([0-9]+))?", url.netloc)
    if (
        hostname is None
        or authority is None
        or url.username is not None
        or url.path
        or url.scheme not in {"http", "https"}
    ):
        raise ValueError(invalid_url)

    port = authority[2]
    if port is not None and int(port) > 65535:
        raise ValueError(invalid_url)

    try:
        address = ip_address(hostname)
    except ValueError:
        if authority[1].startswith("[") or not all(
            re.fullmatch(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?", label)
            for label in hostname.removesuffix(".").split(".")
        ):
            raise ValueError(invalid_url) from None
        is_loopback = hostname == "localhost"
    else:
        is_loopback = address.is_loopback

    if url.scheme == "http" and not is_loopback:
        raise ValueError(invalid_url)


def parse_backend_config(document: object) -> BackendConfig:
    if not isinstance(document, dict) or not isinstance(config := document.get("supabase"), dict):
        raise ValueError("Expected a Supabase backend configuration object.")
    raw_url = config.get("baseUrl")
    raw_key = config.get("publishableKey")
    if not isinstance(raw_url, str) or not isinstance(raw_key, str):
        raise ValueError("Expected a backend URL and public publishable key as strings.")

    base_url = raw_url.strip().rstrip("/")
    key = raw_key.strip()
    _validate_backend_url(base_url)
    if re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", key) is None:
        raise ValueError("Supabase requires a public publishable key.")
    return BackendConfig(base_url, key)


if __name__ == "__main__":
    import sys

    try:
        with Path(sys.argv[1]).open(encoding="utf-8") as stream:
            config = parse_backend_config(json.load(stream))
        public = {
            "supabase": {"baseUrl": config.base_url, "publishableKey": config.publishable_key}
        }
        Path(sys.argv[2]).write_text(json.dumps(public, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError):
        sys.exit("Supply a backend configuration with a project URL and public publishable key.")
