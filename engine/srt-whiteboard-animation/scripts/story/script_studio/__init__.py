"""Script Studio：戏剧性故事创作六阶段流程（P1 仅契约骨架）。

模块划分（P1 交付）：
    contracts  —— 六阶段数据契约、数值范围校验、评分与通过判定（零外部依赖）
    prompts    —— 六阶段 Prompt 常量（纯字符串，不发请求）
    llm        —— ScriptLLM 适配层：复用现有 Provider.chat()，能力探测、截断检测、重试、调用日志

设计约束：
    - 本包不修改 story_schema.py，不改变现有 Provider 默认行为。
    - 最终 story.json 仍严格为 {"version","title","segments"} 三字段，由后续阶段的
      story_export 负责重建；本包的任何中间结构都不得直接写入 story.json。
    - contracts / prompts 不导入 story 包，确保可离线、无副作用地单测。
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
