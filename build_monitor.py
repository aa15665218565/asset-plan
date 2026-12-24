#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 monitor.json 注入 monitor_template.html，生成 monitor.html"""
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "monitor.json"), encoding="utf-8") as f:
    data = json.load(f)
with open(os.path.join(BASE, "monitor_template.html"), encoding="utf-8") as f:
    tpl = f.read()

payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
new_tpl, n = re.subn(r"const FALLBACK_DATA = [\s\S]*?;\n",
                     lambda _m: "const FALLBACK_DATA = " + payload + ";\n", tpl, count=1)
assert n == 1, "未找到 FALLBACK_DATA 定义"
with open(os.path.join(BASE, "monitor.html"), "w", encoding="utf-8") as f:
    f.write(new_tpl)
with open(os.path.join(BASE, "monitor_template.html"), "w", encoding="utf-8") as f:
    f.write(new_tpl)
print("monitor.html 已生成，字节数：", len(new_tpl.encode("utf-8")))
