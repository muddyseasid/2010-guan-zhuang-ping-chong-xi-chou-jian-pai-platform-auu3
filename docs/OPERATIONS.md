# 灌装瓶冲洗抽检排台交班手册

先检查本班交接时点和接收单。`profile` 会显示排除原因。需要用自己的证据离线回放时，先按 `sample_data/shift.json` 结构准备文件，再运行 `python -m glass_rinse.cli --file 交班.json preview`。实绩和确认时间一同填入，未确认项两者保持为空。

| 现象 | 值班动作 |
| --- | --- |
| 新作业区或异常量程 | 先核验测点与仪器，再登记正确的收单记录 |
| 同修订冲突 | 查原件并提交新修订，两份冲突记录均不能直接选用 |
| 没有可签发作业 | 检查组合完整性及剩余资源，保留既有签发 |
| 签发冲突 | 重读当前签发与预览，再基于该指纹交班 |

回看历史使用 `history` 和 `receipt` 子命令。HTTP 端可用 `GET /api/receipts?after=序号` 分页。SQLite 数据文件随 Compose 命名卷保存，重启后仍可回查。

## 执行回填与班末封账

签发之后在工作台“执行回填与交班封账”面板登记现场实做，或用 CLI：

```sh
python -m glass_rinse.cli --state 台账.sqlite3 backfill \
  --ticket 2010-252 --units 1 --operator 操作员 --idem 现场流水号
python -m glass_rinse.cli --state 台账.sqlite3 execution
python -m glass_rinse.cli --state 台账.sqlite3 close --operator 交班甲
python -m glass_rinse.cli --state 台账.sqlite3 handoffs
```

| 规则 | 说明 |
| --- | --- |
| 只回填已签发单位 | 非最新凭证上的单据拒绝回填；累计实做超过签发安排整笔拒绝 |
| 幂等 | 同一 `idem` 重复提交回读原记录，不新增实做数，可安全重试 |
| 截点 | 观测时间晚于凭证截点的回填拒绝；截点后的观测、修订不进本班 |
| 未完成交班 | 仍有未执行数即 `sealed=false`，同一上瓶组还有未做单位整组列入未完成 |
| 接班裁定 | 证据失效退回复核、风险跌破阈值释放、风险仍达阈值继续占用，后两类都需证据有效 |
| 失败保留 | 凭证指纹冲突或写入失败时，上一版凭证、回填流水与未执行数原样保留 |

HTTP 对应 `POST /api/execution/backfill`、`GET /api/execution`、`POST /api/handoff/close`、`GET /api/handoff`。封账响应同时返回 `report`（裁定与未执行数）和 `next_plan`（接班可直接执行的排台，继续占用行带 `carried` 标记与来源理由）。需要用自有交班证据回放接班时，向 `close` 提供的工作台载入对应 JSON，封账报告会校验 `next_cutoff` 与工作台截点一致。
