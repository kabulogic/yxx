from feishu_ops.skills.contracts import SkillDefinition, ViolationOutput


definition = SkillDefinition(
    name="violation_tracking",
    version="1.0.0",
    output_model=ViolationOutput,
    prompt_prefix=(
        "请执行 violation tracking 分析。输出 alerts，每项包含 subject_id、risk_level、"
        "violation_type、evidence、action、owner、due_at 和 realtime。"
    ),
)
