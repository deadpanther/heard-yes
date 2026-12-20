"""Toolset base: public methods decorated with @tool become Claude tools.

Each tool method takes one pydantic model argument; its JSON schema is the tool's
input_schema and it validates the model's input before the method runs.
"""

import inspect
import json
import logging
from collections.abc import Callable
from typing import Any, get_type_hints

from pydantic import BaseModel, ValidationError
from app.ehr.port import EhrError
from app.profiles import active as business
from app.workflows.models import WorkflowError

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """Expected failure whose message is safe to show the model (e.g. 'slot taken')."""


def tool(description: str) -> Callable:
    def decorate(fn: Callable) -> Callable:
        fn.__tool_description__ = description
        return fn
    return decorate


def reword_schema(schema: dict, profile) -> None:
    """Descriptions and default texts of a JSON schema, in the business's words (in place)."""
    for key, value in schema.items():
        if key in ("description", "default") and isinstance(value, str):
            schema[key] = profile.reword(value)
        elif isinstance(value, dict):
            reword_schema(value, profile)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    reword_schema(item, profile)


class Toolset:
    def _enabled(self, name: str) -> bool:
        """Override to hide tools per configuration."""
        return True

    def _input_model(self, name: str, model: type[BaseModel]) -> type[BaseModel]:
        """Override to give a tool another input model for the configured business."""
        return model

    def _tools(self) -> dict[str, tuple[Callable, type[BaseModel], str]]:
        found = {}
        for name, fn in inspect.getmembers(type(self), inspect.isfunction):
            description = getattr(fn, "__tool_description__", None)
            if description and self._enabled(name):
                hints = {k: v for k, v in get_type_hints(fn).items() if k != "return"}
                (model,) = hints.values()
                found[name] = (fn, self._input_model(name, model), description)
        return found

    def definitions(self) -> list[dict]:
        """Tool definitions in the configured business's words, without inputs it doesn't use."""
        profile, definitions = business(), []
        for name, (_, model, description) in sorted(self._tools().items()):
            schema = model.model_json_schema()
            schema.pop("title", None)
            properties = schema.get("properties", {})
            for hidden in profile.hidden_fields & properties.keys():
                del properties[hidden]
                if hidden in schema.get("required", []):
                    schema["required"].remove(hidden)
            for prop in properties.values():
                prop.pop("title", None)
                reword_schema(prop, profile)
            definitions.append({"name": name, "description": profile.reword(description), "input_schema": schema})
        return definitions

    def handles(self, name: str) -> bool:
        return name in self._tools()

    def execute(self, name: str, raw_input: Any) -> tuple[str, bool]:
        """Run a tool. Returns (content, is_error); never raises."""
        tools = self._tools()
        if name not in tools:
            return f"Unknown tool: {name}", True
        fn, model, _ = tools[name]
        profile = business()
        try:
            args = model.model_validate(raw_input)
            return json.dumps(profile.strip_hidden(fn(self, args)), default=str), False
        except ValidationError as e:
            return f"Invalid input: {e.errors(include_url=False)}", True
        except WorkflowError as e:
            return profile.reword(str(e)), True
        except ToolError as e:
            return profile.reword(str(e)), True
        except EhrError as e:
            return profile.reword(f"{e} Don't claim a change succeeded or that nothing changed. "
                                  "Re-read appointments before retrying; offer clinic staff help if the result is uncertain."), True
        except Exception:
            logger.exception("Tool %s failed", name)
            return "Internal error while running this tool. Apologize and offer to escalate.", True
