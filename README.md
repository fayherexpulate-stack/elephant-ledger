# elephant-ledger

ElephantSync 模拟盘的公开账本。只追加，每天一个文件，前后用哈希链串起来，任何人都能自己校验。

**状态：还没有正式开始。** 出现 `hashes.csv` 之后才有正式记录；开始之前的试运行不公开，也不会补录。

> 这里全部是**模拟**成交，没有真实资金。记录用来核对软件的行为，不代表真实交易能得到同样的结果，不构成投资建议。

*Public, append-only ledger of ElephantSync's paper-trading engine. Simulated fills only, no real money, not investment advice. Run `python3 verify.py` to check it yourself. Status: not started yet.*

## 怎么校验

```sh
git clone https://github.com/fayherexpulate-stack/elephant-ledger && cd elephant-ledger && python3 verify.py
```

不联网，只用 Python 标准库。它会重算哈希链、检查序号有没有缺、从事件重算每一笔盈亏，并检查每次开仓是否符合规则。
它**不能**证明的：成交价是否等于当时的市场价（请拿 `base_px` 和 OKX 公开 1 分钟 K 线对照）；以及最后一天之后还没公布的内容。

## 文件

| 文件 | 内容 |
| --- | --- |
| `ledger/年/月/日期.jsonl` | 当天（UTC）的全部事件，每行一条 |
| `hashes.csv` | 每天文件的哈希和链哈希 |
| `rules/v1.0.json` | 开仓规则的数值，和程序里用的一致 |
| `CHANGELOG.md` | 规则变更：先公告，后生效；老记录不按新规则重算 |
| `verify.py` | 校验脚本 |

链哈希 = SHA256(前一天链哈希 + 文件哈希 + 来源对照表哈希 + 内部记录哈希)，第一天的前值是 SHA256("elephant-ledger genesis")。

## 事件

- `start`：正式开始，附当时的规则和设置。
- `open` / `close`：模拟开仓、平仓。`kind`：`source` 信号源平仓，`stop` 止损，`take_profit` 止盈，`liquidation` 强平。
- `funding`：资金费。`skip`：收到信号但没有跟，附归类后的原因。`config` / `rules`：设置或规则变了。

字段：`seq` 序号，`ts` 写入时间，`fill_ts` 止损等触发所在的那一分钟，`pos` 仓位编号，`src` 匿名来源编号，`base_px` 当时的 OKX 价格，`px` 加上点差和滑点后的成交价，`qty` 张数，`ct_val` 每张面值，`sl` 止损价，`fee` 手续费，`pnl` 未扣手续费的盈亏，`delay_s` 从信号发出到模拟成交隔了多少秒，`code` 程序版本。

信号来源用匿名编号。每天的 `source_map_sha256` 锁定了编号对应的身份，将来公开对照表时可以验证没有调换过。

## 规则 v1.0

- 每条信号固定名义金额 1000 USDT，不复利；虚拟账户 10000 USDT。
- 杠杆上限：BTC/ETH 3 倍，其他币 2 倍，逐仓。
- 止损用信号源自带的；没有或超过 12% 的，用 12% 止损。
- 按开仓时估算，强平距离至少是止损距离的 2 倍。
- 同一个币只持有一个仓位；最多同时 8 个仓位；不跟加仓。
- 信号自带目标价时：现价已经到了目标，或剩余空间不够付进出成本的，不开仓（记为 `skip`，原因 `target_reached`）。

## 成交怎么模拟

市价按 OKX 最新价，加上按币种分三档的固定点差和滑点，手续费 0.05%。止损按 OKX 走完的 1 分钟 K 线判断，触发后滑点加到 3 倍，跳空时按那根 K 线的开盘价成交。强平用标记价判断。资金费用 OKX 公布的费率。没有模拟盘口深度和最小下单张数。
