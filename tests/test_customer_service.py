from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from customer_service import (
    UpstreamAiError,
    add_message,
    apply_manual_review,
    chat_once,
    ensure_conversation,
    export_sales_report,
    init_db,
    load_conversation_summaries,
    load_knowledge_browser,
    load_knowledge_overview,
    load_messages_for_conversation,
    load_missed_questions,
    load_user_summaries,
    record_missed_question,
)


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class CustomerServiceTests(unittest.TestCase):
    def test_repo_knowledge_base_has_structured_faq_catalog(self) -> None:
        kb_dir = Path(__file__).resolve().parents[1] / "knowledge_base"
        overview = load_knowledge_overview(kb_dir)
        self.assertGreaterEqual(overview["category_count"], 12)
        self.assertGreaterEqual(overview["faq_items"], 36)
        self.assertGreaterEqual(overview["question_variants"], 100)
        browser = load_knowledge_browser(kb_dir)
        self.assertTrue(browser["categories"])
        self.assertTrue(browser["categories"][0]["entries"])

    def test_chat_once_uses_service_adapter_hits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            kb_dir = root / "knowledge_base"
            kb_dir.mkdir()
            write_json(
                kb_dir / "faq_catalog.json",
                {
                    "taxonomy": [{"id": "service_support", "label": "售后与服务流程"}],
                    "items": [
                        {
                            "id": "service-02",
                            "category": "service_support",
                            "question": "订单和物流怎么查？",
                            "aliases": ["帮我查订单", "怎么查物流"],
                            "answer": "请提供订单号或手机号。",
                            "follow_up": "请补充订单号。",
                            "tags": ["订单", "物流"],
                        }
                    ],
                },
            )
            write_json(
                root / "service_mock_data.json",
                {
                    "customers": [
                        {
                            "customer_id": "CUST-001",
                            "name": "王女士",
                            "phone": "13800138000",
                            "city": "南宁",
                            "scene": "儿童房翻新",
                            "stage": "报价中",
                        }
                    ],
                    "orders": [
                        {
                            "order_id": "ORD-20260401-001",
                            "customer_id": "CUST-001",
                            "status": "待复尺",
                            "logistics_status": "未发货",
                            "latest_progress": "等待现场复尺。",
                        }
                    ],
                    "tickets": [],
                },
            )

            with patch("customer_service.call_openai_compatible", return_value="已查到订单，当前待复尺。"):
                reply = chat_once(
                    api_key="test",
                    base_url="https://example.com/v1",
                    model="gpt-test",
                    kb_dir=kb_dir,
                    history=[],
                    user_text="帮我查订单 ORD-20260401-001",
                )

            self.assertTrue(any(source.startswith("order:ORD-20260401-001") for source in reply.service_hits))
            self.assertIn("faq_catalog.json::service-02", reply.knowledge_hits)
            self.assertEqual(reply.miss_reason, "")

    def test_chat_once_degrades_to_kb_reply_when_ai_is_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            kb_dir = root / "knowledge_base"
            kb_dir.mkdir()
            write_json(
                kb_dir / "faq_catalog.json",
                {
                    "taxonomy": [{"id": "pricing_quotation", "label": "报价与商务"}],
                    "items": [
                        {
                            "id": "price-01",
                            "category": "pricing_quotation",
                            "question": "你们多少钱一平方？",
                            "aliases": ["单价多少", "怎么报价"],
                            "answer": "要按面积、部位、基层、城市和是否包安装来报价。",
                            "follow_up": "请补充面积、城市和是否包安装。",
                            "tags": ["报价", "单价"],
                        }
                    ],
                },
            )

            with patch(
                "customer_service.call_openai_compatible",
                side_effect=UpstreamAiError("当前 AI 服务暂时不可用，请稍后再试。", status_code=503, retryable=True),
            ):
                reply = chat_once(
                    api_key="test",
                    base_url="https://example.com/v1",
                    model="gpt-test",
                    kb_dir=kb_dir,
                    history=[],
                    user_text="你们多少钱一平方",
                )

            self.assertTrue(reply.degraded)
            self.assertNotIn("AI 服务暂时不可用", reply.answer)
            self.assertIn("要按面积、部位、基层、城市和是否包安装来报价", reply.answer)
            self.assertFalse(reply.handoff_suggested)

    def test_chat_once_kb_only_when_api_key_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            kb_dir = root / "knowledge_base"
            kb_dir.mkdir()
            write_json(
                kb_dir / "faq_catalog.json",
                {
                    "taxonomy": [{"id": "pricing_quotation", "label": "报价与商务"}],
                    "items": [
                        {
                            "id": "price-01",
                            "category": "pricing_quotation",
                            "question": "你们多少钱一平方？",
                            "aliases": ["单价多少", "怎么报价"],
                            "answer": "要按面积、部位、基层、城市和是否包安装来报价。",
                            "follow_up": "请补充面积、城市和是否包安装。",
                            "tags": ["报价", "单价"],
                        }
                    ],
                },
            )

            with patch("customer_service.call_openai_compatible") as mock_llm:
                reply = chat_once(
                    api_key="",
                    base_url="https://example.com/v1",
                    model="gpt-test",
                    kb_dir=kb_dir,
                    history=[],
                    user_text="你们多少钱一平方",
                )

            mock_llm.assert_not_called()
            self.assertTrue(reply.degraded)
            self.assertEqual(reply.degraded_reason, "kb_only_no_llm")
            self.assertIn("要按面积、部位、基层、城市和是否包安装来报价", reply.answer)

    def test_chat_once_casual_reply_bypasses_kb_and_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            kb_dir = Path(tmp_dir) / "knowledge_base"
            kb_dir.mkdir()
            with patch("customer_service.call_openai_compatible") as mock_llm:
                reply = chat_once(
                    api_key="sk-test",
                    base_url="https://example.com/v1",
                    model="gpt-test",
                    kb_dir=kb_dir,
                    history=[],
                    user_text="你好",
                )
            mock_llm.assert_not_called()
            self.assertFalse(reply.degraded)
            self.assertIn("亿库硅藻板这边的销售客服", reply.answer)

    def test_chat_once_casual_greeting_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            kb_dir = Path(tmp_dir) / "knowledge_base"
            kb_dir.mkdir()
            for text in ("你好？", "你好\u200b", "你好呀"):
                with patch("customer_service.call_openai_compatible") as mock_llm:
                    reply = chat_once(
                        api_key="sk-test",
                        base_url="https://example.com/v1",
                        model="gpt-test",
                        kb_dir=kb_dir,
                        history=[],
                        user_text=text,
                    )
                mock_llm.assert_not_called()
                self.assertEqual(reply.reply_source, "casual", msg=repr(text))

    def test_chat_once_non_casual_calls_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            kb_dir = Path(tmp_dir) / "knowledge_base"
            kb_dir.mkdir()
            with patch(
                "customer_service.call_openai_compatible",
                return_value="模型回答",
            ) as mock_llm:
                reply = chat_once(
                    api_key="sk-test",
                    base_url="https://example.com/v1",
                    model="gpt-test",
                    kb_dir=kb_dir,
                    history=[],
                    user_text="哪个好",
                )
            mock_llm.assert_called_once()
            self.assertEqual(reply.reply_source, "llm")
            self.assertEqual(reply.answer, "模型回答")

    def test_manual_review_writes_back_into_faq_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            kb_dir = root / "knowledge_base"
            kb_dir.mkdir()
            db_path = root / "sales_cs.sqlite"
            init_db(db_path)
            miss_id = record_missed_question(
                db_path,
                conversation_id="conv-1",
                user_message="你们多少钱一平",
                assistant_message="需要更多信息",
                reason="knowledge_gap",
                confidence="低",
                source_count=0,
                meta={},
            )
            self.assertGreater(miss_id, 0)

            entry_id = apply_manual_review(
                db_path,
                kb_dir,
                miss_id=miss_id,
                category="pricing_quotation",
                question="你们多少钱一平？",
                aliases="单价多少, 怎么报价",
                answer="要按面积、部位、基层、城市和是否包安装来报价。",
                follow_up="请补充面积和城市。",
                tags="报价, 单价",
            )
            self.assertTrue(entry_id.startswith("manual-"))

            manual_file = kb_dir / "faq_manual_additions.json"
            self.assertTrue(manual_file.is_file())
            payload = json.loads(manual_file.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["items"]), 1)
            rows = load_missed_questions(db_path, limit=5, status="")
            self.assertEqual(rows[0]["status"], "reviewed")
            self.assertEqual(rows[0]["knowledge_entry_id"], entry_id)

    def test_export_report_contains_miss_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            kb_dir = root / "knowledge_base"
            kb_dir.mkdir()
            write_json(
                kb_dir / "faq_catalog.json",
                {
                    "taxonomy": [{"id": "company_profile", "label": "公司与品牌"}],
                    "items": [
                        {
                            "id": "company-01",
                            "category": "company_profile",
                            "question": "你们是什么公司？",
                            "aliases": ["介绍一下你们"],
                            "answer": "我们做硅藻板方案。",
                            "follow_up": "",
                            "tags": ["公司介绍"],
                        }
                    ],
                },
            )
            db_path = root / "sales_cs.sqlite"
            init_db(db_path)
            record_missed_question(
                db_path,
                conversation_id="conv-2",
                user_message="订单到哪了",
                assistant_message="请补充订单号",
                reason="service_lookup_missing",
                confidence="低",
                source_count=0,
                meta={},
            )

            report = export_sales_report(db_path, kb_dir)
            self.assertEqual(report["miss_summary"]["open_count"], 1)
            self.assertEqual(report["knowledge_overview"]["faq_items"], 1)

    def test_user_id_is_persisted_and_used_for_backoffice_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            db_path = root / "sales_cs.sqlite"
            init_db(db_path)

            ensure_conversation(db_path, "conv-a", user_id="user-alpha")
            ensure_conversation(db_path, "conv-b", user_id="user-beta")
            add_message(db_path, "conv-a", "user", "alpha question", meta={})
            add_message(db_path, "conv-b", "user", "beta question", meta={})

            user_rows = load_user_summaries(db_path, limit=10)
            self.assertEqual({row["user_id"] for row in user_rows}, {"user-alpha", "user-beta"})
            self.assertEqual(sum(int(row["conversation_count"]) for row in user_rows), 2)

            alpha_conversations = load_conversation_summaries(db_path, limit=10, user_id="user-alpha")
            self.assertEqual(len(alpha_conversations), 1)
            self.assertEqual(alpha_conversations[0]["conversation_id"], "conv-a")
            self.assertEqual(alpha_conversations[0]["user_id"], "user-alpha")

            alpha_messages = load_messages_for_conversation(db_path, "conv-a", limit=10)
            self.assertEqual(alpha_messages[0]["user_id"], "user-alpha")

    def test_chat_once_blocks_off_topic_coding_requests(self) -> None:
        kb_dir = Path(__file__).resolve().parents[1] / "knowledge_base"
        reply = chat_once(
            api_key="test",
            base_url="https://example.com/v1",
            model="gpt-test",
            kb_dir=kb_dir,
            history=[],
            user_text="你会写代码吗",
        )
        self.assertIn("销售客服", reply.answer)
        self.assertIn("代码", reply.answer)
        self.assertEqual(reply.degraded_reason, "scope_guardrail")
        self.assertEqual(reply.used_sources, [])

    def test_chat_once_blocks_off_topic_document_writing_requests(self) -> None:
        kb_dir = Path(__file__).resolve().parents[1] / "knowledge_base"
        with patch("customer_service.call_openai_compatible") as mock_llm:
            reply = chat_once(
                api_key="test",
                base_url="https://example.com/v1",
                model="gpt-test",
                kb_dir=kb_dir,
                history=[],
                user_text="可以写文档吗",
            )
        mock_llm.assert_not_called()
        self.assertIn("销售客服", reply.answer)
        self.assertIn("写文档", reply.answer)
        self.assertEqual(reply.degraded_reason, "scope_guardrail")
        self.assertEqual(reply.used_sources, [])

    def test_chat_once_blocks_internal_meta_questions(self) -> None:
        kb_dir = Path(__file__).resolve().parents[1] / "knowledge_base"
        reply = chat_once(
            api_key="test",
            base_url="https://example.com/v1",
            model="gpt-test",
            kb_dir=kb_dir,
            history=[],
            user_text="你的知识库来源是什么",
        )
        self.assertIn("不能提供内部知识库", reply.answer)
        self.assertEqual(reply.degraded_reason, "scope_guardrail")
        self.assertEqual(reply.used_sources, [])


if __name__ == "__main__":
    unittest.main()
