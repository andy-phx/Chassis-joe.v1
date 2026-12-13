"""Validate source-record relationships, independent of any renderer."""

from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter

from chassis.markdown import ParsedRecord, RecordFileError


# Projects (initiatives) can sit under a venture or another project.
# Tasks can sit under a project or another task. Agents stay directly under a venture.
ALLOWED_PARENTS = {"initiative": ("venture", "initiative"), "task": ("initiative", "task"),
                   "agent": ("venture",)}


def allowed_text(kinds):
    names = [("an " if kind[0] in "aeiou" else "a ") + kind for kind in kinds]
    return " or ".join(names)


def fail(item: ParsedRecord, message: str):
    raise RecordFileError(f"{item.path.as_posix()}: {message}")


def validate_graph(items: Iterable[ParsedRecord]) -> dict[str, ParsedRecord]:
    by_id = {}
    for item in items:
        identifier = item.record.id
        if identifier in by_id:
            fail(item, f"duplicate ID {identifier}; also in {by_id[identifier].path}")
        by_id[identifier] = item

    for item in by_id.values():
        record = item.record
        if record.type == "venture":
            if record.venture != record.id or record.parent is not None:
                fail(item, "venture must reference itself and have parent: null")
        else:
            venture = by_id.get(record.venture)
            if venture is None or venture.record.type != "venture":
                fail(item, f"venture {record.venture!r} must reference an existing venture")
            parent = by_id.get(record.parent)
            if parent is None:
                fail(item, f"parent {record.parent!r} does not exist")
            allowed = ALLOWED_PARENTS[record.type]
            if parent.record.type not in allowed:
                fail(item, f"parent must be {allowed_text(allowed)}: {record.parent}")
            if parent.record.venture != record.venture:
                fail(item, f"parent {record.parent} belongs to a different venture")
            seen, ancestor = {record.id}, parent.record
            while ancestor.type != "venture":
                if ancestor.id in seen:
                    fail(item, f"parent loop through {ancestor.id}")
                seen.add(ancestor.id)
                ancestor = by_id[ancestor.parent].record if ancestor.parent in by_id else None
                if ancestor is None:
                    break
        for dependency in record.depends_on:
            if dependency == record.id:
                fail(item, "a record cannot depend on itself")
            if dependency not in by_id:
                fail(item, "invalid dependency")
            if record.type == "task" and by_id[dependency].record.type != "task":
                fail(item, f"dependency {dependency} must be a task")

    dependencies = {key: item.record.depends_on for key, item in by_id.items()}
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as exc:
        cycle = exc.args[1]
        fail(by_id[cycle[0]], f"dependency cycle: {' -> '.join(cycle)}")
    return by_id
