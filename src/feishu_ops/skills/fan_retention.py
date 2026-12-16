from feishu_ops.skills.contracts import RetentionOutput, SkillDefinition


definition = SkillDefinition(
    name="fan_retention",
    version="1.0.0",
    output_model=RetentionOutput,
    prompt_prefix=(
        "请执行 fan retention 分析。输出 tasks，每项包含 subject_id、risk_level、reason、"
        "script、prohibited 和 due_at。"
    ),
)
