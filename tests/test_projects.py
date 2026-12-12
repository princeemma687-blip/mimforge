"""Phase 1, test T1.1: create -> save -> reopen keeps identical hashes."""

import pytest

from mimforge.projects import (
    IntegrityError,
    create_project,
    list_projects,
    open_project,
)


def test_create_save_reopen_round_trip_keeps_identical_hash(tmp_path):
    project = create_project(tmp_path, "demo-project", "Demo Project")
    project.put_record("practical", "p1", {"title": "First practical", "subject": "Physics"})
    project.put_record("step", "s1", {"order": 1, "title": "Set up the apparatus"})
    digest = project.add_media("clip.bin", b"fake-video-bytes")
    assert digest
    hash_before = project.save()

    reopened = open_project(tmp_path, "demo-project")
    assert reopened.title == "Demo Project"
    assert reopened.get_record("practical", "p1")["title"] == "First practical"
    assert reopened.read_media("clip.bin") == b"fake-video-bytes"
    hash_after_reopen = reopened.save()
    assert hash_after_reopen == hash_before

    reopened_again = open_project(tmp_path, "demo-project")
    assert reopened_again.content_hash() == hash_before


def test_tampered_database_fails_open(tmp_path):
    project = create_project(tmp_path, "tamper-demo", "Tamper Demo")
    project.put_record("practical", "p1", {"title": "Original"})
    project.save()
    # Corrupt the stored record behind the app's back.
    db = tmp_path / "tamper-demo" / "project.db"
    raw = db.read_bytes().replace(b"Original", b"Modified")
    db.write_bytes(raw)
    with pytest.raises(IntegrityError):
        open_project(tmp_path, "tamper-demo")


def test_create_duplicate_and_list(tmp_path):
    create_project(tmp_path, "a-proj", "A")
    with pytest.raises(Exception):
        create_project(tmp_path, "a-proj", "A again")
    assert list_projects(tmp_path) == ["a-proj"]


# ------------------------------------------- full spec audit (2026-11-26)


def test_media_file_edited_outside_the_app_is_detected(tmp_path):
    """The manifest seals media hashes; open_project must re-hash
    the files themselves -- editing one outside the app is
    tampering, exactly like editing a record."""
    project = create_project(tmp_path, "demo-project", "Demo")
    project.add_media("clip.bin", b"original-bytes")
    project.save()
    target = tmp_path / "demo-project" / "media" / "clip.bin"
    target.write_bytes(b"tampered-bytes!")
    with pytest.raises(IntegrityError):
        open_project(tmp_path, "demo-project")


def test_media_file_deleted_is_detected(tmp_path):
    project = create_project(tmp_path, "demo-project", "Demo")
    project.add_media("clip.bin", b"original-bytes")
    project.save()
    (tmp_path / "demo-project" / "media" / "clip.bin").unlink()
    with pytest.raises(IntegrityError):
        open_project(tmp_path, "demo-project")


def test_add_media_file_streams_and_seals(tmp_path):
    """The streaming copy a demonstration video takes: bytes land
    identical, the returned digest is the real SHA-256, and the
    sealed project reopens clean."""
    import hashlib

    source = tmp_path / "recording.bin"
    source.write_bytes(b"frame-data" * 300_000)
    project = create_project(tmp_path, "demo-project", "Demo")
    digest = project.add_media_file("recording.bin", source)
    assert digest == hashlib.sha256(source.read_bytes()).hexdigest()
    project.save()
    reopened = open_project(tmp_path, "demo-project")
    assert reopened.read_media("recording.bin") == source.read_bytes()


def test_damaged_database_is_a_plain_project_error(tmp_path):
    """A corrupt project.db must surface as ProjectError (which the
    shell turns into a plain refusal), never as a raw sqlite
    exception escaping through a click handler."""
    from mimforge.projects import ProjectError

    project = create_project(tmp_path, "demo-project", "Demo")
    project.put_record("note", "n1", {"text": "x"})
    project.save()
    (tmp_path / "demo-project" / "project.db").write_bytes(
        b"this is not a sqlite database at all"
    )
    with pytest.raises(ProjectError):
        open_project(tmp_path, "demo-project")


def test_missing_manifest_is_a_plain_project_error(tmp_path):
    from mimforge.projects import ProjectError

    project = create_project(tmp_path, "demo-project", "Demo")
    project.save()
    (tmp_path / "demo-project" / "manifest.json").unlink()
    with pytest.raises(ProjectError):
        open_project(tmp_path, "demo-project")


def test_title_edited_in_the_database_breaks_the_seal(tmp_path):
    """The seal covers the title too: editing it directly in
    SQLite (bypassing the app) is detected on open."""
    import sqlite3

    from mimforge.projects import ProjectError

    project = create_project(tmp_path, "demo-project", "Honest Title")
    project.save()
    db_path = tmp_path / "demo-project" / "project.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE meta SET value = 'Forged Title' WHERE key = 'title'"
        )
        conn.commit()
    with pytest.raises(IntegrityError):
        open_project(tmp_path, "demo-project")
    assert ProjectError  # IntegrityError is a ProjectError


