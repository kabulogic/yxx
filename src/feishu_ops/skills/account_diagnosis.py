from feishu_ops.skills.contracts import AccountDiagnosisOutput, SkillDefinition


definition = SkillDefinition(
    name="account_diagnosis",
    version="1.0.0",
    output_model=AccountDiagnosisOutput,
    prompt_prefix=(
        "请执行账号 diagnosis。针对异常账号输出 diagnoses，每项包含 account_id、problem、"
        "evidence、actions、owner 和 expected_metric。"
    ),
)
