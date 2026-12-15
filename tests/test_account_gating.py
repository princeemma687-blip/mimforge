"""Account gating: a signed-in account's drafts are not visible
while signed out (or to another account). Guest/legacy projects
(owner_email == "") stay visible signed in or out."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mimforge_v2.backend.models import Project
from mimforge_v2.backend.store import Store

A = "prince@example.com"
B = "other@example.com"


def _seed(store):
    a = Project(title="A draft", owner_email=A)
    b = Project(title="B draft", owner_email=B)
    guest = Project(title="Guest draft", owner_email="")
    legacy = Project(title="Legacy draft")
    for p in (a, b, guest, legacy):
        store.save(p)
    # Simulate a pre-ownership project file: strip the field.
    f = store.root / legacy.id / "project.json"
    data = json.loads(f.read_text())
    del data["owner_email"]
    f.write_text(json.dumps(data))
    return a, b, guest, legacy


def _titles(projects):
    return {p.title for p in projects}


def test_listing_filters_by_account(tmp_path):
    store = Store(root=tmp_path / "projects")
    _seed(store)
    assert _titles(store.list_projects(owner_email=A)) == {
        "A draft", "Guest draft", "Legacy draft"}
    assert _titles(store.list_projects(owner_email=B)) == {
        "B draft", "Guest draft", "Legacy draft"}
    # Signed out: only guest/legacy drafts — account drafts hidden.
    assert _titles(store.list_projects(owner_email="")) == {
        "Guest draft", "Legacy draft"}
    # Tooling default lists everything.
    assert _titles(store.list_projects()) == {
        "A draft", "B draft", "Guest draft", "Legacy draft"}


def test_visible_to_rules():
    stamped = Project(title="t", owner_email=A)
    guest = Project(title="t", owner_email="")
    assert Store.visible_to(stamped, A)
    assert not Store.visible_to(stamped, B)
    assert not Store.visible_to(stamped, "")
    assert Store.visible_to(guest, A)
    assert Store.visible_to(guest, "")


def test_legacy_project_loads_as_guest(tmp_path):
    store = Store(root=tmp_path / "projects")
    _, _, _, legacy = _seed(store)
    loaded = store.load(legacy.id)
    assert loaded.owner_email == ""


def test_owner_roundtrip(tmp_path):
    store = Store(root=tmp_path / "projects")
    p = Project(title="Mine", owner_email=A)
    store.save(p)
    assert store.load(p.id).owner_email == A
    assert Project.from_json(p.to_json()).owner_email == A
