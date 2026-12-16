from feishu_ops.skills.contracts import ExecutiveReport, SkillDefinition


definition = SkillDefinition(
    name="executive_report",
    version="1.0.0",
    output_model=ExecutiveReport,
    prompt_prefix=(
        "你是 AI 运营总监，请生成老板经营简报。输出 summary、highlights、"
        "recommendations 三个字段，内容必须引用输入中的指标。"
    ),
)
