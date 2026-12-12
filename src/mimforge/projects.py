"""Project storage for Mimforge (plan Phase 1, step 1.1).

A project is a folder holding one SQLite database plus a manifest.
The database is the source of truth for structured records (practicals,
demonstrations, steps, designs, runs); the manifest records a SHA-256
hash of the project's canonical logical content, a SHA-256 of the
project.db file bytes themselves (so trailing garbage SQLite itself
tolerates is still caught at open), and of every media file -- so a
save -> reopen -> save round trip is verifiable (test T1.1).

Everything here is generic: records are stored as JSON payloads keyed by
``kind`` and ``id``. Nothing in this module knows about any particular
practical, subject or syllabus.
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

MANIFEST_NAME = "manifest.json"
DB_NAME = "project.db"


class ProjectError(Exception):
    """Base error for project storage failures."""


class IntegrityError(ProjectError):
    """Raised when a stored project fails its manifest hash check."""


def _utc_now_iso() -> str:
    """Current UTC time as an ISO-8601 string (second precision)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_timestamp(value: Any) -> Optional[datetime]:
    """Parse a stored ISO-8601 timestamp to an aware UTC datetime.

    Anything unparseable is None, never an exception: a manifest
    edited outside the app must not break the project list."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@dataclass
class ProjectSummary:
    """One row of the saved-projects list: enough to tell
    same-titled copies apart without opening them.

    ``created_at`` is when the project was first saved;
    ``updated_at`` is the last save. ``has_demonstration`` says
    whether a demonstration recording was imported into the
    project, and ``episode_count`` how many episodes it holds --
    the copy that carries the teacher's recording is the one
    whose replay and verification work."""

    project_id: str
    title: str
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    has_demonstration: bool = False
    episode_count: int = 0


def _read_manifest(root: Path) -> dict[str, Any]:
    """A manifest as a plain dict; missing or unreadable is an
    empty dict, never an exception -- the list shows the project
    with its folder name and no dates rather than hiding it."""
    try:
        data = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _folder_mtime(root: Path) -> Optional[datetime]:
    try:
        return datetime.fromtimestamp(root.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _demonstration_counts(db_path: Path) -> tuple[bool, int]:
    """(has demonstration, episode count) from a read-only peek
    at the records table.

    A project with an episode set counts the set's episodes; a
    project with only demonstration records (the pre-episode
    shape) counts those records. Any damage -- a missing table,
    a corrupt database -- answers (False, 0): the list must
    never break on a project the seal will refuse to open."""
    try:
        with closing(
            sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        ) as conn:
            rows = conn.execute(
                "SELECT kind, payload FROM records "
                "WHERE kind IN (?, ?)",
                ("demonstration", "episodes"),
            ).fetchall()
    except sqlite3.Error:
        return False, 0
    demo_rows = sum(1 for kind, _ in rows if kind == "demonstration")
    set_counts: list[int] = []
    for kind, payload in rows:
        if kind != "episodes":
            continue
        try:
            episodes = json.loads(payload).get("episodes")
        except ValueError:
            continue
        if isinstance(episodes, list):
            set_counts.append(len(episodes))
    if set_counts:
        count = sum(set_counts)
        return (count > 0 or demo_rows > 0), (count if count else demo_rows)
    return demo_rows > 0, demo_rows


def project_summary(base_dir: str | Path, project_id: str) -> ProjectSummary:
    """Summarise one stored project for the saved-projects list.

    The title comes from the manifest (folder id as fallback);
    the dates come from the manifest stamps, falling back to the
    folder / manifest file times for projects saved before the
    stamps existed. The demonstration flags come from a
    read-only peek at the records table -- this never verifies
    the seal and never opens the project, so a tampered project
    still lists and is refused only when opened."""
    _check_project_id(project_id)
    root = Path(base_dir) / project_id
    manifest = _read_manifest(root)
    title = manifest.get("title") or project_id
    created = _parse_timestamp(manifest.get("created_at"))
    if created is None:
        created = _folder_mtime(root)
    updated = _parse_timestamp(manifest.get("updated_at"))
    if updated is None:
        try:
            updated = datetime.fromtimestamp(
                (root / MANIFEST_NAME).stat().st_mtime, tz=timezone.utc
            )
        except OSError:
            updated = created
    has_demo, episode_count = _demonstration_counts(root / DB_NAME)
    return ProjectSummary(
        project_id=project_id,
        title=title,
        created_at=created,
        updated_at=updated,
        has_demonstration=has_demo,
        episode_count=episode_count,
    )


def _canonical_json(payload: Any) -> bytes:
    """Deterministic serialisation: sorted keys, no whitespace variance."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _check_project_id(project_id: str) -> None:
    """A project id names ONE folder under the projects directory:
    no separators, no parent references, nothing absolute."""
    if (
        not project_id
        or project_id in (".", "..")
        or "/" in project_id
        or "\\" in project_id
    ):
        raise ProjectError(f"unsafe project id: {project_id!r}")