def test_verify_answers_false_for_a_corrupt_manifest(tmp_path):
    project = create_project(tmp_path, "demo-project", "Demo")
    project.save()
    (tmp_path / "demo-project" / "manifest.json").write_text(
        "{ not json", encoding="utf-8"
    )
    assert project.verify() is False


def test_path_traversal_is_refused(tmp_path):
    from mimforge.projects import ProjectError

    with pytest.raises(ProjectError):
        create_project(tmp_path, "../outside", "Nope")
    assert not (tmp_path.parent / "outside").exists()
    project = create_project(tmp_path, "demo-project", "Demo")
    with pytest.raises(ProjectError):
        project.add_media("../escape.bin", b"x")
    with pytest.raises(ProjectError):
        project.read_media("../project.db")
    with pytest.raises(ProjectError):
        open_project(tmp_path, "../outside")


def test_deleting_a_kinds_last_record_keeps_the_seal(tmp_path):
    """Regression (found by the import-status scoping work,
    2026-11-30): deleting the only record of a kind left an empty
    bucket in memory, the manifest hash covered it, the database
    round trip dropped it, and the project could never be opened
    again (IntegrityError on a project the app itself had just
    saved). Deleting the last record of a kind must keep the
    project openable, with the record gone and the rest intact."""
    project = create_project(tmp_path, "demo-project", "Demo")
    project.put_record("episodes", "set", {"version": 1, "episodes": []})
    project.put_record("draft", "current", {"steps": []})
    project.save()

    stored = open_project(tmp_path, "demo-project")
    assert stored.delete_record("episodes", "set") is True
    assert stored.delete_record("episodes", "set") is False
    assert "episodes" not in stored.records
    stored.save()

    reopened = open_project(tmp_path, "demo-project")
    assert reopened.get_record("episodes", "set") is None
    assert reopened.get_record("draft", "current") == {"steps": []}
    assert reopened.verify() is True
    assert reopened.save() == reopened.content_hash()


def test_content_hash_ignores_empty_record_buckets(tmp_path):
    """The seal must not depend on empty buckets: a project whose
    in-memory records hold one (however it got there) hashes
    exactly like the same project after the database round trip
    that drops it."""
    project = create_project(tmp_path, "demo-project", "Demo")
    project.put_record("draft", "current", {"steps": []})
    project.save()
    before = project.content_hash()
    project.records["episodes"] = {}
    assert project.content_hash() == before
    project.save()
    reopened = open_project(tmp_path, "demo-project")
    assert reopened.content_hash() == before


# ------------------------------------------- function sweep D2/D3 (2026-12-11)


