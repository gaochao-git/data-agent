# TTL 建模约定与模板

## 骨架

```turtle
@prefix rdf:  <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .
@prefix :     <https://chatdata.local/ontology/orders#> .

<https://chatdata.local/ontology/orders> a owl:Ontology ;
    rdfs:label "订单域本体"@zh .

:Order a owl:Class ;
    rdfs:label "订单"@zh ;
    rdfs:comment "一笔成交的订单，来源表 orders" ;
    owl:hasKey ( :order_id ) .

:order_id a owl:DatatypeProperty ;
    rdfs:label "订单号"@zh ;
    rdfs:domain :Order ;
    rdfs:range xsd:string .

:placed_at a owl:DatatypeProperty ;
    rdfs:label "下单时间"@zh ;
    rdfs:domain :Order ;
    rdfs:range xsd:dateTime .

:amount a owl:DatatypeProperty ;
    rdfs:label "订单金额"@zh ;
    rdfs:comment "不含税，单位：元" ;
    rdfs:domain :Order ;
    rdfs:range xsd:decimal .

:Customer a owl:Class ;
    rdfs:label "客户"@zh ;
    owl:hasKey ( :customer_id ) .

:customer_id a owl:DatatypeProperty ;
    rdfs:label "客户号"@zh ;
    rdfs:domain :Customer ;
    rdfs:range xsd:string .

:placedBy a owl:ObjectProperty ;
    rdfs:label "下单客户"@zh ;
    rdfs:domain :Order ;
    rdfs:range :Customer ;
    owl:inverseOf :placedOrders .

:placedOrders a owl:ObjectProperty ;
    rdfs:label "该客户的订单"@zh ;
    rdfs:domain :Customer ;
    rdfs:range :Order .
```

## 多对一基数

订单 → 客户 是多对一（一张订单只属于一个客户），用限制声明单值端：

```turtle
:Order rdfs:subClassOf [
    a owl:Restriction ;
    owl:onProperty :placedBy ;
    owl:maxCardinality 1
] .
```

限制块是匿名类 `[ ... ]`，整段作为 `rdfs:subClassOf` 的宾语，结尾只有一个 `.`。

## 多对多

不要直接写对象属性表达多对多。建关联类承载两端关系：

```turtle
:OrderLine a owl:Class ;
    rdfs:label "订单行"@zh ;
    owl:hasKey ( :order_line_id ) .

:lineOrder a owl:ObjectProperty ;
    rdfs:domain :OrderLine ;
    rdfs:range :Order .

:lineProduct a owl:ObjectProperty ;
    rdfs:domain :OrderLine ;
    rdfs:range :Product .
```

## 枚举

```turtle
:OrderStatus a owl:Class ;
    rdfs:label "订单状态"@zh ;
    owl:oneOf ( :status_paid :status_shipped :status_closed ) .

:status_paid a owl:NamedIndividual , :OrderStatus ;
    rdfs:label "已支付"@zh .

:status a owl:ObjectProperty ;
    rdfs:label "订单状态"@zh ;
    rdfs:domain :Order ;
    rdfs:range :OrderStatus .
```

值类型不是字符串时，`owl:oneOf` 只列个体，个体用 `rdfs:label` 承载可读名称，具体编码放到
`rdfs:comment`，不要用 `xsd:string` 硬编码编码值。

## 类型映射

| 业务类型 | XSD |
|---|---|
| 文本 | `xsd:string` |
| 整数/主键数字 | `xsd:integer` |
| 金额/比率 | `xsd:decimal` |
| 布尔 | `xsd:boolean` |
| 日期 | `xsd:date` |
| 时间戳 | `xsd:dateTime` |

## 自检清单

- 文件只有一个 `owl:Ontology` 声明，使用域命名空间 IRI。
- 所有 `:` 前缀的 IRI 都在文件内有定义或有 `rdfs:label`。
- 每个 `owl:Class` 至多一个 `owl:hasKey`，键指向已声明的 `owl:DatatypeProperty`。
- 每个 `owl:ObjectProperty` 都有 `rdfs:domain` 与 `rdfs:range`，且两端都指向已声明的类。
- 关系命中「多对一」时，单值端有 `owl:maxCardinality 1`。
- 没有以物理表名、中文名或缩写拼写的类/属性 IRI。
- 每条语句以 `.` 结束，没有遗漏或多写。
