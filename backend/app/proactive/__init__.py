# -*- coding: utf-8 -*-
"""主动服务最小闭环（对标 Intercom Fin proactive / Salesforce Triggered Agents）。

数据流：
    event_outbox（事件接入）
      → rules.evaluate（规则决定是否打扰）
      → proactive_cases（状态机 drafting → ready → pending_approval → sent / suppressed）
      → draft.generate（Agent 决定说什么，失败降级模板）
      → store.put_messages（写入会话，用户 /chat 可见「主动播报」）
      → contact_log（触达记录）+ contact_consents（退订）

入口：
    python -m backend.app.proactive.worker            # 单次 tick
    python -m backend.app.proactive.worker --loop     # 常驻
    python -m backend.app.proactive.selftest          # 自测

注：__init__ 不 import worker —— 避免 `python -m backend.app.proactive.worker`
触发 runpy 的「模块已提前导入」告警；worker 按需 `from . import worker` 或直接运行。
"""

from . import draft, models, rules

__all__ = ["draft", "models", "rules"]