def test_copy_project_duplicates_content_with_new_identity(tmp_path):
    """D2: a copy carries identical content (records, media,
    packages) under a fresh identity -- new id, new manifest,
    new content hash, new database seal -- and reopens cleanly
    under its own seal; the source is untouched."""
    import json

    from mimforge.projects import copy_project

    source = create_project(tmp_path, "orig", "Same title")
    source.put_record("practical", "p1", {"title": "First practical"})
    source.put_record("draft", "current", {"steps": [1, 2, 3]})
    source.add_media("clip.bin", b"fake-video-bytes")
    (tmp_path / "orig" / "packages").mkdir(exist_ok=True)
    (tmp_path / "orig" / "packages" / "notes.txt").write_text(
        "handout", encoding="utf-8"
    )
    source.save()
    source_manifest = json.loads(
        (tmp_path / "orig" / "manifest.json").read_text(encoding="utf-8")
    )

    duplicated = copy_project(tmp_path, "orig", "orig-copy")

    assert duplicated.project_id == "orig-copy"
    assert duplicated.title == "Same title"
    assert list_projects(tmp_path) == ["orig", "orig-copy"]
    assert duplicated.get_record("practical", "p1") == {
        "title": "First practical"
    }
    assert duplicated.get_record("draft", "current") == {"steps": [1, 2, 3]}
    assert duplicated.read_media("clip.bin") == b"fake-video-bytes"
    assert (tmp_path / "orig-copy" / "packages" / "notes.txt").read_text(
        encoding="utf-8"
    ) == "handout"
    copy_manifest = json.loads(
        (tmp_path / "orig-copy" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert copy_manifest["project_id"] == "orig-copy"
    assert copy_manifest["content_hash"] != source_manifest["content_hash"]
    assert copy_manifest["db_sha256"] != source_manifest["db_sha256"]
    # The copy reopens cleanly, and its seal still holds after a
    # save -> reopen round trip.
    reopened = open_project(tmp_path, "orig-copy")
    assert reopened.verify() is True
    assert reopened.save() == reopened.content_hash()
    assert open_project(tmp_path, "orig-copy").content_hash() == (
        reopened.content_hash()
    )
    # The source is untouched: same hash, still opens.
    assert open_project(tmp_path, "orig").content_hash() == (
        source.content_hash()
    )


def test_copy_project_refuses_missing_existing_and_unsafe_ids(tmp_path):
    """D2: copying a missing project, copying onto an existing id,
    copying onto the source's own id, or copying a project whose
    seal is broken are all plain refusals -- never a partial
    folder left behind."""
    from mimforge.projects import IntegrityError, ProjectError, copy_project

    create_project(tmp_path, "orig", "Original")
    with pytest.raises(ProjectError):
        copy_project(tmp_path, "ghost", "ghost-copy")
    with pytest.raises(ProjectError):
        copy_project(tmp_path, "orig", "orig")
    create_project(tmp_path, "taken", "Taken")
    with pytest.raises(ProjectError):
        copy_project(tmp_path, "orig", "taken")
    assert not (tmp_path / "ghost-copy").exists()
    with pytest.raises(ProjectError):
        copy_project(tmp_path, "../outside", "safe-copy")
    assert not (tmp_path.parent / "outside").exists()

    tampered = create_project(tmp_path, "tampered", "Tampered")
    tampered.put_record("practical", "p1", {"title": "Original"})
    tampered.save()
    db = tmp_path / "tampered" / "project.db"
    db.write_bytes(db.read_bytes().replace(b"Original", b"Modified"))
    with pytest.raises(IntegrityError):
        copy_project(tmp_path, "tampered", "tampered-copy")
    assert not (tmp_path / "tampered-copy").exists()


def test_delete_project_removes_folder_and_list_entry(tmp_path):
    """D2: delete removes the folder and every file in it (records,
    media, packages) and the id leaves the list; the other
    projects are untouched."""
    from mimforge.projects import delete_project

    keep = create_project(tmp_path, "keep", "Keep me")
    keep.put_record("note", "n1", {"text": "x"})
    keep.save()
    gone = create_project(tmp_path, "gone", "Delete me")
    gone.add_media("clip.bin", b"fake-video-bytes")
    (tmp_path / "gone" / "packages").mkdir(exist_ok=True)
    (tmp_path / "gone" / "packages" / "notes.txt").write_text(
        "handout", encoding="utf-8"
    )
    gone.save()
    assert list_projects(tmp_path) == ["gone", "keep"]

    delete_project(tmp_path, "gone")

    assert list_projects(tmp_path) == ["keep"]
    assert not (tmp_path / "gone").exists()
    assert open_project(tmp_path, "keep").title == "Keep me"


def test_delete_project_missing_is_a_plain_refusal(tmp_path):
    """D2: deleting a project that is not there -- or deleting
    the same project twice -- is a plain ProjectError, never a
    raw filesystem error or a crash."""
    from mimforge.projects import ProjectError, delete_project

    create_project(tmp_path, "once", "Once")
    delete_project(tmp_path, "once")
    with pytest.raises(ProjectError):
        delete_project(tmp_path, "once")
    with pytest.raises(ProjectError):
        delete_project(tmp_path, "never-existed")
    with pytest.raises(ProjectError):
        delete_project(tmp_path, "../outside")


def test_trailing_garbage_appended_to_database_breaks_the_seal(tmp_path):
    """D3: SQLite tolerates trailing garbage in project.db, so the
    logical seal alone cannot see it -- the database-bytes seal
    must: appending garbage refuses the open, and verify() answers
    False, while the logical content is untouched."""
    from mimforge.projects import IntegrityError

    project = create_project(tmp_path, "demo-project", "Demo")
    project.put_record("practical", "p1", {"title": "Original"})
    project.save()
    db_path = tmp_path / "demo-project" / "project.db"
    with db_path.open("ab") as handle:
        handle.write(b"\x00garbage-bytes-that-sqlite-ignores")
    assert project.verify() is False
    with pytest.raises(IntegrityError):
        open_project(tmp_path, "demo-project")


def test_project_saved_before_the_database_seal_still_opens(tmp_path):
    """D3: backwards compatibility -- a manifest with no db_sha256
    (a project saved before the database seal existed) still
    opens and verifies on the logical seal alone; its next save
    seals the database bytes too."""
    import json

    project = create_project(tmp_path, "legacy", "Legacy")
    project.put_record("practical", "p1", {"title": "Original"})
    project.save()
    manifest_path = tmp_path / "legacy" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["db_sha256"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    reopened = open_project(tmp_path, "legacy")
    assert reopened.verify() is True
    reopened.save()
    resealed = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert resealed["db_sha256"]
    assert open_project(tmp_path, "legacy").verify() is True
