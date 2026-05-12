# AI 客服测试、灰度与部署

## 1. 上线前最小测试集

每次发版至少执行下面几类检查：

1. 结构化知识库回归
   - FAQ 文件可正常加载
   - 相似问法数量符合预期
   - 人工回流条目可被再次检索到
2. 业务系统查询回归
   - 订单号命中订单记录
   - 工单号命中工单记录
   - 查不到记录时能提示补充订单号 / 手机号 / 工单号
3. 未命中闭环回归
   - 知识库未命中会进入 `missed_questions`
   - 转人工会自动记录到未命中队列
   - 人工修订后会写回 `knowledge_base/faq_manual_additions.json`

执行命令：

```powershell
& 'C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe' -m unittest discover -s tests -v
```

## 2. 灰度发布建议

### 阶段 A：内部验证

- 仅内部销售 / 客服使用
- `CS_ROLLOUT_PERCENT=100`
- 人工重点看三类问题：报价、售后、订单查询

### 阶段 B：小流量灰度

- 对外开放前先把 `CS_ROLLOUT_PERCENT` 调到 `10`
- 允许特定会话 ID 直接进入灰度：`CS_ROLLOUT_ALLOWLIST=conv-a,conv-b`
- 每天复盘：
  - 未命中数量
  - 高频 miss reason
  - 转人工率
  - 需要新增的 FAQ

### 阶段 C：扩大到 30% / 50% / 100%

- 每提升一档流量，先观察 1 到 2 天
- 连续观察以下指标：
  - `knowledge_gap` 是否持续下降
  - `service_lookup_missing` 是否暴露系统对接短板
  - 人工修订条目是否持续回流并被再次命中

## 3. 生产部署建议

### 配置项

建议至少配置这些环境变量或写入 `local_settings.json`：

- `OPENAI_API_KEY`
- `OPENAI_BASE_URL`
- `OPENAI_MODEL`
- `CS_MODEL`
- `CS_KB_DIR`
- `CS_ROLLOUT_PERCENT`
- `CS_ROLLOUT_ALLOWLIST`
- `ADMIN_ACCESS_TOKEN`

### Docker 部署

构建镜像：

```powershell
docker build -t ai-cs-app .
```

运行容器：

```powershell
docker run --rm -p 7860:7860 `
  -e OPENAI_API_KEY=your_key `
  -e OPENAI_BASE_URL=https://api.openai.com/v1 `
  -e OPENAI_MODEL=gpt-4o-mini `
  -e CS_MODEL=gpt-4o-mini `
  -e CS_ROLLOUT_PERCENT=10 `
  -e ADMIN_ACCESS_TOKEN=replace_me `
  ai-cs-app
```

### 反向代理建议

- 在 Nginx / 网关层限制管理页访问来源
- `/cs/report`、`/cs/review/apply` 建议只给内网或管理员
- 保留应用层的 `ADMIN_ACCESS_TOKEN` 校验

## 4. 知识运营节奏

建议固定每周做一次知识回流：

1. 打开“客服记录”页查看未命中队列
2. 对高频问题补标准回答
3. 写回 `faq_manual_additions.json`
4. 用测试集回归
5. 再扩大灰度比例

## 5. MySQL 切换说明

当前这次改造先把客服主链路支持成 SQLite / MySQL 双后端，覆盖：

- `conversations`
- `messages`
- `handoff_tickets`
- `missed_questions`
- `app_state_payloads`（用于承接原先仍写在 JSON 文件中的应用状态）

原先这些 JSON 状态现在会优先写入 `app_state_payloads`：

- `prediction_history`
- `lead_followups`
- `auto_config`
- `auto_state`
- `auto_alerts`
- `api_source_config`

### `local_settings.json` 示例

```json
{
  "cs_db_backend": "mysql",
  "cs_db_host": "127.0.0.1",
  "cs_db_port": "3306",
  "cs_db_user": "root",
  "cs_db_password": "replace_me",
  "cs_db_name": "ai_customer_service",
  "cs_db_charset": "utf8mb4"
}
```

如果继续用 SQLite，可以保留：

```json
{
  "cs_db_backend": "sqlite",
  "cs_db_path": "web_runs/sales_cs.sqlite"
}
```

### 从旧 SQLite 迁移到 MySQL

先配置好上面的 MySQL 参数，再执行：

```powershell
& 'C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe' scripts\migrate_cs_sqlite_to_mysql.py
```

如果源 SQLite 文件不在默认位置：

```powershell
& 'C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe' scripts\migrate_cs_sqlite_to_mysql.py --sqlite-path web_runs\sales_cs.sqlite
```

迁移完成后，重启服务即可让客服聊天记录、转人工和未命中队列改走 MySQL。

### 迁移剩余 JSON 状态

```powershell
& 'C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe' scripts\migrate_app_json_state_to_mysql.py
```

这个脚本会把 `web_runs` 目录下原先的预测历史、线索跟进、自动任务状态和 API 线索源配置写入 MySQL 的 `app_state_payloads` 表。
