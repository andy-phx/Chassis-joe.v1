"""An explicit "*" grant covers every venture, including ones created later."""
import pytest

from chassis.errors import AuthorizationError
from chassis.policy import Policy, can_read_record, require_grant, visible_records


def policy(**agents):
    return Policy.model_validate({"version": 1, "agents": agents})


def row(venture, kind="task", sensitivity="normal", identifier=None, parent=None):
    return {"id": identifier or f"{kind}-{venture}", "type": kind, "venture": venture, "parent": parent,
            "sensitivity": sensitivity, "depends_on": []}


ALL = {"*": {"venture": "write", "initiative": "write", "task": "write"}}


def test_star_grants_reach_a_venture_nobody_listed():
    rules = policy(editor={"ventures": ALL})
    assert can_read_record(row("venture-brand-new"), rules, "editor")
    require_grant(rules, "editor", "venture-brand-new", "venture")


def test_a_named_venture_entry_overrides_the_star():
    rules = policy(editor={"ventures": ALL | {"venture-acme": {"task": "read"}}})
    assert can_read_record(row("venture-acme"), rules, "editor")
    with pytest.raises(AuthorizationError):
        require_grant(rules, "editor", "venture-acme", "task")
    with pytest.raises(AuthorizationError):
        require_grant(rules, "editor", "venture-acme", "initiative")


def test_star_does_not_lift_clearance():
    rules = policy(editor={"ventures": ALL})
    assert not can_read_record(row("venture-acme", sensitivity="restricted"), rules, "editor")


def test_star_read_only_cannot_write():
    rules = policy(viewer={"ventures": {"*": {"venture": "read", "task": "read"}}})
    with pytest.raises(AuthorizationError):
        require_grant(rules, "viewer", "venture-acme", "task")
    venture = row("venture-acme", kind="venture", identifier="venture-acme")
    task = row("venture-acme", parent="venture-acme")
    assert [r["id"] for r in visible_records([venture, task], rules, "viewer")] == ["venture-acme", "task-venture-acme"]


def test_other_wildcards_are_not_accepted():
    with pytest.raises(ValueError):
        policy(editor={"ventures": {"venture-*": {"task": "write"}}})
