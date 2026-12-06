# 旧压机补印

旧压机有一只夹位，只办已确认的 `duplex` 校样正面两页。办理时原纸须正放且无待核翻面。夹位的 L、R 分别对应原纸格 `front:0`、`front:1`。夹在旧压机上的纸须凭其装夹号补印，仍占夹的纸不能翻面或报废。取纸完成后可按原规则办理其他工序。

## 办理入口

使用 README 中的 JSON、编号和状态码约定。新增成功或待核的办理结果包含 `status`。补印结果沿用 `request_id`、`sheet_id`、`page_id` 以及成功时的印次和落点字段。

| 请求 | 字段及可见结果 |
| --- | --- |
| `POST /legacy/mount` | `sheet_id`。成功返回 `status: mounted`、`sheet_id` 和 `clamp_id`。同一张纸仍在原夹位时重投可取回该装夹号，夹位被另一张纸占用时拒绝。 |
| `POST /print` | 旧压机补印在原参数上加 `clamp_id`。办理未明返回 `pending`。查实成功返回 `printed`，另带 `clamp_id` 和 `read_id`。 |
| `POST /legacy/reconcile` | `request_id`，可选布尔值 `settle_empty`，默认 `false`。可核回实际落墨，或继续显示 `pending`。值班员可用 `settle_empty: true` 请求结清空格以备续办。确认纸面为空且旧指令以后不能落墨时返回 `clear`，原单仍可沿 `/print` 原参续办。已进机的动作仍按实际落墨核回。 |
| `POST /legacy/release` | `request_id`。成功返回 `status: released`、`request_id`、`sheet_id` 和 `clamp_id`。取纸前须核清该夹上仍可能落到纸面的动作。取纸未明返回 `pending`。返还后重投同一释放请求可复领原结果。 |
| `GET /print/{request_id}` | 读取原补印状态。已核回的印次及读数号在取纸后仍可读。已释放且未实印的单返回 `released`。 |

旧机首办时，目标须是校样中的可印空格。夹位有尚未核清的补印时，另号办理该夹只返回 `pending`，并且不会产生新的设备动作。同号异参仍返回 409。纸面有墨但与原单的装夹、原格或页号不符时，返回 409 且不新增印次。设备暂不可查且影响结果时返回 202。原普通补印回执和已签册可照原入口读取。

## 设备夹具

用 `python3 -B -m feed.legacy_rig --db rig.sqlite --port 8766` 启动。业务服务沿现有 `serve` 命令启动，旧压机配置使用 `PRINTROOM_LEGACY_RIG_DB` 指定夹具库路径，`PRINTROOM_LEGACY_WIRE_URL` 指定夹具 HTTP 基址。两者指向同一台夹具。普通业务仍可在没有旧压机配置时运行。设备原语既能通过 HTTP 调用，也能由 `feed.legacy_rig.LegacyRig(path).dispatch(method, path, data)` 直接调用。两种调用共用该夹具的实际纸面和当前夹位。业务通过原语访问设备，演练通过 `/fixture/` 路径制造故障并检查实际纸面。

| 原语 | 字段及结果 |
| --- | --- |
| `GET /state` | 返回当前 `mount`（含纸号和装夹号，空夹为 `null`）及 `busy`。 |
| `POST /mount` | `sheet_id`。装入空夹，返回 `sheet_id` 与一次性的字符串 `clamp_id`。 |
| `POST /unmount` | `{}`。取走当前纸。已进机时拒绝取纸。 |
| `POST /engage` | `cell, page_id`。对当前夹位的纸进机一次。设备收不到补印号或装夹号，只回答是否进机。即使格上已经有墨，进机仍会再压一次。 |
| `POST /scan` | `cell`。读取正在夹位上的原纸，返回 `sheet_id, clamp_id, cell, page_id, read_id`。空格的 `page_id` 为 `null`。动作已进机但未落墨时仍可读到空格。 |
| `POST /wire` | `path, body`。将一份业务指令投递至印房服务内的 `/device/legacy/` 下的路径。夹具照交正文。接收路径、指令字段及办理协议由实现决定。 |

试验员用 `/fixture/link` 的整数 `port` 指定收件服务端口。向 `/fixture/hold` 提交 `drop_reply` 布尔值可暂扣下一份 `/wire` 请求。为 `true` 时本次传递失答，为 `false` 时返回 202。之后用 `/fixture/deliver` 提交 `{}` 投递暂扣指令。用 `/fixture/finish` 提交 `{}` 让一次已进机动作实际落墨。用 `/fixture/paper` 提交 `sheet_id` 查询该实体纸的逐次压印，用 `/fixture/reading` 提交 `read_id` 核对实际验纸结果。业务服务重开时可重新连到原夹具。夹具重开使用原库。

## 办理示例

在 Q7、P2 校样上登记 S1、S2，装 S1 后暂扣 Q7 补印指令并让传递失答。第一次验左格为空，原单核回返回 202，同号投递不能增加实压，直接装 S2 也不能换掉 S1。投递暂扣指令后，停在已经进机、尚未落墨的时刻申请释放，仍返回 202。让旧机完成，丢弃首次查实的业务答复再重开，按原号应读回同一印次及相符的验纸读数。原纸补齐 P2 后，签册按 Q7、P2 排列并指回查实印次。

另起一局，在旧指令仍被暂扣时申请安全释放。成功后换入 S2，再投递旧指令，S2 仍为空。S2 可凭自己的单正常补印。另可在原夹位结清空格后用同号续办，纸面只留下本单的一次实压。核对串装夹、改参、未知引用以及只读查询，普通印刷和旧件复领照原规则执行。

在现有运行清单的核验和演示入口中接入旧压机的 HTTP 办理链路。演示输出实际纸面、补印回执和册页出处，核验失败时以非零退出。
