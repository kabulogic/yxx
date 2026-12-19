from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from feishu_ops.tools.authorization import ToolAuthorization, ToolAuthorizationError, ToolContext


ToolHandler = Callable[[dict[str, Any], ToolContext], dict[str, Any]]


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    dataset: str
    action: str
    handler: ToolHandler


class ToolRegistry:
    def __init__(self, authorization: ToolAuthorization) -> None:
        self.authorization = authorization
        self._definitions: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"Tool already registered: {definition.name}")
        self._definitions[definition.name] = definition

    def invoke(
        self,
        name: str,
        payload: dict[str, Any],
        context: ToolContext,
    ) -> dict[str, Any]:
        definition = self._definitions.get(name)
        if definition is None:
            raise KeyError(f"unknown Tool: {name}")
        operator_id = payload.get("operator_id")
        if not isinstance(operator_id, str) or not operator_id:
            raise ToolAuthorizationError("operator_id is required")
        if operator_id != context.operator_id:
            raise ToolAuthorizationError("operator_id does not match authenticated context")
        self.authorization.require(context, definition.dataset, definition.action)
        return definition.handler(payload, context)
