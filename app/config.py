"""Settings, read from environment variables only."""
import os

from dotenv import load_dotenv

load_dotenv()


def setting(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def required(name: str) -> str:
    value = setting(name)
    if not value:
        raise RuntimeError(f"Set the {name} environment variable")
    return value
