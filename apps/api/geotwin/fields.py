"""User-defined field schemas for asset types and inspection templates."""

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,59}$")
    label: str = Field(min_length=1, max_length=200)
    type: Literal["text", "number", "boolean", "date", "choice"] = "text"
    unit: str | None = Field(default=None, max_length=30)
    required: bool = False
    options: list[str] = Field(default_factory=list, max_length=200)
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _check(self) -> "FieldDef":
        if self.type == "choice" and not self.options:
            raise ValueError(f"'{self.label}' needs at least one option")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"'{self.label}' has a minimum above its maximum")
        return self


def unique_keys(fields: list[FieldDef]) -> list[FieldDef]:
    keys = [f.key for f in fields]
    if len(set(keys)) != len(keys):
        raise ValueError("Field keys must be unique")
    return fields


def validate_values(
    schema: list[Any], values: dict[str, Any], complete: bool = True
) -> dict[str, Any]:
    """Check values against a schema. Unknown keys are kept: imports may carry extra attributes."""
    errors = []
    for f in (FieldDef.model_validate(s) for s in schema):
        v = values.get(f.key)
        if v is None or v == "":
            if f.required and complete:
                errors.append(f"'{f.label}' is required")
            continue
        if f.type == "number":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                errors.append(f"'{f.label}' must be a number")
            elif (f.min is not None and v < f.min) or (f.max is not None and v > f.max):
                errors.append(f"'{f.label}' is outside its allowed range")
        elif f.type == "boolean" and not isinstance(v, bool):
            errors.append(f"'{f.label}' must be yes or no")
        elif f.type == "choice" and v not in f.options:
            errors.append(f"'{f.label}' must be one of: {', '.join(f.options)}")
        elif f.type == "date":
            try:
                date.fromisoformat(str(v))
            except ValueError:
                errors.append(f"'{f.label}' must be a date (YYYY-MM-DD)")
        elif f.type == "text" and not isinstance(v, str):
            errors.append(f"'{f.label}' must be text")
    if errors:
        raise ValueError("; ".join(errors))
    if len(values) > 500 or any(not re.fullmatch(r".{1,200}", str(k), re.DOTALL) for k in values):
        raise ValueError("Too many attributes or an attribute name is too long")
    return values
