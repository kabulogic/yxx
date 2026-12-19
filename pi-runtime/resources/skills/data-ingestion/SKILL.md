# data-ingestion

## Purpose

Understand CSV and image Artifacts, map their business meaning, and persist canonical records.

## Inputs

- `artifact_id`
- `operator_id`
- `business_date` when known
- `team_id` when known
- the user's message and conversation context

## Workflow

1. Call `inspect_artifact`.
2. Call `understand_artifact` with the expected data topic when the user provided one.
3. Identify the data group from content and evidence.
4. Map columns and image fields to semantic fields without requiring fixed column names.
5. Preserve evidence and confidence for every model-extracted field.
6. Ask for confirmation when the data group, date, team, or key field is ambiguous.
7. Call `persist_canonical_data` after schema and authorization checks pass.

## Rules

- Use `operator_id` from the Feishu request for every Tool call.
- Keep raw files in Artifact storage and retain only references and summaries in the Session.
- Do not invent missing values.
- Return a concise user-facing status. Keep parser details and intermediate values in the run record.
