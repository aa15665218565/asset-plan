#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 data.json 注入 template.html，生成可独立打开的 index.html"""
import json
import os

BASE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(BASE, "data.json"), encoding="utf-8") as f:
    data = json.load(f)
with open(os.path.join(BASE, "template.html"), encoding="utf-8") as f:
    tpl = f.read()

payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
assert "__FALLBACK_DATA__" in tpl
html = tpl.replace("__FALLBACK_DATA__", payload, 1)
with open(os.path.join(BASE, "index.html"), "w", encoding="utf-8") as f:
    f.write(html)
print("index.html 已生成，字节数：", len(html.encode("utf-8")))
