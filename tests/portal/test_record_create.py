"""Creating a project or task from the canvas: the plus button and "Add card"."""
from chassis.markdown import read_record

from .helpers import git
from .test_write_guard import editor_config, writer  # noqa: F401  (pytest fixtures)


def create(writer, **fields):
    return writer.post("/api/records", json=fields)


def test_plus_on_a_project_adds_a_task_with_the_parent_filled_in(writer, editor_config):
    root = editor_config.root
    before = git(root, "rev-parse", "HEAD")
    response = create(writer, type="task", title="Order cameras", parent="initiative-d2c-launch")
    assert response.status_code == 201, response.text
    created = response.json()["record"]
    assert created == {"id": "task-order-cameras", "version": 1}
    record = read_record(root / "records/tasks/task-order-cameras.md").record
    assert (record.venture, record.parent, record.status) == ("venture-acme", "initiative-d2c-launch", "planned")
    assert record.next_step  # Saved without asking the user for a step.
    assert git(root, "rev-list", "--count", f"{before}..HEAD") == "1"
    assert git(root, "log", "-1", "--format=%an") == "canvas-editor"
    tasks = writer.get("/api/initiatives/initiative-d2c-launch").json()["tasks"]
    assert "task-order-cameras" in [t["id"] for t in tasks]


def test_sub_project_and_sub_task(writer):
    sub = create(writer, type="initiative", title="Security cameras", parent="initiative-d2c-launch")
    assert sub.status_code == 201, sub.text
    step = create(writer, type="task", title="Research camera options", parent="task-launch-offer",
                  next_step="Compare three models")
    assert step.status_code == 201, step.text
    detail = writer.get("/api/initiatives/initiative-d2c-launch").json()
    assert [r["id"] for r in detail["initiatives"]] == ["initiative-security-cameras"]
    assert {"id": "task-research-camera-options", "parent": "task-launch-offer"}.items() <= next(
        t for t in detail["tasks"] if t["id"] == "task-research-camera-options").items()


def test_same_title_twice_gets_a_new_id(writer):
    first = create(writer, type="task", title="Order cameras", parent="initiative-d2c-launch")
    second = create(writer, type="task", title="Order cameras", parent="initiative-d2c-launch")
    assert first.json()["record"]["id"] == "task-order-cameras"
    assert second.json()["record"]["id"] == "task-order-cameras-2"


def test_wrong_kind_of_parent_is_refused_with_a_reason(writer):
    response = create(writer, type="task", title="Loose task", parent="venture-acme")
    assert response.status_code == 400
    assert "parent must be an initiative or a task" in response.json()["error"]["message"]


def test_missing_or_hidden_parent_looks_the_same(writer):
    hidden = create(writer, type="task", title="Peek", parent="task-launch-budget")
    missing = create(writer, type="task", title="Peek", parent="task-missing")
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


def test_bad_requests_are_refused(writer):
    assert create(writer, type="venture", title="New venture", parent="venture-acme").status_code == 400
    assert create(writer, type="task", title="   ", parent="initiative-d2c-launch").status_code == 400
    assert create(writer, type="task", title="Extra", parent="initiative-d2c-launch",
                  version=7).status_code == 400


def test_create_needs_the_browser_write_headers(writer):
    response = writer.post("/api/records", json={"type": "task", "title": "x", "parent": "initiative-d2c-launch"},
                           headers={"X-Chassis-CSRF": "wrong"})
    assert response.status_code == 403


def test_undo_list_still_loads_after_a_create(writer):
    patched = writer.patch("/api/records/task-launch-offer",
                           json={"changes": {"title": "Edited before a create"}, "expected_version": 1})
    assert patched.status_code == 200
    assert create(writer, type="task", title="Order cameras", parent="initiative-d2c-launch").status_code == 201
    undo = writer.get("/api/undo")
    assert undo.status_code == 200
    # A create is not undone by Undo (it has no earlier version); earlier edits stay undoable.
    assert [e["id"] for e in undo.json()["entries"]] == ["task-launch-offer"]
