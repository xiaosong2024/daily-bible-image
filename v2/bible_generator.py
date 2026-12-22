# -*- coding: utf-8 -*-
"""
已废弃：V2 不再通过适配层调用 V1。

V2 现在使用自己的独立图片生成模块：
    v2/daily_bible.py

V2 的编排入口：
    v2/run_v2.py

本文件可以安全删除，不应再被 run_v2.py 或其他 V2 模块导入。
"""

raise ImportError(
    "bible_generator.py 已废弃。V2 已改为使用独立的 v2/daily_bible.py，"
    "请不要导入本模块。"
)
