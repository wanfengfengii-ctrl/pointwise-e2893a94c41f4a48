# 社区易读讲义印房

老师交来带页号和讲授顺序的稿件。拼版员确认双面校样，班组按确认版开批，送纸和压印按原纸续印。交件员用实际印次签册，班组冻结交班件。原册和原交班件在勘误或续印后仍可按原号复领。

## 运行

依赖 Python 3.11 标准库。在项目根目录运行平台提供的完整回归入口。

```sh
python3 -B check_project.py
python3 -B -m shift.service demo
python3 -B -m shift.service seed --db ./pressroom.sqlite
python3 -B -m shift.service serve --db ./pressroom.sqlite --port 8765
```

`serve` 监听 `127.0.0.1`。`--db` 指定业务库，同目录的同名 `.feed` 后缀文件保存设备动作。重开时使用同一对文件。服务启动会初始化空库。`seed` 显式导入 `DEMO-R1`、`DEMO-P1`、`DEMO-LOT` 和两张原纸，重复导入保留用户记录。`demo` 在独立临时目录用本地 HTTP 跑完签册和交班。

## HTTP 调用

POST 请求发送 JSON 对象。下表中的字段均必填，注明可选的除外。编号字段使用非空、无斜线的字符串，册号也是字符串。以获取两张纸的一份印版为例，校样用 `P1`，工作批用 `B1`，纸号用 `S1` 和 `S2`。

| 方法与路径 | 输入和结果 |
| --- | --- |
| `POST /proof` | `proof_id, revision_id`。首次提交稿件时同时给出 `paper_type, pages`，可选 `parent_id` 指向同纸型的旧稿。返回待确认版和双面格表。 |
| `POST /proof/confirm` | `proof_id`。确认固定校样，可复读确认结果。 |
| `POST /start` | `lot_id, proof_id, sheet_ids`。全部纸同时登记，初始朝向为 `front`。 |
| `POST /turn` | `sheet_id, request_id`。受理原号翻面，返回待核或已经查实的原回执。 |
| `POST /device/turn/apply` | `request_id`。送纸设备执行已受理的动作，重复执行返回同一个设备事件。 |
| `POST /device/turn/report` | `request_id`。交回该原号的设备证据，尚无证据时返回待核。 |
| `GET /turn/{request_id}` | 复读翻面状态和已查实的原回执。 |
| `POST /print` | `sheet_id, page_id, request_id`。首面和补印使用同一个入口，成功返回落点、原纸格及实际印次。 |
| `GET /print/{request_id}` | 复读补印结果。持有原请求号可以按原参续办。 |
| `POST /spoil` | `lot_id, sheet_id, reason`。登记报废并返回相关返工记录。 |
| `POST /spoil/replacement` | `original_sheet_id, replacement_sheet_id`。班组为待办返工登记同批同版的新纸。 |
| `POST /booklet` | `lot_id, sheet_ids`。实印恰好覆齐后签发册号和逐页出处。 |
| `GET /booklet/{booklet_id}` | 复读原签发件。 |
| `POST /handover` | `shift_id, lot_ids`。冻结交班，按原顺序复投相同批清单可复领。 |
| `GET /handover/{shift_id}` | 复读冻结交班件。 |

`200` 返回完成或查询结果，`202` 返回 `pending`。`400` 表示输入无效，`404` 表示指定对象或路由不存在，`409` 表示业务拒绝。已绑定的补印号始终要求原纸和原页参数一致。已查实朝向下无合法格会返回 `no_legal_cell`，保留原参数供纸面状态改变后续办。朝向待核且没有共同合法落点时没有新印次。查询不会驱动设备动作或实印。

## 纸型与实印

`duplex` 按正面 0、正面 1、反面 0、反面 1 的顺序排页。正面朝向下正面两格的压印落点为 L、R，反面朝向下反面两格为 R、L。`swing` 和 `window` 是两槽校核纸型，双侧导轨使两面的各一格在两种朝向下都可到达。`swing` 的正面 0、反面 0 在正放时分别落 R、L，翻后分别落 L、R。`window` 的反面 0 通过固定窗口在两种朝向下都落 C。未分配的格在校样中为 `null`。

建册按校样教师页序返回，逐页保留原纸号、落点、原纸格、实际朝向和印次。报废后若仍缺可交付页，返工记录以原废纸为来源，新纸独立追踪。交班件保留冻结时的册号、可用未齐纸和未完成返工。
