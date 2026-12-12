"""Saved-projects list: same-titled copies must be told apart.

Walk finding (2026-11-29, E7240): the Projects list held eight saved
projects -- every practical created twice -- and identical titles
made the copies indistinguishable, so the copy holding the
teacher's demonstration could not be found. Each row now shows the
creation date and a demonstration marker, so the right copy is
visible without opening either.
"""

import json

import pytest
from PySide6.QtWidgets import QApplication

from mimforge.episodes import DemonstrationSet, Episode
from mimforge.projects import (
    create_project,
    open_project,
    project_summary,
)
from mimforge.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _make_project(store, project_id, title):
    project = create_project(store, project_id, title)
    project.close()
    return project


def test_manifest_stamps_created_and_preserves_it(tmp_path):
    """First save stamps created_at + updated_at; a later save moves
    updated_at but never rewrites created_at."""
    project = _make_project(tmp_path, "first", "Same title")
    manifest = json.loads(
        (tmp_path / "first" / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["created_at"]
    assert manifest["updated_at"]
    assert manifest["created_at"] <= manifest["updated_at"]

    reopened = open_project(tmp_path, "first")
    reopened.save()
    again = json.loads(
        (tmp_path / "first" / "manifest.json").read_text(encoding="utf-8")
    )
    assert again["created_at"] == manifest["created_at"]
    assert again["updated_at"] >= manifest["updated_at"]


def test_summary_without_demonstration(tmp_path):
    """A project with no recording imported: no marker, zero
    episodes, and a creation date is still shown."""
    _make_project(tmp_path, "plain", "Same title")
    summary = project_summary(tmp_path, "plain")
    assert summary.project_id == "plain"
    assert summary.title == "Same title"
    assert summary.created_at is not None
    assert summary.updated_at is not None
    assert summary.has_demonstration is False
    assert summary.episode_count == 0


def test_summary_marks_legacy_demonstration_record(tmp_path):
    """The pre-episode shape -- one demonstration record under id
    "current" -- counts as a demonstration with one episode."""
    project = _make_project(tmp_path, "with-demo", "Same title")
    project = open_project(tmp_path, "with-demo")
    project.put_record(
        "demonstration",
        "current",
        {"source_name": "clip.mp4", "tracker": "colour"},
    )
    project.save()
    summary = project_summary(tmp_path, "with-demo")
    assert summary.has_demonstration is True
    assert summary.episode_count == 1


def test_summary_counts_episodes_from_set(tmp_path):
    """An episode set counts its episodes, and the per-episode
    demonstration records are not double-counted."""
    _make_project(tmp_path, "plain", "Same title")
    project = open_project(tmp_path, "plain")
    episode_set = DemonstrationSet(
        episodes=[
            Episode(
                number=1,
                demonstration_id="episode-1",
                source_name="clip-a.mp4",
                tracker="colour",
                coverage=0.92,
            ),
            Episode(
                number=2,
                demonstration_id="episode-2",
                source_name="clip-b.mp4",
                tracker="click",
                coverage=0.88,
            ),
        ]
    )
    project.put_record("episodes", "set", episode_set.to_dict())
    project.put_record(
        "demonstration", "episode-1", {"source_name": "clip-a.mp4"}
    )
    project.put_record(
        "demonstration", "episode-2", {"source_name": "clip-b.mp4"}
    )
    project.save()
    summary = project_summary(tmp_path, "plain")
    assert summary.has_demonstration is True
    assert summary.episode_count == 2


def test_summary_legacy_project_without_stamps(tmp_path):
    """A project saved before the stamps existed (manifest with no
    created_at / updated_at) still lists: the date falls back to
    the folder time instead of crashing or showing nothing."""
    _make_project(tmp_path, "legacy", "Old project")
    manifest_path = tmp_path / "legacy" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["created_at"]
    del manifest["updated_at"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    summary = project_summary(tmp_path, "legacy")
    assert summary.created_at is not None
    assert summary.title == "Old project"


def test_summary_damaged_database_lists_without_crashing(tmp_path):
    """A project whose database is unreadable still lists -- the
    demonstration flags read False -- because the list must never
    break on a project the seal will refuse to open."""
    _make_project(tmp_path, "damaged", "Broken project")
    (tmp_path / "damaged" / "project.db").write_bytes(b"not a database")
    summary = project_summary(tmp_path, "damaged")
    assert summary.title == "Broken project"
    assert summary.has_demonstration is False
    assert summary.episode_count == 0


def test_same_title_copies_have_distinct_rows(app, tmp_path):
    """Two copies of one title: the list rows differ (folder id and
    creation stamp), and the demonstration marker separates the
    copy that holds the recording from the one that does not."""
    store = tmp_path / "projects"
    _make_project(store, "copy-one", "Same title")
    _make_project(store, "copy-two", "Same title")
    with_demo = open_project(store, "copy-two")
    with_demo.put_record(
        "demonstration",
        "current",
        {"source_name": "clip.mp4", "tracker": "click"},
    )
    with_demo.save()

    window = MainWindow(projects_dir=store)
    panel = window.projects_panel
    assert panel.project_list.count() == 2
    first = panel.project_list.item(0).text()
    second = panel.project_list.item(1).text()
    assert first != second
    assert "Same title" in first and "Same title" in second
    assert "copy-one" in first and "copy-two" in second
    assert "CREATED" in first and "CREATED" in second
    assert "DEMONSTRATION: NONE" in first
    assert "DEMONSTRATION: YES" in second
    assert "1 EPISODE" in second


def test_opening_second_row_opens_second_copy(app, tmp_path):
    """The open button follows the row the teacher picked, not the
    title: with two identical titles, row 2 opens the second
    copy."""
    from mimforge.templates import list_templates

    store = tmp_path / "projects"
    window = MainWindow(projects_dir=store)
    template_name = list_templates()[0]["name"]
    window.create_project(template_name, "Same title")
    window.create_project(template_name, "Same title")
    saved = window.saved_projects()
    assert len(saved) == 2
    assert saved[0].project_id != saved[1].project_id
    panel = window.projects_panel
    panel.project_list.setCurrentRow(1)
    panel.open_button.click()
    assert window.current_project is not None
    assert window.current_project.project_id == saved[1].project_id


# ------------------------------------------- function sweep D2 (2026-12-11)


def test_copy_button_duplicates_the_selected_project(app, tmp_path):
    """D2: COPY on a picked row duplicates the project under
    <id>-copy with the same title and content, picks the new row
    in the list, and says so on the status line."""
    from mimforge.projects import list_projects, open_project

    store = tmp_path / "projects"
    source = create_project(store, "orig", "Same title")
    source.put_record("practical", "p1", {"title": "First practical"})
    source.save()
    source.close()
    window = MainWindow(projects_dir=store)
    panel = window.projects_panel
    assert panel.project_list.count() == 1

    panel.project_list.setCurrentRow(0)
    panel.copy_button.click()

    assert panel.project_list.count() == 2
    assert list_projects(store) == ["orig", "orig-copy"]
    assert "COPIED" in panel.status_label.text()
    assert "orig-copy" in panel.status_label.text()
    assert panel.project_list.currentRow() == 1
    copied = open_project(store, "orig-copy")
    assert copied.title == "Same title"
    assert copied.get_record("practical", "p1") == {
        "title": "First practical"
    }
    assert copied.verify() is True


def test_copy_button_repeats_with_a_numbered_id(app, tmp_path):
    """D2: copying twice does not collide -- the second copy takes
    <id>-copy-2."""
    from mimforge.projects import list_projects

    store = tmp_path / "projects"
    _make_project(store, "orig", "Same title")
    window = MainWindow(projects_dir=store)
    panel = window.projects_panel
    panel.project_list.setCurrentRow(0)
    panel.copy_button.click()
    panel.project_list.setCurrentRow(0)
    panel.copy_button.click()
    assert list_projects(store) == ["orig", "orig-copy", "orig-copy-2"]


def test_delete_button_removes_the_selected_project(app, tmp_path):
    """D2: DELETE on a picked row removes the folder and every
    file in it, drops it from the list, and says so on the status
    line; the other project is untouched."""
    from mimforge.projects import list_projects

    store = tmp_path / "projects"
    _make_project(store, "gone", "Delete me")
    _make_project(store, "keep", "Keep me")
    window = MainWindow(projects_dir=store)
    panel = window.projects_panel
    assert panel.project_list.count() == 2

    panel.project_list.setCurrentRow(0)
    panel.delete_button.click()

    assert panel.project_list.count() == 1
    assert list_projects(store) == ["keep"]
    assert not (store / "gone").exists()
    assert (store / "keep").exists()
    assert "DELETED" in panel.status_label.text()


def test_copy_and_delete_buttons_need_a_selection(app, tmp_path):
    """D2: COPY / DELETE with no row picked refuse in plain words
    instead of acting on the wrong project."""
    store = tmp_path / "projects"
    _make_project(store, "only", "Only project")
    window = MainWindow(projects_dir=store)
    panel = window.projects_panel
    assert panel.project_list.currentRow() == -1

    panel.copy_button.click()
    assert "CHOOSE A SAVED PROJECT" in panel.status_label.text()
    panel.delete_button.click()
    assert "CHOOSE A SAVED PROJECT" in panel.status_label.text()
    assert (store / "only").exists()


def test_delete_button_refuses_the_open_project(app, tmp_path):
    """D2: the project currently open cannot be deleted from the
    panel -- the shell refuses in plain words and the folder
    stays, so the open project is never pulled out from under
    the window."""
    from mimforge.templates import list_templates

    store = tmp_path / "projects"
    window = MainWindow(projects_dir=store)
    template_name = list_templates()[0]["name"]
    window.create_project(template_name, "Open project")
    window.create_project(template_name, "Other project")
    saved = window.saved_projects()
    panel = window.projects_panel
    panel.project_list.setCurrentRow(0)
    panel.open_button.click()
    assert window.current_project is not None
    assert window.current_project.project_id == saved[0].project_id

    panel.project_list.setCurrentRow(0)
    panel.delete_button.click()

    assert "IS OPEN" in panel.status_label.text()
    assert (store / saved[0].project_id).exists()
    assert panel.project_list.count() == 2
