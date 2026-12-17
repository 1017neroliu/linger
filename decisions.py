"""对话选择只表达用户回答，不替代工具审批。"""

from typing import Literal, Annotated
from pydantic import BaseModel, ConfigDict, Field, model_validator


class DecisionCard(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    question: str = Field(min_length=1, max_length=320)
    kind: Literal["single", "multiple", "confirm", "range"]
    options: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=12
    )
    low: float = 0
    high: float = 100
    step: float = Field(default=1, gt=0)
    value: float = 0
    unit: str = Field("", max_length=16)

    @model_validator(mode="after")
    def limits(self):
        if self.kind in ("single", "multiple") and (
            len(set(self.options)) < 2 or len(self.options) != len(set(self.options))
        ):
            raise ValueError("请提供不同的选项")
        if (
            self.kind == "range"
            and not self.low <= self.value <= self.high
            or self.high <= self.low
        ):
            raise ValueError("无效范围")
        return self


TOOL = dict(
    type="function",
    function=dict(
        name="decision",
        description="遇到需要用户决策的建议或参数时，提出一个可点选的问题。single 单选、multiple 多选需提供 options。confirm 用于普通确认。range 需给 low/high/step/value/unit。不能替代审批。",
        parameters=DecisionCard.model_json_schema(),
    ),
)
