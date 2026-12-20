"""
通知设置相关 Pydantic 模型
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class NotificationSettings(BaseModel):
    merge_push: bool = Field(default=True, description="同一股票多条同时触发合并为一条")
    quiet_hours: str = Field(default="12:30-15:00", description="静默时段，格式 HH:MM-HH:MM")
    smart_denoise: bool = Field(default=True, description="密集触发后自动建议放宽阈值或暂停")
    daily_digest: bool = Field(default=False, description="每日摘要模式（盘中不推送，收盘发汇总）")

    @field_validator("quiet_hours")
    @classmethod
    def validate_quiet_hours(cls, value: str) -> str:
        parts = value.split("-")
        if len(parts) != 2:
            raise ValueError("quiet_hours 格式应为 HH:MM-HH:MM")
        for part in parts:
            hhmm = part.strip().split(":")
            if len(hhmm) != 2 or not all(p.isdigit() for p in hhmm):
                raise ValueError("quiet_hours 格式应为 HH:MM-HH:MM")
            hour, minute = int(hhmm[0]), int(hhmm[1])
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError("quiet_hours 时间超出有效范围")
        return value.strip()
