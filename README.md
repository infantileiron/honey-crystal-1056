# 松蜜仓·结晶批次复温分流

松蜜仓的 8 人收货组按瓶底晶层分流入库批次。强偏态的晶粒尺寸常被当成异常，跨花源比较容易误判，复温筐还常为弱证据批次留位。本服务综合留样测项估计可逆结晶倾向，再给复温台和质检台发出分流单。

## 业务流程

1. 06:55 导出 crystal_intake_W06.csv，区分既往盲评批次与当班待检。
2. 07:05 核对花源和显微散射记录，确认瓶底测试使用统一拍摄倍率。
3. 07:15 按供应批周隔离留出集，仅在训练批周拟合 Yeo–Johnson 变换。
4. 07:25 MH-01 预测偏向可逆结晶，入 65 千克当班模拟复温筐。
5. 07:30 MH-02 倾向持留质检，MH-03 有超出历史支持域的明显大晶粒。
6. 07:35 MH-04 的花源缺少历史参照，单独生成补样任务。
7. 07:45 值班主管核对筐内重量与复检证据后将同一版本分流单交给仓库和质检。

对晶粒尺寸、散射浊度、瓶底晶层比例与显微均匀度做 Yeo–Johnson 幂变换与标准化，再用协方差自动收缩的 LDA 区分盲评确认的两类。按供应批周留出并报告平衡准确率、Brier 分与训练组花源范围；置信度、证据范围和复温容量分别控制下游去向。

## 启动

```sh
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19541/healthz
```

示例配置启用模拟数据，适用于 localhost。API 文档位于
`http://127.0.0.1:19541/docs`。Python 必须为 **3.11.2**。
五个服务使用同一套 Compose，FastAPI 和计算 worker 共用 Python 镜像，
NGINX 提供本机 HTTP 入口，PostgreSQL 保存数据版本、计算和签审，Redis 提供 worker 唤醒与登录限流。

| 角色 | 演示账号 | 操作 |
|---|---|---|
| analyst | analyst@demo.local | 上传 CSV，提交异步计算 |
| reviewer | reviewer@demo.local | 查看审计，复核签发或退回 |
| viewer | viewer@demo.local | 查看数据、结果及签发清单 |

密码均为 `Yangfan-demo-2026`。通过 `POST /api/auth/login` 取得 JWT，
其余业务请求设置 `Authorization: Bearer <token>`。
`docker compose exec -T backend python -m scripts.seed_demo` 可重复初始化演示账号和快照。
独立部署时更新 `JWT_SECRET`、`DB_PASSWORD`，并将 `SEED_DEMO` 设为 `false`。

## 接口

| 流程 | 请求 |
|---|---|
| 读取字段与业务说明 | `GET /api/profile` |
| 读取样本版本和记录 | `GET /api/datasets`、`GET /api/datasets/{dataset_id}/rows` |
| 导入版本 | `POST /api/datasets`，请求体 UTF-8 CSV，头 `Content-Type: text/csv` 与 `X-Dataset-Name` |
| 更正历史测项或盲评标签 | `POST /api/datasets/{dataset_id}/corrections`，JSON 为 `{"case_id":"MH-H016","changes":{"review_label":"hold"},"note":"复核盲评标签","recalculate":true}`；查阅 `GET /api/datasets/{dataset_id}/corrections` |
| 提交计算 | `POST /api/runs`，JSON 为 `{"dataset_id":"…","options":{}}` |
| 轮询实算和查阅交接清单 | `GET /api/runs/{run_id}`、`GET /api/plans/{run_id}` |
| 记录复核 | `POST /api/plans/{run_id}/review`，JSON 为 `{"decision":"approved","note":"已核对明细"}`，退回用 `returned` |
| 导出已签发的工作清单 | `GET /api/plans/{run_id}/export` |

数据导入按内容哈希去重。CSV 须包含下列字段和唯一的 `case_id`。
`cohort` 接受 `history`（参考或训练）和 `candidate`（待计算）。

### 更正与版本

更正按原批号 `case_id` 追加一个新版本，只允许改四个显微测项和 `review_label`；
`supply_week` 等批周归属不可更改。新版本按版本链继承同一套盲评底档，旧版本的草单在大版本
更新后不能再签发，但已签发清单的筐位继续占用。

更正落在留出批周时，`effect` 为 `recompute_scores`，`recalculate` 为
`{"mode":"recompute","prior_run_id":…}`：沿用原拟合模型和原预测，仅重算评分。
更正落在训练批周时，`effect` 为 `refit_model`，`recalculate` 为
`{"mode":"refit","prior_run_id":…}`：按新证据重拟模型并按新模型重排待签批次的筐位。
若把训练批周的更正交给 `recompute`，计算会直接失败，避免沿用过期模型。

### 筐位与签发

签发以单个批次为单位预占筐位（`basket_reservations`），同一 `case_id` 只计一次质量：
重排后的新草单再签已签发批次不会重复扣容量。并发签发在筐级事务锁下判定，超筐的签发返回
409 并附带 `X-Basket-Capacity-KG`／`X-Basket-Occupied-KG`／`X-Basket-Requested-KG`；
审批与预占在同一事务内，冲突时整体回滚，不会留下无容量的签发记录。
`GET /api/plans/{run_id}` 的 `basket_ledger` 展示容量、已占、余量与已签批号。

| 字段 | 类型 |
|---|---|
| `supply_week` | category |
| `floral` | category |
| `grain_um` | number |
| `scattering` | number |
| `layer_percent` | number |
| `uniformity` | number |
| `mass_kg` | number |
| `review_label` | optional_category |

## 模型参数

- `confidence_floor` 最小单类概率，范围 0.5–0.999，默认 0.72。
- `basket_kg` 当班复温筐容量，正数，默认 65 千克。
- `mode` 计算模式：`full`（默认，重新拟合）、`recompute`（沿用 `prior_run_id` 的模型与原预测，
  只重算评分）、`refit`（按 `prior_run_id` 的留出划分重拟模型并重排筐位）。后两者必须带
  同源底档的 `prior_run_id`。

计算状态为 `queued`、`running`、`succeeded`、`failed`。
计算失败通过 run 的 `error` 返回，修正输入后可提交新 run。
种子由 `backend/src/business/demo.py` 生成，模型拟合与业务分流位于 `backend/src/business/`。
底层 API、存储和签审在 `backend/src/`，镜像启动与演示数据初始化位于 `backend/`。
本地开发可在 `backend/` 下安装 `requirements.txt`，设置 Compose 中的四个连接及认证变量并运行
`uvicorn src.main:app` 和 `python -m src.worker`。

停止栈用 `docker compose down`。项目采用 [MIT](LICENSE)。
