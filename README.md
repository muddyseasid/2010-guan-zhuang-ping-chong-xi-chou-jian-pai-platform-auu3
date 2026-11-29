# 灌装瓶冲洗抽检排台

饮料生产质控员使用本工程处理上瓶批号。模型输出冲洗复验风险（概率），再结合现场证据决定本班资源去向。

## 运行

```sh
docker compose up --build -d
docker compose exec -T app pytest -q
docker compose exec -T app python -m glass_rinse.cli audit
docker compose exec -T app python -m glass_rinse.cli preview
docker compose exec -T app python -m glass_rinse.cli export
```

工作台位于 `http://127.0.0.1:21810/`。 接口说明见 `/docs`。Docker 以外可安装 `requirements.txt` 并设置 `PYTHONPATH=src`。不联网下载模型或样本。演练样本由确定性程序合成，与任何真实客户、资产和生产记录无关。

## 交班

- 开线前几分钟的样品单独复核。
- 抽检名额按清洗头缺口优先且区分回水异常。
- 在预览中检查复核卡、模型留出验证和已安排数量。签发须传该预览指纹以及当前签发指纹。重复签发回读原凭证，旧版本与并行写入发生冲突时保留最新记录。
- `GET /api/profile` 查看隔离记录，`GET /api/model/audit` 查看训练与留出验证，`GET /api/tickets/{ticket}` 回查观测源。`GET /api/plan` 预览，`POST /api/plan/issue` 签发。`GET /api/export` 下载清单，`GET /api/compare?capacity=0` 回读额度变更在各区域的调入调出。单据依据显示测量扰动对预测的影响。
- 签发后用 `POST /api/execution/backfill` 回填现场实做（幂等键去重，只认已签发单位，累计不超签发安排，晚于截点的观测拒绝），`GET /api/execution` 查看实做与未执行数。班末 `POST /api/handoff/close` 封账并返回接班排台：未做完的单位按证据有效性与复验风险裁定继续占用、退回复核或释放，`GET /api/handoff` 回查历次封账报告。

[业务契约](docs/SPEC.md) · [模块与测试](docs/DEPTH.md) · [交班与回放](docs/OPERATIONS.md)
