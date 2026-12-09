"""Frontend Mermaid: ``classDiagram`` dan ``stateDiagram-v2``.

Format ini adalah pasangan dari exporter Mermaid di ``diagram.py`` dan
``state_diagram.py`` sehingga hasil visualisasi dapat dibaca kembali menjadi IR.
"""

from __future__ import annotations

import re

from ...diagnostics import Diagnostics
from ...ir.model import (
    AttributeDef,
    ClassDef,
    DataType,
    EnumType,
    EventDef,
    Model,
    Operation,
    Parameter,
    State,
    StateMachine,
    Statement,
    Transition,
)
from ..plantuml.parser import (
    _clean_name,
    _parse_association_line,
    _parse_generalization_line,
)

_CLASS_START_RE = re.compile(
    r"^\s*class\s+(?P<name>\"[^\"]+\"|[\w.$~-]+)\s*(?P<rest>.*)$", re.IGNORECASE
)
_STATE_RE = re.compile(
    r"^\s*state\s+(?P<name>\"[^\"]+\"|[\w.$~-]+)"
    r"(?:\s+as\s+(?P<alias>[\w.$~-]+))?\s*$",
    re.IGNORECASE,
)
_TRANSITION_RE = re.compile(
    r"^\s*(?P<source>\[\*\]|\"[^\"]+\"|[\w.$~-]+)\s*-->\s*"
    r"(?P<target>\[\*\]|\"[^\"]+\"|[\w.$~-]+)\s*"
    r"(?::\s*(?P<label>.*))?$"
)


def _unquote(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1]
    return text


def _lines(text: str) -> tuple[list[str], str]:
    lines: list[str] = []
    title = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("%%"):
            content = line[2:].strip()
            if content.lower().startswith("title"):
                title = content.split("title", 1)[1].strip()
            elif (
                content
                and not title
                and re.fullmatch(r"[\w.$~-]+(\.[\w.$~-]+)?", content)
            ):
                # Exporter state diagram menulis judul sebagai `%% Class.machine`;
                # komentar bebas lain tetap diabaikan.
                title = content
            continue
        if re.match(r"^(classDiagram|stateDiagram(?:-v2)?|direction\s+|accTitle|accDescr)\b", line, re.IGNORECASE):
            continue
        lines.append(line)
    return lines, title


def _stereotype_of(line: str) -> str:
    text = re.sub(r"^[+\-#~]\s*", "", line.strip())
    match = re.match(r"^(?:<<|«)\s*([^>»]+?)\s*(?:>>|»)", text)
    return match.group(1).strip().lower() if match else ""


def _parse_member(line: str) -> tuple[str, object] | None:
    text = re.sub(r"^[+\-#~]\s*", "", line.strip())
    text = re.sub(r"^\{[^}]+\}\s*", "", text).strip()
    if not text or text.startswith("<<") or text.startswith("«"):
        return None
    if "(" in text:
        name_part, rest = text.split("(", 1)
        if ")" in rest:
            params_text, tail = rest.split(")", 1)
        else:
            params_text, tail = rest, ""
        params: list[Parameter] = []
        for part in params_text.split(","):
            part = part.strip()
            if not part:
                continue
            if ":" in part:
                param_name, param_type = part.split(":", 1)
                params.append(Parameter(param_name.strip(), param_type.strip() or "any"))
            else:
                params.append(Parameter(part))
        return_type = "void"
        tail = tail.strip()
        if tail:
            return_type = tail.split(" ", 1)[0].strip() or "void"
        return "operation", Operation(
            name=name_part.strip() or "operation",
            params=params,
            return_type=return_type,
        )
    # Mermaid: `+string name` (tipe dulu) atau `+name : string`.
    if " : " in text:
        name, type_name = text.split(" : ", 1)
        return "attribute", AttributeDef(name=name.strip(), type=type_name.strip() or "any")
    parts = text.split()
    if len(parts) >= 2:
        return "attribute", AttributeDef(name=parts[-1], type=" ".join(parts[:-1]))
    return "attribute", AttributeDef(name=text, type="any")


def _parse_class_diagram(
    lines: list[str], title: str, diagnostics: Diagnostics, source: str
) -> Model:
    model = Model(name=title or "MermaidModel", source_type="Mermaid Class Diagram")
    classes: dict[str, ClassDef] = {}
    enums: dict[str, EnumType] = {}
    datatypes: list[DataType] = []
    remaining: list[str] = []

    index = 0
    while index < len(lines):
        line = lines[index]
        match = _CLASS_START_RE.match(line)
        if not match:
            remaining.append(line)
            index += 1
            continue
        name = _clean_name(match.group("name"))
        rest = match.group("rest") or ""
        body: list[str] = []
        if "{" in rest:
            content = rest.split("{", 1)[1]
            if "}" in content:
                body.append(content.split("}", 1)[0])
            else:
                if content.strip():
                    body.append(content)
                index += 1
                while index < len(lines):
                    current = lines[index]
                    if "}" in current:
                        before = current.split("}", 1)[0]
                        if before.strip():
                            body.append(before)
                        break
                    body.append(current)
                    index += 1
        index += 1

        class_def = ClassDef(name=name)
        stereotypes = {_stereotype_of(item) for item in body}
        stereotypes.discard("")
        if "datatype" in stereotypes:
            datatypes.append(DataType(name=name, base="any"))
            continue
        is_enum = "enumeration" in stereotypes
        if is_enum:
            literals: list[str] = []
            for item in body:
                stripped = re.sub(r"^[+\-#~]\s*", "", item.strip())
                if (
                    not stripped
                    or stripped.startswith("<<")
                    or stripped.startswith("«")
                    or "enumeration" in stripped.lower()
                ):
                    continue
                literal = re.split(r"\s*[=:]\s*", stripped, maxsplit=1)[0].strip()
                if literal and literal not in literals:
                    literals.append(literal)
            enums[name] = EnumType(name=name, literals=literals)
        else:
            for item in body:
                parsed = _parse_member(item)
                if parsed is None:
                    continue
                kind, value = parsed
                if kind == "operation":
                    class_def.operations.append(value)  # type: ignore[arg-type]
                else:
                    class_def.attributes.append(value)  # type: ignore[arg-type]
            classes[name] = class_def

    for line in remaining:
        generalization = _parse_generalization_line(line, classes)
        if generalization is not None:
            child, parent = generalization
            if child not in classes:
                classes[child] = ClassDef(name=child)
            if parent not in classes:
                classes[parent] = ClassDef(name=parent)
            classes[child].base = parent

    used_names: set[str] = set()
    for line in remaining:
        association = _parse_association_line(line, classes, used_names)
        if association is not None:
            model.associations.append(association)

    model.classes.extend(classes.values())
    model.enums.extend(enums.values())
    model.datatypes.extend(datatypes)
    return model