def _check_media_rel_path(rel_path: str) -> None:
    """A media path stays inside the project's media folder."""
    parts = rel_path.replace("\\", "/").split("/")
    if (
        not rel_path
        or rel_path.startswith("/")
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise ProjectError(f"unsafe media path: {rel_path!r}")


@dataclass
class Project:
    """An open project: its folder, its records, its media hashes."""

    root: Path
    project_id: str
    title: str
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    media: dict[str, str] = field(default_factory=dict)  # rel path -> sha256
    closed: bool = field(default=False, compare=False, repr=False)

    def close(self) -> None:
        """Mark the project closed (idempotent).

        Storage connections are transient and closed
        deterministically by every operation (see ``_write_db``
        and ``open_project``), so closing is a lifecycle promise,
        not a handle release: after ``close()``, ``save()``
        refuses. Owners that create throwaway projects (probes,
        tests) close them in a ``finally`` so the discipline is
        explicit at the call site -- on Windows an unclosed store
        is a locked ``project.db`` (WinError 32, CI run
        45991918059)."""
        self.closed = True

    # -- records ---------------------------------------------------------
    def put_record(self, kind: str, record_id: str, payload: dict[str, Any]) -> None:
        self.records.setdefault(kind, {})[record_id] = payload

    def get_record(self, kind: str, record_id: str) -> Optional[dict[str, Any]]:
        return self.records.get(kind, {}).get(record_id)

    def list_records(self, kind: str) -> dict[str, dict[str, Any]]:
        return dict(self.records.get(kind, {}))

    def delete_record(self, kind: str, record_id: str) -> bool:
        bucket = self.records.get(kind, {})
        if record_id in bucket:
            del bucket[record_id]
            # A bucket left empty must go with its last record:
            # the database round trip stores no empty buckets, so
            # a surviving empty bucket would make the saved
            # manifest hash differ from the reopened project's
            # hash and the project could never be opened again.
            if not bucket:
                del self.records[kind]
            return True
        return False

    # -- media -----------------------------------------------------------
    def add_media(self, rel_path: str, data: bytes) -> str:
        """Store a media blob under the project folder; return its hash."""
        _check_media_rel_path(rel_path)
        target = self.root / "media" / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        digest = _sha256(data)
        self.media[f"media/{rel_path}"] = digest
        return digest

    def add_media_file(self, rel_path: str, source: str | Path) -> str:
        """Copy a file into the project's media folder, streaming
        (a demonstration video is never loaded whole into memory);
        return its SHA-256, registered for the manifest seal."""
        _check_media_rel_path(rel_path)
        source = Path(source)
        target = self.root / "media" / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with source.open("rb") as src, target.open("wb") as dst:
            for chunk in iter(lambda: src.read(1 << 20), b""):
                digest.update(chunk)
                dst.write(chunk)
        self.media[f"media/{rel_path}"] = digest.hexdigest()
        return digest.hexdigest()

    def read_media(self, rel_path: str) -> bytes:
        _check_media_rel_path(rel_path)
        return (self.root / "media" / rel_path).read_bytes()

    # -- persistence -----------------------------------------------------
    def content_hash(self) -> str:
        """Hash of the canonical logical content: the project's id
        and title, its records, and its media hashes -- editing the
        title directly in the database breaks the seal exactly
        like editing a record does. Empty record buckets are
        dropped before hashing: the database round trip stores no
        empty buckets, so the hash must not depend on them, or a
        save -> reopen round trip would break its own seal."""
        return _sha256(
            _canonical_json(
                {
                    "project_id": self.project_id,
                    "title": self.title,
                    "records": {
                        kind: bucket
                        for kind, bucket in self.records.items()
                        if bucket
                    },
                    "media": self.media,
                }
            )
        )

    def save(self) -> str:
        """Write the database and manifest; return the content hash.

        A damaged database file surfaces as ProjectError (the
        shell's plain-refusal type), never as a raw sqlite error
        escaping through a click handler."""
        if self.closed:
            raise ProjectError(f"project is closed: {self.project_id}")
        digest = self.content_hash()
        db_path = self.root / DB_NAME
        try:
            self._write_db(db_path)
        except sqlite3.Error as exc:
            raise ProjectError(
                f"project database is damaged: {self.project_id} ({exc})"
            ) from None
        # Creation / last-save stamps live in the manifest ONLY:
        # they are bookkeeping, not sealed content, so stamping
        # them never breaks the content hash or an older seal.
        # ``created_at`` is set on the first save and preserved
        # afterwards; ``updated_at`` moves on every save.
        created_at = _parse_timestamp(
            _read_manifest(self.root).get("created_at")
        )
        manifest = {
            "project_id": self.project_id,
            "title": self.title,
            "content_hash": digest,
            # Byte-level seal (D3, sprint 2026-12-11): the SHA-256
            # of the project.db file itself, taken after the write
            # above -- trailing garbage SQLite tolerates is caught
            # at open even though the logical content is untouched.
            "db_sha256": _file_sha256(db_path),
            "media": dict(sorted(self.media.items())),
            "format_version": 1,
            "created_at": (
                created_at.isoformat(timespec="seconds")
                if created_at is not None
                else _utc_now_iso()
            ),
            "updated_at": _utc_now_iso(),
        }
        (self.root / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
        )
        return digest

    def _write_db(self, db_path: Path) -> None:
        # ``closing`` + the transaction block: the connection is
        # CLOSED deterministically when this returns. A bare
        # ``with sqlite3.connect(...)`` commits but never closes,
        # leaving the handle to the garbage collector -- and on
        # Windows a still-open project.db cannot be deleted
        # (WinError 32).
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS records "
                "(kind TEXT, id TEXT, payload TEXT, PRIMARY KEY (kind, id))"
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("project_id", self.project_id),
            )
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("title", self.title),
            )
            conn.execute("DELETE FROM records")
            for kind, bucket in self.records.items():
                for record_id, payload in bucket.items():
                    conn.execute(
                        "INSERT INTO records (kind, id, payload) VALUES (?, ?, ?)",
                        (kind, record_id, json.dumps(payload, sort_keys=True)),
                    )
            conn.commit()

    def verify(self) -> bool:
        """True when the stored manifest hash matches the live content.

        Both seals must hold: the logical content hash AND, when
        the manifest carries one (projects saved before the
        database seal existed have none, and still verify on the
        logical seal alone), the SHA-256 of the project.db file
        bytes -- trailing garbage appended to the database fails
        here exactly like a changed record does.

        A missing or unreadable manifest is simply "not verified":
        this is a boolean check and it answers False, it does not
        raise."""
        manifest_path = self.root / MANIFEST_NAME
        if not manifest_path.exists():
            return False
        try:
            manifest = json.loads(
                manifest_path.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            return False
        if manifest.get("content_hash") != self.content_hash():
            return False
        sealed_db = manifest.get("db_sha256")
        if sealed_db is not None:
            try:
                if _file_sha256(self.root / DB_NAME) != sealed_db:
                    return False
            except OSError:
                return False
        return True


def create_project(base_dir: str | Path, project_id: str, title: str) -> Project:
    """Create a fresh project folder. Fails if the id already exists."""
    _check_project_id(project_id)
    root = Path(base_dir) / project_id
    if root.exists():
        raise ProjectError(f"project already exists: {project_id}")
    root.mkdir(parents=True)
    (root / "media").mkdir()
    (root / "packages").mkdir()
    project = Project(root=root, project_id=project_id, title=title)
    project.save()
    return project


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_project(base_dir: str | Path, project_id: str) -> Project:
    """Open an existing project, verifying its seal first: the
    manifest hash over the records, the SHA-256 of the
    project.db file bytes (trailing garbage SQLite tolerates is
    caught here), AND every media file re-hashed against the
    manifest -- a media file edited outside the app is detected
    exactly like a record edit."""
    _check_project_id(project_id)
    root = Path(base_dir) / project_id
    if not root.is_dir():
        raise ProjectError(f"no such project: {project_id}")
    db_path = root / DB_NAME
    if not db_path.exists():
        raise ProjectError(f"project has no database: {project_id}")
    records: dict[str, dict[str, Any]] = {}
    title = ""
    try:
        # Closed deterministically, like _write_db: see there.
        with closing(
            sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        ) as conn:
            for key, value in conn.execute("SELECT key, value FROM meta"):
                if key == "title":
                    title = value
            for kind, record_id, payload in conn.execute(
                "SELECT kind, id, payload FROM records"
            ):
                records.setdefault(kind, {})[record_id] = json.loads(payload)
    except sqlite3.Error as exc:
        raise ProjectError(
            f"project database is damaged: {project_id} ({exc})"
        ) from None
    except ValueError:
        raise ProjectError(
            f"project database holds unreadable records: {project_id}"
        ) from None
    try:
        manifest = json.loads(
            (root / MANIFEST_NAME).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        raise ProjectError(
            f"project manifest is missing or unreadable: {project_id}"
        ) from None
    project = Project(
        root=root,
        project_id=project_id,
        title=title,
        records=records,
        media=dict(manifest.get("media", {})),
    )
    if not project.verify():
        raise IntegrityError(
            f"manifest hash mismatch for project {project_id}: stored content "
            "does not match the database — the project may be damaged or "
            "have been edited outside the app"
        )
    for rel_path, sealed_hash in project.media.items():
        media_path = root / rel_path
        if not media_path.is_file():
            raise IntegrityError(
                f"media file missing for project {project_id}: {rel_path}"
            )
        if _file_sha256(media_path) != sealed_hash:
            raise IntegrityError(
                f"media file changed outside the app for project "
                f"{project_id}: {rel_path}"
            )
    return project


def copy_project(base_dir: str | Path, project_id: str, new_id: str) -> Project:
    """Duplicate a project under a new id: a deep copy of the
    records and of every file in the project folder (media,
    packages, database), with a fresh identity -- a new manifest,
    a new content hash, a new database seal and a new created_at
    stamp -- and the same title and content. The copy reopens
    cleanly under its own seal; the source is untouched.

    The source is opened first, so a project whose seal is
    broken cannot be copied: the copy is refused exactly as an
    open would be (``IntegrityError``). A copy onto an existing
    id, or onto the source's own id, is refused in plain words
    (``ProjectError``)."""
    _check_project_id(project_id)
    _check_project_id(new_id)
    if new_id == project_id:
        raise ProjectError(
            f"copy needs a different project id: {project_id!r}"
        )
    source = open_project(base_dir, project_id)
    root = Path(base_dir) / new_id
    if root.exists():
        raise ProjectError(f"project already exists: {new_id}")
    try:
        shutil.copytree(source.root, root)
    except OSError as exc:
        shutil.rmtree(root, ignore_errors=True)
        raise ProjectError(
            f"project could not be copied: {project_id} ({exc})"
        ) from None
    # The copied manifest still stamps the source's identity and
    # created_at: drop it, so the copy's first save stamps a
    # fresh created_at and a manifest (content hash + database
    # seal) for the new id. The copied database is rewritten by
    # save() from the records, so its meta project_id follows
    # the new id too.
    (root / MANIFEST_NAME).unlink(missing_ok=True)
    duplicated = Project(
        root=root,
        project_id=new_id,
        title=source.title,
        records=copy.deepcopy(source.records),
        media=dict(source.media),
    )
    duplicated.save()
    return duplicated


def delete_project(base_dir: str | Path, project_id: str) -> None:
    """Remove a project folder and everything in it (records,
    media, packages): after this the id is gone from
    :func:`list_projects` and no file is left behind.

    The project must be closed first -- an open ``Project``
    holds the lifecycle promise that ``save()`` refuses after
    ``close()``, and on Windows a still-open project.db cannot
    be deleted (WinError 32). Connections in this module are
    transient and closed deterministically by every operation,
    so there is no handle for this function to close: closing
    is the caller's job (the shell refuses to delete the project
    it currently has open). A missing project is refused in
    plain words (``ProjectError``), never a raw filesystem
    error."""
    _check_project_id(project_id)
    root = Path(base_dir) / project_id
    if not root.is_dir():
        raise ProjectError(f"no such project: {project_id}")
    try:
        shutil.rmtree(root)
    except OSError as exc:
        raise ProjectError(
            f"project could not be deleted: {project_id} ({exc})"
        ) from None


def list_projects(base_dir: str | Path) -> list[str]:
    """Ids of projects present in a base directory."""
    base = Path(base_dir)
    if not base.is_dir():
        return []
    return sorted(
        p.name
        for p in base.iterdir()
        if p.is_dir() and (p / DB_NAME).exists() and (p / MANIFEST_NAME).exists()
    )
