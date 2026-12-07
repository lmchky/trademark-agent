"""CDP 公共封装：裸连接，不发 Runtime.enable（避免瑞数识别）。"""
import base64
import json
import urllib.request

import websocket

ENDPOINT = "http://127.0.0.1:9222"


class CDP:
    def __init__(self, page_url_match: str | None = None):
        tabs = json.loads(urllib.request.urlopen(f"{ENDPOINT}/json").read())
        pages = [t for t in tabs if t.get("type") == "page"]
        if page_url_match:
            pages = [t for t in pages if page_url_match in t.get("url", "")] or pages
        if not pages:
            raise RuntimeError("没有可用的页面标签")
        self.tab = pages[0]
        self.ws = websocket.create_connection(
            self.tab["webSocketDebuggerUrl"],
            max_size=100 * 1024 * 1024,
            suppress_origin=True,
        )
        self._id = 0

    def call(self, method: str, **params):
        self._id += 1
        self.ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def goto(self, url: str, wait: float = 3.0):
        import time
        self.call("Page.enable")
        self.call("Page.navigate", url=url)
        time.sleep(wait)

    def js(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    def shot(self, path: str):
        r = self.call("Page.captureScreenshot", format="png")
        with open(path, "wb") as f:
            f.write(base64.b64decode(r["data"]))
        return path

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
