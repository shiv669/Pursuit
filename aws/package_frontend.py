"""Build and validate the public static site archive for Amplify."""

from __future__ import annotations

import argparse
import html.parser
import json
import os
from pathlib import Path, PurePosixPath
import re
import zipfile

PUBLIC_FILES = (
    "index.html",
    "coordinator.html",
    "participant.html",
    "recorded-demo.html",
    "auth-config.js",
    "css/style.css",
    "css/public.css",
    "css/recorded.css",
    "css/chat.css",
    "css/landing.css",
    "js/presentation.js",
    "js/coordinator.js",
    "js/event_setup.js",
    "js/participant.js",
    "js/http.js",
    "js/judge-state.js",
    "js/home.js",
    "js/recorded-demo.js",
    "judge-evidence.json",
)


class AssetReferences(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.references: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        key = "href" if tag in ("link", "a") else "src" if tag == "script" else None
        value = values.get(key) if key else None
        if value and not re.match(r"^(?:[a-z]+:|//|#)", value, re.I):
            self.references.append(value.split("?", 1)[0].split("#", 1)[0])


def build_archive(web_root: Path, output: Path) -> tuple[str, ...]:
    root = web_root.resolve(strict=True)
    if (root / "_next").is_dir():
        return _build_next_export(root, output)
    files: dict[str, Path] = {}
    for name in PUBLIC_FILES:
        path = root.joinpath(*PurePosixPath(name).parts)
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"Required public asset is missing or unsafe: {name}")
        if name == "auth-config.js":
            config = path.read_text(encoding="utf-8-sig")
            if re.search(r"(?:client[_-]?secret|access[_-]?token|refresh[_-]?token|private[_-]?key|password)", config, re.I):
                raise ValueError("Authentication config contains a secret or token field")
        if name == "judge-evidence.json":
            try:
                evidence = json.loads(path.read_text(encoding="utf-8-sig"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ValueError("Recorded judge evidence must be valid JSON") from exc
            required = {"whole", "commitment", "participant"}
            if (evidence.get("recording_type") != "REAL_ENGINE_SYNTHETIC_EXECUTION"
                    or evidence.get("execution_mode") != "LOCAL_SYNTHETIC"
                    or not evidence.get("steps")
                    or set(evidence.get("comparison", {})) != required):
                raise ValueError("Recorded judge evidence is incomplete or has unknown provenance")
        files[name] = path

    names = set(files)
    for name in ("index.html", "coordinator.html", "participant.html", "recorded-demo.html"):
        parser = AssetReferences()
        source = files[name].read_text(encoding="utf-8-sig")
        if name == "index.html" and re.search(r"(?:/api/(?:state|action)|localhost|127\.0\.0\.1)", source, re.I):
            raise ValueError("Public homepage references a local-only endpoint")
        parser.feed(source)
        for ref in parser.references:
            clean = ref.split("?", 1)[0].split("#", 1)[0]
            normalized = PurePosixPath("index.html" if clean in ("", "/") else clean.lstrip("/"))
            if ".." in normalized.parts or normalized.as_posix() not in names:
                raise ValueError(f"{name} references missing or unsafe asset: {ref}")

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in PUBLIC_FILES:
            archive.write(files[name], arcname=name)

    with zipfile.ZipFile(output) as archive:
        actual = tuple(archive.namelist())
        if actual != PUBLIC_FILES or any("\\" in name or name.startswith("/") for name in actual):
            raise ValueError("Archive layout validation failed")
        for name in actual:
            if not archive.read(name):
                raise ValueError(f"Empty public asset: {name}")
    return actual


def _build_next_export(root: Path, output: Path) -> tuple[str, ...]:
    required = ("index.html", "coordinator.html", "participant.html", "recorded-demo.html", "auth-config.js", "judge-evidence.json")
    for name in required:
        if not root.joinpath(*PurePosixPath(name).parts).is_file():
            raise ValueError(f"Next static export is missing required route or data: {name}")
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if path.is_symlink() or relative.startswith("../") or "\\" in relative:
            raise ValueError(f"Unsafe file in Next export: {relative}")
        if path.name.startswith(".env") or path.suffix.lower() in {".pem", ".key", ".p12", ".log", ".map"}:
            raise ValueError(f"Private or unnecessary artifact in Next export: {relative}")
        if path.name in {"auth-config.example.js", "credentials.json"}:
            raise ValueError(f"Private or example configuration may not be published: {relative}")
    config = (root / "auth-config.js").read_text(encoding="utf-8-sig")
    if re.search(r"(?:client[_-]?secret|access[_-]?token|refresh[_-]?token|private[_-]?key|password)\s*:", config, re.I):
        raise ValueError("Authentication config contains a secret or token field")
    evidence = json.loads((root / "judge-evidence.json").read_text(encoding="utf-8-sig"))
    if evidence.get("recording_type") != "REAL_ENGINE_SYNTHETIC_EXECUTION" or evidence.get("execution_mode") != "LOCAL_SYNTHETIC" or not evidence.get("steps"):
        raise ValueError("Recorded demo evidence is missing its synthetic provenance")
    names = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    for page in ("index.html", "coordinator.html", "participant.html", "recorded-demo.html"):
        parser = AssetReferences()
        parser.feed((root / page).read_text(encoding="utf-8-sig"))
        for ref in parser.references:
            clean = ref.split("?", 1)[0].split("#", 1)[0]
            normalized = PurePosixPath("index.html" if clean in ("", "/") else clean.lstrip("/"))
            if ".." in normalized.parts or normalized.as_posix() not in names:
                raise ValueError(f"{page} references missing or unsafe export asset: {ref}")
    output.parent.mkdir(parents=True, exist_ok=True)
    entries = tuple(sorted(names))
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in entries:
            if not root.joinpath(*PurePosixPath(name).parts).read_bytes():
                raise ValueError(f"Empty Next export asset: {name}")
            archive.write(root.joinpath(*PurePosixPath(name).parts), arcname=name)
    with zipfile.ZipFile(output) as archive:
        actual = tuple(archive.namelist())
        if actual != entries or any("\\" in name or name.startswith("/") for name in actual):
            raise ValueError("Next export archive paths are invalid")
    return actual


def main() -> int:
    cli = argparse.ArgumentParser()
    cli.add_argument("--web-root", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    entries = build_archive(args.web_root, args.output)
    print(f"Validated {len(entries)} public assets; archive bytes={args.output.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
