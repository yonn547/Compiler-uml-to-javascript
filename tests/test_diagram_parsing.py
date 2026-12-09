import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from xtuml_compiler import (  # noqa: E402
    cardinality_label,
    collect_state_machines,
    compile_text,
    to_mermaid,
    to_mermaid_state,
    to_plantuml,
    to_plantuml_state,
)

ENUM_MODEL = """
domain Shop {
  enum Status { NEW, PAID, SHIPPED }
  datatype Priority = enum { LOW, HIGH }
  class Customer {
    attribute id : string
    operation label() : string { return "Customer" }
  }
  class Order {
    attribute total : real
    attribute status : Status
  }
  class SpecialOrder extends Order {
    attribute priority : Priority
  }
  association placedOrder between Customer.orders [0..*] and Order.customer [1]
}
"""

STATE_MODEL = """
domain Shop {
  class Customer {
    state machine lifecycle {
      event activate
      event block
      state new initial { entry: log("baru") }
      state active { exit: log("keluar") }
      state blocked final
      transition new -> active on activate when self.name != "" { log("aktif") }
      transition active -> blocked on block
    }
  }
}
"""


class EnumerationTests(unittest.TestCase):
    def setUp(self):
        self.result = compile_text(ENUM_MODEL, format="dsl")
        self.assertTrue(self.result.ok, self.result.message)
        self.model = self.result.model

    def test_enum_ir(self):
        enums = {enum.name: enum.literals for enum in self.model.enums}
        self.assertEqual(enums["Status"], ["NEW", "PAID", "SHIPPED"])
        self.assertEqual(enums["Priority"], ["LOW", "HIGH"])

    def test_enum_diagram(self):
        puml = to_plantuml(self.model)
        self.assertIn("enum Status {", puml)
        self.assertIn("  NEW", puml)
        self.assertIn("  PAID", puml)
        self.assertIn("enum Priority {", puml)
        # Enumeration tidak boleh turun menjadi class biasa di diagram.
        self.assertNotIn("class Status <<enumeration>>", puml)

        mermaid = to_mermaid(self.model)
        self.assertIn("class Status {", mermaid)
        self.assertIn("+«enumeration»", mermaid)
        self.assertIn("    NEW", mermaid)

    def test_enum_not_converted_to_javascript_enum(self):
        self.assertNotIn("enum Status", self.result.js)
        self.assertNotIn("enum Priority", self.result.js)
        self.assertIn('"Status": ["NEW", "PAID", "SHIPPED"]', self.result.js)

    def test_enum_json_roundtrip(self):
        ir = json.loads(self.result.ir_json)
        self.assertEqual(ir["enums"][0]["name"], "Status")
        second = compile_text(json.dumps(ir), format="json")
        self.assertTrue(second.ok, second.message)
        self.assertEqual(
            {enum.name: enum.literals for enum in second.model.enums}["Status"],
            ["NEW", "PAID", "SHIPPED"],
        )

    def test_enum_xml(self):
        xml = """
        <xtuml name="Shop">
          <enum name="Status">
            <literal>NEW</literal>
            <literal>PAID</literal>
          </enum>
          <class name="Order">
            <attribute name="status" type="Status"/>
          </class>
        </xtuml>
        """
        result = compile_text(xml, format="xml")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.model.enums[0].literals, ["NEW", "PAID"])
        self.assertIn("enum Status {", to_plantuml(result.model))

    def test_datatype_enum_syntax(self):
        source = """
        domain Demo {
          datatype Status = enum { NEW, PAID }
          class Order { attribute status : Status }
        }
        """
        result = compile_text(source, format="dsl")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.model.enums[0].name, "Status")
        self.assertEqual(result.model.enums[0].literals, ["NEW", "PAID"])


class PlantUMLRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.result = compile_text(ENUM_MODEL, format="dsl")
        self.assertTrue(self.result.ok, self.result.message)

    def test_class_diagram_roundtrip(self):
        puml = to_plantuml(self.result.model)
        parsed = compile_text(puml, format="plantuml")
        self.assertTrue(parsed.ok, parsed.message)
        model = parsed.model

        self.assertEqual(
            {class_def.name for class_def in model.classes},
            {"Customer", "Order", "SpecialOrder"},
        )
        self.assertEqual(model.find_class("SpecialOrder").base, "Order")
        self.assertEqual(
            {enum.name: enum.literals for enum in model.enums},
            {"Status": ["NEW", "PAID", "SHIPPED"], "Priority": ["LOW", "HIGH"]},
        )
        self.assertEqual(len(model.associations), 1)
        association = model.associations[0]
        self.assertEqual(association.name, "placedOrder")
        self.assertEqual(association.end_a.class_name, "Customer")
        self.assertEqual(association.end_b.class_name, "Order")
        self.assertEqual(association.end_a.multiplicity, "0..*")
        self.assertEqual(association.end_b.multiplicity, "1")
        self.assertEqual(cardinality_label(association), "1:N")

    def test_class_alias_roundtrip(self):
        puml = """@startuml
class "Customer" as C {
  + id : string
}
class "Order" as O {
  + total : real
}
class "SpecialOrder" as SO {
  + priority : int
}
C "1" -- "0..*" O : placed [1:N]
O <|-- SO
@enduml"""
        parsed = compile_text(puml, format="plantuml")
        self.assertTrue(parsed.ok, parsed.message)
        model = parsed.model
        self.assertEqual(
            {class_def.name for class_def in model.classes},
            {"Customer", "Order", "SpecialOrder"},
        )
        self.assertEqual(model.find_class("SpecialOrder").base, "Order")
        self.assertEqual(len(model.associations), 1)
        self.assertEqual(model.associations[0].end_a.class_name, "Customer")
        self.assertEqual(model.associations[0].end_b.class_name, "Order")

    def test_state_diagram_roundtrip(self):
        entries = collect_state_machines(self.result.model)
        self.assertEqual(entries, [])
        state_result = compile_text(STATE_MODEL, format="dsl")
        class_name, machine = collect_state_machines(state_result.model)[0]
        puml = to_plantuml_state(machine, class_name)
        parsed = compile_text(puml, format="plantuml")
        self.assertTrue(parsed.ok, parsed.message)
        parsed_entries = collect_state_machines(parsed.model)
        self.assertEqual(len(parsed_entries), 1)
        parsed_class, parsed_machine = parsed_entries[0]
        self.assertEqual(parsed_class, "Customer")
        self.assertEqual(parsed_machine.initial_state, "new")
        self.assertEqual(
            {state.name for state in parsed_machine.states},
            {"new", "active", "blocked"},
        )
        self.assertTrue(
            [state for state in parsed_machine.states if state.name == "blocked"][0].final
        )
        self.assertEqual(
            {(transition.source, transition.target, transition.event)
             for transition in parsed_machine.transitions},
            {("new", "active", "activate"), ("active", "blocked", "block")},
        )


class MermaidRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.result = compile_text(ENUM_MODEL, format="dsl")
        self.assertTrue(self.result.ok, self.result.message)

    def test_class_diagram_roundtrip(self):
        mermaid = to_mermaid(self.result.model)
        parsed = compile_text(mermaid, format="mermaid")
        self.assertTrue(parsed.ok, parsed.message)
        model = parsed.model
        self.assertEqual(model.find_class("SpecialOrder").base, "Order")
        self.assertEqual(
            {enum.name: enum.literals for enum in model.enums},
            {"Status": ["NEW", "PAID", "SHIPPED"], "Priority": ["LOW", "HIGH"]},
        )
        self.assertEqual(len(model.associations), 1)
        self.assertEqual(model.associations[0].end_a.multiplicity, "0..*")
        self.assertEqual(model.associations[0].end_b.multiplicity, "1")

    def test_state_diagram_roundtrip(self):
        state_result = compile_text(STATE_MODEL, format="dsl")
        class_name, machine = collect_state_machines(state_result.model)[0]
        mermaid = to_mermaid_state(machine, class_name)
        parsed = compile_text(mermaid, format="mermaid")
        self.assertTrue(parsed.ok, parsed.message)
        parsed_class, parsed_machine = collect_state_machines(parsed.model)[0]
        self.assertEqual(parsed_class, "Customer")
        self.assertEqual(parsed_machine.initial_state, "new")
        self.assertTrue(
            [state for state in parsed_machine.states if state.name == "blocked"][0].final
        )


if __name__ == "__main__":
    unittest.main()
