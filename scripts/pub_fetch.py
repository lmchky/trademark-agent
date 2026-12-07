"""电子公告站取核定商品项（固化脚本）。

用法: pub_fetch.py <注册号> [输出图片路径]
流程: 清期号 -> 填注册号 -> 查询 -> 点查看 -> 新标签加载公告图 -> 截图
"""
import base64
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import websocket

sys.stdout.reconfigure(encoding="utf-8")
BASE = "http://127.0.0.1:9222"
REG = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else str(Path(__file__).resolve().parents[1] / "data" / f"pub_{REG}.png")


def j(url):
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.load(r)


def new_conn(target, timeout=90):
    ws = websocket.create_connection(target["webSocketDebuggerUrl"], timeout=timeout,
                                     max_size=120 * 1024 * 1024, suppress_origin=True)
    st = {"id": 0}

    def call(method, params=None):
        st["id"] += 1
        ws.send(json.dumps({"id": st["id"], "method": method, "params": params or {}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == st["id"]:
                return m

    def ev(js):
        r = call("Runtime.evaluate", {"expression": js, "returnByValue": True})
        if r.get("result", {}).get("exceptionDetails"):
            return {"__err": str(r["result"]["exceptionDetails"])[:300]}
        return r.get("result", {}).get("result", {}).get("value")

    return ws, call, ev


pub = [p for p in j(f"{BASE}/json") if p.get("type") == "page" and "pub.sbj" in (p.get("url") or "")][0]

# 刷新，避免上一次的 React 表单状态残留
_tmp = websocket.create_connection(pub["webSocketDebuggerUrl"], timeout=40,
                                   max_size=10 * 1024 * 1024, suppress_origin=True)
_tmp.send(json.dumps({"id": 1, "method": "Page.reload", "params": {}}))
time.sleep(1.5)
_tmp.close()
time.sleep(10)

ws, call, ev = new_conn(pub)


def mouse(x, y):
    for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
        call("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y, "button": "left",
                                          "buttons": 1 if typ == "mousePressed" else 0, "clickCount": 1})
        time.sleep(0.12)


def press(k, code, vk, mod=0):
    call("Input.dispatchKeyEvent", {"type": "keyDown", "key": k, "code": code, "modifiers": mod,
                                    "windowsVirtualKeyCode": vk})
    call("Input.dispatchKeyEvent", {"type": "keyUp", "key": k, "code": code, "modifiers": mod,
                                    "windowsVirtualKeyCode": vk})
    time.sleep(0.1)


def click_btn(text):
    box = ev(f"""(() => {{
      const bs = Array.from(document.querySelectorAll('button,span,div'))
        .filter(e => (e.textContent||'').replace(/\\s/g,'') === {json.dumps(text)});
      if (!bs.length) return null;
      const r = bs[0].getBoundingClientRect();
      return JSON.stringify({{x:r.x+r.width/2, y:r.y+r.height/2}});
    }})()""")
    if not box:
        return False
    b = json.loads(box)
    mouse(b["x"], b["y"])
    return True


# 关弹窗
for _ in range(3):
    if not click_btn("确定"):
        break
    time.sleep(0.8)
# 关预览层
for _ in range(2):
    if not click_btn("关闭"):
        break
    time.sleep(0.8)

# 1. 清期号
print("clear:", ev("""(() => {
  const e = document.querySelector('#basic_anncIssue');
  if (!e || !e.value) return 'empty';
  const wrap = e.closest('.ant-input-affix-wrapper') || e.parentElement;
  const icon = wrap.querySelector('.ant-input-clear-icon');
  if (!icon) return 'no icon';
  icon.dispatchEvent(new MouseEvent('mousedown', {bubbles:true}));
  icon.dispatchEvent(new MouseEvent('click', {bubbles:true}));
  return 'ok';
})()"""))
time.sleep(0.7)
print("issue:", repr(ev("document.querySelector('#basic_anncIssue').value")))

# 2. 填注册号（真实鼠标点击）
box = ev("(() => { const e=document.querySelector('#basic_regNo'); const r=e.getBoundingClientRect(); return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()")
b = json.loads(box)
mouse(b["x"], b["y"])
time.sleep(0.5)
if ev("document.activeElement ? document.activeElement.id : ''") != "basic_regNo":
    ev("document.querySelector('#basic_regNo').focus()")
    time.sleep(0.3)
press("a", "KeyA", 65, 2)
press("Backspace", "Backspace", 8)
call("Input.insertText", {"text": REG})
time.sleep(0.8)
print("reg:", repr(ev("document.querySelector('#basic_regNo').value")))

# 3. 查询
click_btn("查询")
time.sleep(9)
rows = ev("""(() => Array.from(document.querySelectorAll('table tbody tr')).map(r =>
  Array.from(r.querySelectorAll('td')).map(c=>(c.innerText||'').trim().replace(/\\s+/g,' ')).join(' | ')).join('\\n'))()""")
print("ROWS:", rows)

if not rows or "暂无数据" in str(rows) or not str(rows).strip():
    print("NO_DATA")
    ws.close()
    sys.exit(0)

page_no = re.search(r"(\d{3,5})", str(rows))
print("annc_issue:", page_no.group(1) if page_no else "?")

# 4. 点查看
pos = ev("""(() => {
  const tr = document.querySelector('table tbody tr');
  const tds = tr.querySelectorAll('td');
  const d = tds[tds.length-1].querySelector('div[style*="pointer"]');
  if (!d) return null;
  const r = d.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2});
})()""")
if pos:
    p = json.loads(pos)
    mouse(p["x"], p["y"])
time.sleep(8)

src = ev("(() => { const i=document.querySelector('.pdf-preview img'); return i ? i.src : null; })()")
print("IMG:", src)
ws.close()
if not src:
    sys.exit(0)

# 5. 新标签加载图片并截图
ver = j(f"{BASE}/json/version")
bws = websocket.create_connection(ver["webSocketDebuggerUrl"], timeout=60,
                                  max_size=60 * 1024 * 1024, suppress_origin=True)
bws.send(json.dumps({"id": 1, "method": "Target.createTarget", "params": {"url": src}}))
while True:
    m = json.loads(bws.recv())
    if m.get("id") == 1:
        break
tid = m["result"]["targetId"]
bws.close()
time.sleep(6)

imgt = [p for p in j(f"{BASE}/json") if p.get("type") == "page" and ".jpg" in (p.get("url") or "")]
if not imgt:
    print("no img tab")
    sys.exit(0)
w2, c2, e2 = new_conn(imgt[0])
c2("Emulation.setDeviceMetricsOverride", {"width": 1000, "height": 1450,
                                          "deviceScaleFactor": 1, "mobile": False})
time.sleep(1)
r = c2("Page.captureScreenshot", {"format": "png"})
d = r.get("result", {}).get("data")
if d:
    with open(OUT, "wb") as f:
        f.write(base64.b64decode(d))
    print("SAVED", OUT, round(os.path.getsize(OUT) / 1024), "KB")
w2.close()

# 关闭图片标签
bws2 = websocket.create_connection(ver["webSocketDebuggerUrl"], timeout=30,
                                   max_size=10 * 1024 * 1024, suppress_origin=True)
bws2.send(json.dumps({"id": 1, "method": "Target.closeTarget", "params": {"targetId": tid}}))
bws2.close()
print("DONE")
