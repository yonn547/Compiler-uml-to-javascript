"""Frontend PlantUML: class diagram, object diagram, dan state diagram.

Parser ini sengaja tidak bergantung pada PlantUML asli. Ia membaca notasi yang
umum dipakai compiler ini (dan PlantUML pada umumnya) lalu mengonversinya ke IR
kanonik:

* class diagram: class/enum, atribut, operasi, generalisasi, asosiasi,
  multiplicity/kardinalitas;
* object diagram lama (``object ...`` + ``link``);
* state diagram: state, transisi, guard, state awal/akhir, entry/exit.
"""

from __future__ import annotations

import re

from ...diagnostics import Diagnostics
from ...ir.model import (
    AssocEnd,
    Association,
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
from ...utils import parse_literal
from ..common import legacy_to_model


OBJECT_RE = re.compile(r"object\s+(\w+)\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
CLASS_RE = re.compile(r"class\s+(\w+)\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
LINK_RE = re.compile(
    r"(\w+)\s*(-->|<--|--|\.\.>|\.\.)\s*(\w+)\s*(?::\s*([\w-]+))?", re.DOTALL
)

_DECL_RE = re.compile(
    r"^\s*(?P<kw>abstract\s+class|abstract|class|interface|enum|object)"
    r"\s+(?P<name>\"[^\"]+\"|[\w.$~-]+)"
    r"(?:\s+as\s+(?P<alias>[\w.$~-]+))?"
    r"\s*(?:<<(?P<stereo>[^>]+)>>)?"
    r"\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_GENERALIZATION_RE = re.compile(
    r"^\s*(?P<left>\"[^\"]+\"|[\w.$~-]+)\s*"
    r"(?P<arrow><\|--|--\|>|<\|\.\.|\.\.\|>)\s*"
    r"(?P<right>\"[^\"]+\"|[\w.$~-]+)\s*$"
)
_TRANSITION_RE = re.compile(
    r"^\s*(?P<source>\[\*\]|\"[^\"]+\"|[\w.$~-]+)\s*-->\s*"
    r"(?P<target>\[\*\]|\"[^\"]+\"|[\w.$~-]+)\s*"
    r"(?::\s*(?P<label>.*))?$"
)
_STATE_RE = re.compile(
    r"^\s*state\s+(?P<name>\"[^\"]+\"|[\w.$~-]+)"
    r"(?:\s+as\s+(?P<alias>[\w.$~-]+))?"
    r"\s*(?P<rest>.*)$",
    re.IGNORECASE,
)
_ARROW_RE = re.compile(r"<\|--|--\|>|<\|\.\.|\.\.\|>|-->|<--|--|\.\.|==|->|<-")
_SKIP_COMMAND_RE = re.compile(
    r"^(title|skinparam|hide|show|scale|left\s+to\s+right\s+direction|"
    r"top\s+to\s+bottom\s+direction|allow_mixing|autonumber)\b",
    re.IGNORECASE,
)


def _unquote(value: str) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'"):
        return text[1:-1]
    return text


def _clean_name(value: str) -> str:
    text = _unquote(value).strip()
    text = re.sub(r"^[+o*#~-]+", "", text).strip()
    text = re.sub(r"^[\w.$~-]+\s+as\s+", "", text, flags=re.IGNORECASE)
    return text.strip("` ")


def _clean_endpoint(value: str) -> str:
    """Bersihkan nama ujung asosiasi dari multiplicity dan dekorator."""
    text = re.sub(r'"[^"]*"', " ", value)
    text = re.sub(r"^[+o*#~]+", "", text.strip())
    text = re.sub(r"[+o*#~]+$", "", text.strip())
    return _clean_name(text)


def _clean_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("'") or line.startswith("/'"):
            continue
        if line in ("@startuml", "@enduml"):
            continue
        if _SKIP_COMMAND_RE.match(line):
            continue
        lines.append(line)
    return lines


def _title(text: str) -> str:
    for raw in text.splitlines():
        line = raw.strip()
        if re.match(r"^title\b", line, re.IGNORECASE):
            return re.sub(r"^title\s+", "", line, flags=re.IGNORECASE).strip()
    return ""


def _looks_like_state(text: str) -> bool:
    return bool(
        re.search(r"^\s*\[\*\]\s*-->", text, re.MULTILINE)
        or re.search(r"^\s*state\s+", text, re.MULTILINE | re.IGNORECASE)
    )


def _has_declarations(text: str) -> bool:
    return bool(
        re.search(
            r"^\s*(class|abstract\s+class|interface|enum)\s+",
            text,
            re.MULTILINE | re.IGNORECASE,
        )
    )


def _has_objects(text: str) -> bool:
    return bool(re.search(r"^\s*object\s+", text, re.MULTILINE | re.IGNORECASE))


def parse_plantuml(
    text: str,
    diagnostics: Diagnostics | None = None,
    source: str = "<plantuml>",
) -> Model:
    diagnostics = diagnostics or Diagnostics()
    has_declarations = _has_declarations(text)
    has_objects = _has_objects(text)
    has_generalization = bool(re.search(r"<\|--|--\|>|<\|\.\.|\.\.\|>", text))

    if not has_declarations and not has_objects and _looks_like_state(text):
        return _parse_state_diagram(text, diagnostics, source)
    if has_declarations or has_generalization:
        return _parse_class_diagram(text, diagnostics, source)
    if has_objects:
        return _parse_object_diagram(text, diagnostics, source)
    if _looks_like_state(text):
        return _parse_state_diagram(text, diagnostics, source)
    # Fallback: perlakukan seperti object diagram lama supaya input kosong /
    # sederhana tetap menghasilkan model yang valid.
    return _parse_object_diagram(text, diagnostics, source)


# --------------------------------------------------------------------- object
def _parse_attributes(block: str) -> dict[str, object]:
    attributes: dict[str, object] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip().lstrip("+-").strip()
        if not line:
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            attributes[key.strip()] = parse_literal(value.strip().strip('"\''))
        elif ":" in line:
            key, _type = line.split(":", 1)
            attributes[key.strip()] = None
    return attributes


def _parse_object_diagram(text: str, diagnostics: Diagnostics, source: str) -> Model:
    objects: list[dict[str, object]] = []
    for match in OBJECT_RE.finditer(text):
        name = match.group(1)
        objects.append(
            {
                "name": name,
                "className": name[:1].upper() + name[1:],
                "attributes": _parse_attributes(match.group(2)),
            }
        )

    links: list[dict[str, str]] = []
    for match in LINK_RE.finditer(text):
        source_name, arrow, target_name, relation = match.groups()
        if arrow == "<--":
            source_name, target_name = target_name, source_name
        links.append(
            {
                "from": source_name,
                "to": target_name,
                "relation": relation or "link",
            }
        )

    model = legacy_to_model(objects, links, "PlantUML", diagnostics)
    for match in CLASS_RE.finditer(text):
        name = match.group(1)
        class_def = ClassDef(name=name)
        for attr_name in _parse_attributes(match.group(2)):
            class_def.attributes.append(AttributeDef(name=attr_name))
        existing = model.find_class(name)
        if existing:
            known = {attr.name for attr in existing.attributes}
            for attr in class_def.attributes:
                if attr.name not in known:
                    existing.attributes.append(attr)
        else:
            model.classes.append(class_def)
    return model


# -------------------------------------------------------------- class diagram
def _consume_block(first: str, lines: list[str], index: int) -> tuple[list[str], int]:
    """Ambil isi blok ``{ ... }`` yang dimulai pada baris ``index``."""
    rest = first.strip()
    if rest.startswith("{"):
        rest = rest[1:]
    body: list[str] = []
    if "}" in rest:
        before = rest.split("}", 1)[0]
        if before.strip():
            body.append(before)
        return body, index
    if rest.strip():
        body.append(rest)
    index += 1
    while index < len(lines):
        line = lines[index]
        if "}" in line:
            before = line.split("}", 1)[0]
            if before.strip():
                body.append(before)
            return body, index
        body.append(line)
        index += 1
    return body, index


def _strip_member_prefix(text: str) -> str:
    value = re.sub(r"^[+\-#~]\s*", "", text.strip())
    value = re.sub(r"^\{[^}]+\}\s*", "", value)
    return value.strip()


def _parse_operation_member(text: str) -> Operation | None:
    if "(" not in text:
        return None
    name_part, rest = text.split("(", 1)
    name = name_part.strip() or "operation"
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
            params.append(
                Parameter(param_name.strip(), param_type.strip() or "any")
            )
        else:
            params.append(Parameter(part))
    return_type = "void"
    tail = tail.strip()
    if tail.startswith(":"):
        return_type = tail[1:].strip() or "void"
    return Operation(name=name, params=params, return_type=return_type)


def _parse_attribute_member(text: str) -> AttributeDef | None:
    text = text.strip()
    if not text:
        return None
    if ":" in text:
        name, type_name = text.split(":", 1)
        return AttributeDef(name=name.strip(), type=type_name.strip() or "any")
    if "=" in text:
        name, default = text.split("=", 1)
        return AttributeDef(name=name.strip(), type="any", default=default.strip())
    return AttributeDef(name=text, type="any")


def _parse_class_body(class_def: ClassDef, body: list[str]) -> None:
    for raw in body:
        line = raw.strip()
        if not line or line in ("--", "..", "=="):
            continue
        line = _strip_member_prefix(line)
        if not line:
            continue
        operation = _parse_operation_member(line)
        if operation is not None:
            class_def.operations.append(operation)
            continue
        attribute = _parse_attribute_member(line)
        if attribute is not None:
            class_def.attributes.append(attribute)


def _parse_enum_body(name: str, body: list[str]) -> EnumType:
    literals: list[str] = []
    for raw in body:
        line = _strip_member_prefix(raw)
        if not line or line in ("--", "..", "=="):
            continue
        literal = re.split(r"\s*[=:]\s*", line, maxsplit=1)[0].strip()
        if literal and literal not in literals:
            literals.append(literal)
    return EnumType(name=name, literals=literals)


def _parse_quoted_multiplicities(part: str) -> list[str]:
    return [match.group(1) for match in re.finditer(r'"([^"]*)"', part)]


def _role_name(class_name: str) -> str:
    return class_name.lower() if class_name else "objects"


def _parse_association_line(
    line: str,
    classes: dict[str, ClassDef],
    used_names: set[str],
    aliases: dict[str, str] | None = None,
) -> Association | None:
    left_part, label = line, ""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == ":" and not quoted:
            left_part, label = line[:index], line[index + 1 :].strip()
            break

    arrow = _ARROW_RE.search(left_part)
    if arrow is None:
        return None
    if arrow.group(0).startswith("<|") or arrow.group(0).endswith("|>"):
        return None

    alias_map = aliases or {}
    left_raw = _clean_endpoint(left_part[: arrow.start()])
    right_raw = _clean_endpoint(left_part[arrow.end() :])
    left_name = alias_map.get(left_raw, left_raw)
    right_name = alias_map.get(right_raw, right_raw)
    if not left_name or not right_name:
        return None
    if left_name in ("[*]",) or right_name in ("[*]",):
        return None

    multiplicities = _parse_quoted_multiplicities(left_part)
    if len(multiplicities) >= 2:
        left_mult, right_mult = multiplicities[0], multiplicities[1]
    elif len(multiplicities) == 1:
        quote_index = left_part.find('"')
        if quote_index >= 0 and quote_index < arrow.start():
            left_mult, right_mult = multiplicities[0], "1"
        else:
            left_mult, right_mult = "1", multiplicities[0]
    else:
        left_mult = right_mult = "1"

    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", label).strip()
    if not name:
        name = f"rel_{left_name}_{right_name}"
    base_name = name
    counter = 2
    while name in used_names:
        name = f"{base_name}_{counter}"
        counter += 1
    used_names.add(name)

    if left_name not in classes:
        classes[left_name] = ClassDef(name=left_name)
    if right_name not in classes:
        classes[right_name] = ClassDef(name=right_name)

    role_a = _role_name(right_name)
    role_b = _role_name(left_name)
    if left_name == right_name and role_a == role_b:
        role_a += "_source"
        role_b += "_target"

    return Association(
        name=name,
        end_a=AssocEnd(
            class_name=left_name,
            role=role_a,
            multiplicity=right_mult or "1",
        ),
        end_b=AssocEnd(
            class_name=right_name,
            role=role_b,
            multiplicity=left_mult or "1",
        ),
    )


def _parse_generalization_line(
    line: str,
    classes: dict[str, ClassDef],
    aliases: dict[str, str] | None = None,
) -> tuple[str, str] | None:
    match = _GENERALIZATION_RE.match(line)
    if not match:
        return None
    alias_map = aliases or {}
    left_raw = _clean_name(match.group("left"))
    right_raw = _clean_name(match.group("right"))
    left = alias_map.get(left_raw, left_raw)
    right = alias_map.get(right_raw, right_raw)
    arrow = match.group("arrow")
    if arrow.startswith("<|"):
        parent, child = left, right
    else:
        parent, child = right, left
    if parent == child:
        return None
    return child, parent


def _parse_class_diagram(
    text: str, diagnostics: Diagnostics, source: str
) -> Model:
    title = _title(text) or "PlantUMLModel"
    model = Model(name=title, source_type="PlantUML Class Diagram")
    classes: dict[str, ClassDef] = {}
    enums: dict[str, EnumType] = {}
    datatypes: list[DataType] = []
    aliases: dict[str, str] = {}
    remaining: list[str] = []
    lines = _clean_lines(text)

    index = 0
    while index < len(lines):
        line = lines[index]
        match = _DECL_RE.match(line)
        if not match:
            remaining.append(line)
            index += 1
            continue

        keyword = re.sub(r"\s+", " ", match.group("kw").lower())
        name = _clean_name(match.group("name"))
        alias = _clean_name(match.group("alias") or "")
        stereo = (match.group("stereo") or "").lower()
        rest = match.group("rest") or ""
        if alias:
            aliases[alias] = name

        if keyword == "object":
            # Object diagram yang bercampur dengan class diagram: objek tidak
            # dibutuhkan untuk class diagram, jadi cukup dilewati.
            if "{" in rest:
                _, index = _consume_block(rest, lines, index)
            index += 1
            continue

        body: list[str] = []
        if "{" in rest:
            body, index = _consume_block(rest, lines, index)
        elif "{" in line:
            body, index = _consume_block(line.split("{", 1)[1], lines, index)

        if keyword == "enum" or "enum" in stereo:
            enums[name] = _parse_enum_body(name, body)
        elif "datatype" in stereo:
            datatypes.append(DataType(name=name, base="string"))
        else:
            class_def = ClassDef(name=name)
            _parse_class_body(class_def, body)
            classes[name] = class_def
        index += 1

    for line in remaining:
        generalization = _parse_generalization_line(line, classes, aliases)
        if generalization is not None:
            child, parent = generalization
            if child not in classes:
                classes[child] = ClassDef(name=child)
            if parent not in classes:
                classes[parent] = ClassDef(name=parent)
            classes[child].base = parent

    used_names: set[str] = set()
    for line in remaining:
        association = _parse_association_line(line, classes, used_names, aliases)
        if association is not None:
            model.associations.append(association)

    model.classes.extend(classes.values())
    model.enums.extend(enums.values())
    model.datatypes.extend(datatypes)
    return model


# -------------------------------------------------------------- state diagram
def _parse_action_text(text: str, kind: str = "expr") -> Statement:
    value = text.strip()
    value = re.sub(r"^(entry|exit)\s*[:/]\s*", "", value, flags=re.IGNORECASE)
    if value.lower().startswith("log"):
        return Statement(kind="log", expression=value[value.find("(") + 1 : -1] if "(" in value and value.endswith(")") else value)
    return Statement(kind=kind, expression=value)


def _parse_state_block(body: list[str]) -> tuple[list[Statement], list[Statement]]:
    entry: list[Statement] = []
    exit_actions: list[Statement] = []
    for raw in body:
        line = raw.strip()
        if not line:
            continue
        lowered = line.lower()
        if lowered.startswith("entry"):
            entry.append(_parse_action_text(line))
        elif lowered.startswith("exit"):
            exit_actions.append(_parse_action_text(line))
    return entry, exit_actions


def _parse_state_diagram(
    text: str, diagnostics: Diagnostics, source: str
) -> Model:
    title = _title(text) or "StateMachine"
    base_name, _, machine_name = title.partition(".")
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

    lines = _clean_lines(text)
    index = 0
    while index < len(lines):
        line = lines[index]

        state_match = _STATE_RE.match(line)
        if state_match:
            name = _unquote(state_match.group("name"))
            alias = _unquote(state_match.group("alias") or name)
            aliases[alias] = name
            aliases[name] = name
            state = ensure_state(name)
            rest = state_match.group("rest") or ""
            if "{" in rest:
                body, index = _consume_block(rest, lines, index)
                state.entry, state.exit = _parse_state_block(body)
            index += 1
            continue

        transition_match = _TRANSITION_RE.match(line)
        if transition_match:
            source_name = _unquote(transition_match.group("source"))
            target_name = _unquote(transition_match.group("target"))
            label = (transition_match.group("label") or "").strip()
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
            index += 1
            continue

        index += 1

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
            body.append(_parse_action_text(action_text))
        machine.transitions.append(
            Transition(
                source=source_name,
                target=target_name,
                event=event_name,
                guard=guard,
                body=body,
            )
        )

    # State final yang masih punya transisi keluar tidak boleh ditandai final.
    for name in list(final_targets):
        if name in outgoing:
            states[name].final = False

    machine.states.extend(states.values())
    machine.events.extend(events.values())
    class_def = ClassDef(name=class_name, state_machines=[machine])
    return Model(
        name=class_name,
        classes=[class_def],
        source_type="PlantUML State Diagram",
    )
