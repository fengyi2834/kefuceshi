客服实验台（cs_lab）
==================

本目录是从主项目复制出的「仅客服」最小应用，用于单独调试，不影响上级目录 app.py（默认仍用 7860 端口）。

内容与依赖
-----------
- app.py           独立 Flask：/ 、/cs/chat 、/cs/handoff 、/cs/report 、/cs/review/apply 、/healthz
- wechat_official.py  微信公众号服务器 URL（明文模式）：GET/POST /wx/callback
- customer_service.py 、project_settings.py  （与主项目同版本副本）
- knowledge_base/  知识库（副本）
- static/          样式与脚本（app.js 已改为仅 kb / cslog / cs 三个视图）
- web_runs/        本实验台专用 SQLite：sales_cs.sqlite（与主项目 web_runs 分离）
- tests/           单元测试（已去掉对 leads_pipeline 的依赖）

运行
----
在「cs_lab」目录下执行（可使用上级 .venv）：

  cd cs_lab
  ..\.venv\Scripts\pip install -r requirements.txt
  ..\.venv\Scripts\python app.py

浏览器打开：http://127.0.0.1:8787

端口可通过环境变量 PORT 修改。

配置
----
优先读取本目录下的 local_settings.json；若没有，可复制上级项目的 local_settings.json 到本目录。

数据库默认写入：cs_lab/web_runs/sales_cs.sqlite（相对 project_settings 中 cs_db_path 未改时）。

微信公众号（明文模式）
----------------------
1. 部署到公网 HTTPS 域名（微信公众平台「服务器配置」要求 HTTPS；本机 127.0.0.1 不可直接填）。
2. 在 local_settings.json 增加 wechat_token（与公众平台「Token」字段一致），或设置环境变量 WECHAT_TOKEN。
3. 公众平台「服务器 URL」填：https://你的域名/wx/callback ；消息加解密方式选「明文模式」。
4. 会话 id 为 wx-{openid}，与网页端会话分离；仍复用同一套 cs_api_key / 知识库与 chat_once。

主项目
------
上级「潜在用户\AI 2」中的 app.py、templates、web_runs 均未修改；可同时运行主项目（7860）与本实验台（8787）。
