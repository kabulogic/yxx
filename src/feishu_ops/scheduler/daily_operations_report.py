import json
from collections.abc import Callable
from datetime import date
from typing import Any

from feishu_ops.config import Settings
from feishu_ops.delivery.cards import _card
from feishu_ops.integrations.feishu.client import FeishuClient
from feishu_ops.integrations.model_gateway import ModelGateway
from feishu_ops.persistence.repositories import BatchRepository, SkillRunRepository
from feishu_ops.skills.contracts import ExecutiveReport


class DailyOperationsReport:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Any],
        feishu_client: FeishuClient,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.feishu_client = feishu_client

    async def run_for_date(self, report_date: date) -> int:
        with self.session_factory() as session:
            batches = BatchRepository(session).list_completed_for_date(report_date)
            runs = SkillRunRepository(session).list_by_batches([batch.batch_id for batch in batches])

        if not batches:
            return 0

        prompt = self._prompt(report_date, batches, runs)
        gateway = ModelGateway(self.settings)
        payload = await gateway.generate_json(
            prompt,
            None,
            ExecutiveReport.model_json_schema(),
            self.settings.model_name,
        )
        report = ExecutiveReport.model_validate(payload).model_dump(mode="json")
        card = _card(
            "老板经营决策日报",
            [
                f"日期：{report_date.isoformat()}",
                f"摘要：{report['summary']}",
                *[f"- {item}" for item in report["highlights"]],
                *[f"行动：{item}" for item in report["recommendations"]],
            ],
        )

        targets = self._targets()
        sent = 0
        for receive_id_type, receive_id in targets:
            await self.feishu_client.send_message(receive_id_type, receive_id, card)
            sent += 1
        return sent

    def _targets(self) -> list[tuple[str, str]]:
        targets: list[tuple[str, str]] = []
        if self.settings.feishu_management_chat_id:
            targets.append(("chat_id", self.settings.feishu_management_chat_id))
        targets.extend(
            ("open_id", item.strip())
            for item in self.settings.feishu_boss_open_ids.split(",")
            if item.strip()
        )
        return targets

    @staticmethod
    def _prompt(report_date: date, batches: list[Any], runs: list[Any]) -> str:
        data = {
            "report_date": report_date.isoformat(),
            "batches": [
                {
                    "batch_id": batch.batch_id,
                    "chat_id": batch.chat_id,
                    "operator_open_id": batch.operator_open_id,
                }
                for batch in batches
            ],
            "skill_runs": [
                {
                    "batch_id": run.batch_id,
                    "skill_name": run.skill_name,
                    "status": run.status,
                    "output": run.output,
                }
                for run in runs
                if run.status == "succeeded" and run.output
            ],
        }
        return (
            "请根据以下已完成批次和 Skill 输出，生成老板经营决策日报。"
            "只返回 JSON，必须包含 summary、highlights、recommendations 三个字段。"
            "摘要要说明经营状态，重点列出需要管理层关注的异常，行动建议要具体。\n\n"
            + json.dumps(data, ensure_ascii=False, default=str)
        )
