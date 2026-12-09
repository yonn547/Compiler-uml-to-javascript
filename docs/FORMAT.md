# Referensi format model

## 1. DSL xtUML (disarankan)

File berekstensi `.xtuml`. Komentar: `# ...` atau `// ...`. Pernyataan diakhiri baris baru atau `;`; blok memakai `{ ... }`.

```txt
domain <NamaDomain> {
  datatype <Nama> = <tipe dasar>
  enum <Nama> { <LITERAL>, ... }
  datatype <NamaEnum> = enum { <LITERAL>, ... }

  class <Nama> [extends <Induk>] {
    attribute <nama> : <tipe> [= <ekspresi>]
    event <Event>[(param : tipe, ...)]

    state machine <nama> {
      event <Event>[(param : tipe, ...)]
      state <nama> [initial] [final] {
        entry: <statement>
        exit:  <statement>
      }
      transition <dari> -> <ke> on <Event> [when <ekspresi>] {
        <statement>
      }
    }

    operation <nama>(param : tipe, ...) : <tipe> {
      <statement>
    }
  }

  association <nama> between <ClassA>.<roleA> [<multA>] and <ClassB>.<roleB> [<multB>]

  instance <nama> of <Class> {
    <atribut> = <literal>
  }
  link <instanceA> to <instanceB> via <association>
}
```

`domain` boleh dihilangkan untuk model kecil. Multiplicity: `1`, `0..1`, `0..*`, `1..*`, `*`.

**Semantics association**: `<roleA>` dipasang sebagai property pada `ClassA`, dan `<multA>` menentukan berapa banyak objek `ClassB` yang bisa ditautkan dari satu objek `ClassA`. Jadi `Customer.orders [0..*]` berarti `customer.orders` adalah array; `Order.customer [1]` berarti `order.customer` satu objek (atau `null`).

**Generalisasi/spesialisasi**: `class Student extends Person { ... }`. Class anak mewarisi atribut/operasi JavaScript dan digambar sebagai relasi generalisasi (`Person <|-- Student`) di PlantUML/Mermaid.

**Enumerated type**: enum ditulis langsung di diagram sebagai `«enumeration»` beserta literalnya. Compiler **tidak** mengubahnya menjadi `enum` JavaScript; literal tetap tersedia sebagai metadata `UmlModel.enums`. Contoh:

```txt
enum Status { NEW, PAID, SHIPPED }
datatype Priority = enum { LOW, HIGH }

class Order {
  attribute status : Status
}
```

### Action language yang didukung

| Pernyataan | Contoh | Output JS |
|---|---|---|
| log | `log("halo")` | `console.log("halo");` |
| deklarasi | `let total = 0` | `let total = 0;` |
| assignment | `self.total = total + 1` | `this.total = total + 1;` |
| return | `return total` | `return total;` |
| if/else | `if (x > 0) { ... } else { ... }` | sama |
| while | `while (x > 0) { ... }` | sama |
| create | `let o = create Order` | `let o = new Order();` |
| delete | `delete o` | `UmlObject.registry.remove(o);` |
| link | `link o with c via placedOrder` | `assoc_placedOrder.link(o, c);` |
| unlink | `unlink o with c via placedOrder` | `assoc_placedOrder.unlink(o, c);` |
| generate | `generate confirm to o with payload` | `o.generate("confirm", payload);` |
| call | `o.label()` | `o.label();` |

Ekspresi: literal string/number/boolean/null, `self`, atribut, operator `+ - * / %`, perbandingan `== != < > <= >=`, `and/or/not`, `mod/div`, pemanggilan method. `self` diterjemahkan menjadi `this`.

## 2. XML xtUML

```xml
<xtuml name="Shop">
  <datatype name="Money" base="real"/>
  <enum name="Status">
    <literal>NEW</literal>
    <literal>PAID</literal>
  </enum>
  <class name="Order">
    <attribute name="total" type="Money"/>
    <attribute name="status" type="Status"/>
    <state-machine name="lifecycle">
      <event name="confirm"/>
      <state name="pending" initial="true">
        <entry>log("order baru")</entry>
        <exit>log("selesai")</exit>
      </state>
      <state name="paid" final="true"/>
      <transition from="pending" to="paid" event="confirm" guard="self.total &gt; 0">
        log("lunas")
      </transition>
    </state-machine>
    <operation name="label" return="string">
      <body>return "Order";</body>
    </operation>
  </class>

  <association name="placedOrder">
    <end class="Customer" role="orders" multiplicity="0..*"/>
    <end class="Order" role="customer" multiplicity="1"/>
  </association>

  <instance name="o1" class="Order">
    <attribute name="total">150000</attribute>
  </instance>
  <link association="placedOrder" source="c1" target="o1"/>
</xtuml>
```

Format lama `<uml><object .../><link .../></uml>` juga masih diterima dan diubah ke IR yang sama.

## 3. JSON / IR kanonik

Gunakan hasil `--ir` atau tombol *Simpan IR*. Root memiliki `"kind": "xtuml-model"`, `"version": 1`, dan array `classes`, `associations`, `instances`, `links`, `datatypes`, `enums`. Format lama `{"objects": [...], "links": [...]}` juga diterima.

Contoh potongan `enums`:

```json
"enums": [
  {"name": "Status", "literals": ["NEW", "PAID"], "line": 2}
]
```

## 4. PlantUML

Parser PlantUML menerima tiga jenis diagram.

### 4a. Class diagram (dukungan penuh)

```txt
@startuml
class Customer {
  + id : string
  + label() : string
}
class Order {
  + total : real
  + status : Status
}
class SpecialOrder {
  + priority : int
}
enum Status {
  NEW
  PAID
}
Customer "1" -- "0..*" Order : placedOrder [1:N]
Order <|-- SpecialOrder
@enduml
```

Yang dibaca: `class`/`abstract class`/`interface`, `enum` + literal, atribut, operasi, **asosiasi dengan multiplicity**, **kardinalitas** (`[1:N]` pada label hanya informasi; nilai sebenarnya dihitung dari multiplicity), dan **generalisasi/spesialisasi** (`Base <|-- Child`). Hasil ekspor compiler dapat di-parse kembali (roundtrip).

### 4b. State diagram

```txt
@startuml
title Customer.lifecycle
state "new" as state_0
state "active" as state_1
state_1 --> [*]
[*] --> state_0
state_0 --> state_1 : activate [self.name != ""]
@enduml
```

State awal (`[*] -->`), state akhir (`--> [*]`), alias, transisi, event, dan guard dibaca. Nama class/state machine diambil dari `title` (`Class.machine`).

### 4c. Object diagram lama

```txt
object user1 {
  name = "Alice"
  age = 28
}

object order1 {
  total = 150000
}

user1 -- order1 : placedOrder
```

Object diubah menjadi instance + class otomatis; link diubah menjadi association + link instance.

## 5. Mermaid

Hasil ekspor Mermaid juga dapat dibaca kembali.

```txt
classDiagram
  class Customer {
    +string id
    +label() string
  }
  class Order {
    +real total
  }
  class Status {
    +«enumeration»
    NEW
    PAID
  }
  Customer "1" -- "0..*" Order : placedOrder [1:N]
  Order <|-- SpecialOrder
```

State diagram:

```txt
stateDiagram-v2
  %% Customer.lifecycle
  state "new" as state_0
  state "active" as state_1
  state_1 --> [*]
  [*] --> state_0
  state_0 --> state_1 : activate [self.name != '']
```