def _parse_state_diagram(
    lines: list[str], title: str, diagnostics: Diagnostics, source: str
) -> Model:
    base_name, _, machine_name = (title or "StateMachine").partition(".")
    class_name = base_name.strip() or "StateMachine"
    machine = StateMachine(name=machine_name.strip() or "lifecycle")
    states: dict[str, State] = {}
    aliases: dict[str, str] = {}
    transitions_raw: list[tuple[str, str, str]] = []
    initial_targets: set[str] = set()
    final_targets: set[str] = set()

    def ensure_state(name: str) -> State:
        if name not in states:
            states[name] = State(name=name)
        return states[name]

    for line in lines:
        state_match = _STATE_RE.match(line)
        if state_match:
            name = _unquote(state_match.group("name"))
            alias = _unquote(state_match.group("alias") or name)
            aliases[alias] = name
            aliases[name] = name
            ensure_state(name)
            continue

        note_match = re.match(
            r"^note\s+(?:right|left|over)\s+of\s+([\w.$~-]+)\s*:\s*(.*)$",
            line,
            re.IGNORECASE,
        )
        if note_match:
            alias = note_match.group(1)
            text = note_match.group(2).strip()
            name = aliases.get(alias, alias)
            state = ensure_state(name)
            if re.match(r"^entry\s*[/:]", text, re.IGNORECASE):
                state.entry.append(_parse_action(text))
            elif re.match(r"^exit\s*[/:]", text, re.IGNORECASE):
                state.exit.append(_parse_action(text))
            continue

        transition = _TRANSITION_RE.match(line)
        if transition:
            source_name = _unquote(transition.group("source"))
            target_name = _unquote(transition.group("target"))
            label = (transition.group("label") or "").strip()
            if source_name == "[*]":
                if target_name != "[*]":
                    initial_targets.add(aliases.get(target_name, target_name))
            elif target_name == "[*]":
                final_targets.add(aliases.get(source_name, source_name))
            else:
                transitions_raw.append(
                    (
                        aliases.get(source_name, source_name),
                        aliases.get(target_name, target_name),
                        label,
                    )
                )
            continue

    for name in initial_targets:
        ensure_state(name).initial = True
    for name in final_targets:
        ensure_state(name).final = True

    events: dict[str, EventDef] = {}
    outgoing: set[str] = set()
    for source_name, target_name, label in transitions_raw:
        ensure_state(source_name)
        ensure_state(target_name)
        outgoing.add(source_name)
        event_name = ""
        guard = ""
        action_text = ""
        if label:
            label, _, action_text = label.partition("/")
            label = label.strip()
            if "[" in label:
                event_name = label.split("[", 1)[0].strip()
                guard = label.split("[", 1)[1].split("]", 1)[0].strip()
            else:
                event_name = label.strip()
        if not event_name:
            event_name = f"event_{len(machine.transitions) + 1}"
        if event_name not in events:
            events[event_name] = EventDef(name=event_name)
        body: list[Statement] = []
        if action_text.strip():
            body.append(_parse_action(action_text.strip()))
        machine.transitions.append(
            Transition(
                source=source_name,
                target=target_name,
                event=event_name,
                guard=guard,
                body=body,
            )
        )

    for name in list(final_targets):
        if name in outgoing:
            states[name].final = False

    machine.states.extend(states.values())
    machine.events.extend(events.values())
    return Model(
        name=class_name,
        classes=[ClassDef(name=class_name, state_machines=[machine])],
        source_type="Mermaid State Diagram",
    )


def _parse_action(text: str) -> Statement:
    value = re.sub(r"^(entry|exit)\s*[:/]\s*", "", text.strip(), flags=re.IGNORECASE)
    if value.lower().startswith("log") and "(" in value and value.endswith(")"):
        return Statement(kind="log", expression=value[value.find("(") + 1 : -1])
    return Statement(kind="expr", expression=value)


def parse_mermaid(
    text: str, diagnostics: Diagnostics | None = None, source: str = "<mermaid>"
) -> Model:
    diagnostics = diagnostics or Diagnostics()
    lines, title = _lines(text)
    if re.search(r"^\s*stateDiagram", text, re.MULTILINE):
        return _parse_state_diagram(lines, title, diagnostics, source)
    return _parse_class_diagram(lines, title, diagnostics, source)
