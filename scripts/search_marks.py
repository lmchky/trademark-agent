"""近似检索：商标名 + 类别 → 在先商标清单（带类似群）。

原理（已逆向验证）：
  1. 检索页的「查询」按钮不发请求，只把参数写进 sessionStorage 并 window.open('/list')；
  2. /list 页面读 sessionStorage，POST /api/so/sim（URL 上带瑞数令牌 FECU）；
  3. 该接口直接返回结构化 JSON：regNum / intCls / similarGroup / appDate / appNameCn。

用法：
    python scripts/search_marks.py 金玺秘藏 16
    python scripts/search_marks.py --batch C009
"""
import base64
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cdp import CDP

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "search"
THUMB = ROOT / "data" / "thumb"
OUT.mkdir(parents=True, exist_ok=True)

HOME = "https://wcjs.sbj.cnipa.gov.cn/home"
LIST = "https://wcjs.sbj.cnipa.gov.cn/list"

GET_TOKEN = r"""
(() => {
  const es = performance.getEntriesByType('resource')
    .filter(e => e.name.includes('/api/so/sim'));
  return es.length ? es[es.length - 1].name : '';
})()
"""

POST_JS = r"""
(async (url, body) => {
  const r = await fetch(url, {method: 'POST', credentials: 'include',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const t = await r.text();
  try { return JSON.stringify(JSON.parse(t)); } catch (e) { return 'ERR|' + t.slice(0, 300); }
})
"""


def ensure_home(c: CDP):
    u = c.js("location.href") or ""
    if "wcjs.sbj.cnipa.gov.cn" in u and "sso" not in u:
        return True
    c.goto(HOME, 5)
    u = c.js("location.href") or ""
    return "wcjs.sbj.cnipa.gov.cn" in u


def get_token(c: CDP, name: str, cls) -> str:
    """进一次 /list 骗出一次真实请求，拿到带 FECU 的接口 URL。"""
    params = {"qw": 1, "qm": 1, "qt": ["5"], "intCls": str(cls),
              "similarGroup": "", "name": name, "imf": "", "img": ""}
    c.js("sessionStorage.setItem('params', "
         + json.dumps(json.dumps(params, ensure_ascii=False)) + ")")
    c.goto(LIST, 4)
    for _ in range(12):
        time.sleep(1.2)
        tok = c.js(GET_TOKEN)
        if tok:
            return tok
    return ""


def post(c: CDP, token: str, body: dict) -> dict:
    r = c.js(f"({POST_JS})({json.dumps(token)}, {json.dumps(body, ensure_ascii=False)})")
    if not r or r.startswith("ERR|"):
        return {"code": -1, "raw": r}
    try:
        return json.loads(r)
    except Exception:
        return {"code": -1, "raw": (r or "")[:300]}


def search(c: CDP, name: str, cls, max_pages: int = 6) -> dict:
    if not ensure_home(c):
        return {"error": "不在站点内（可能未登录）"}

    token = get_token(c, name, cls)
    if not token:
        return {"error": "拿不到接口令牌（FECU）", "class_no": cls, "name": name}

    base = {"qw": 1, "qm": 1, "qt": ["5"], "intCls": str(cls),
            "similarGroup": "", "name": name, "imf": "", "img": ""}
    rows, total = [], None
    for pg in range(1, max_pages + 1):
        d = post(c, token, {**base, "pageNum": pg, "pageSize": 50})
        if d.get("code") != 200:
            if not rows:
                return {"error": f"接口返回 {d.get('code')}: {d.get('msg')}",
                        "class_no": cls, "name": name}
            break
        data = d.get("data") or {}
        chunk = data.get("list") or []
        total = data.get("total", total)
        rows.extend(chunk)
        if not chunk or (total is not None and len(rows) >= int(total)):
            break
        time.sleep(0.6)

    # 精简字段（han/en/pinyin 用于判断近似程度，similarity 可能为空）
    recs = []
    for r in rows:
        groups = [g for g in (r.get("similarGroup") or "").split() if g]
        recs.append({"app_no": r.get("regNum"), "class_no": r.get("intCls"),
                     "groups": groups, "date": r.get("appDate"),
                     "applicant": r.get("appNameCn"),
                     "han": r.get("han"), "en": r.get("en"),
                     "pinyin": r.get("pinyin"),
                     "similarity": r.get("similarity"),
                     "img": r.get("smallImgUrl")})
    return {"name": name, "class_no": cls, "total": total,
            "count": len(recs), "records": recs}


def grab_thumbs(c, results: list, per_class: int = 12) -> int:
    """在已登录的页面内把缩略图抓成本地 jpg，供报告核验清单用。

    只抓每类前 per_class 件：报告核验清单最多列 8 件，抓全量既慢又容易失败。
    页面内并发 + 失败重试一次；拿不到就静默跳过，报告里那格显示破折号。
    """
    pairs = []
    seen = set()
    for r in results:
        for x in (r.get("records") or [])[:per_class]:
            no = x.get("app_no")
            if x.get("img") and no and no not in seen:
                seen.add(no)
                pairs.append([no, x["img"]])
    if not pairs:
        return 0

    THUMB.mkdir(parents=True, exist_ok=True)
    ok = 0
    for i in range(0, len(pairs), 8):
        chunk = pairs[i:i + 8]
        expr = """(async () => {
          const list = %s;
          const one = async ([no, u]) => {
            for (let k = 0; k < 2; k++) {
              try {
                const r = await fetch(u, {credentials: 'include'});
                if (!r.ok) continue;
                const buf = await (await r.blob()).arrayBuffer();
                const bytes = new Uint8Array(buf);
                let bin = '';
                for (let j = 0; j < bytes.length; j++) bin += String.fromCharCode(bytes[j]);
                return [no, btoa(bin)];
              } catch (e) { }
            }
            return [no, null];
          };
          const out = {};
          const res = await Promise.all(list.map(one));
          for (const [no, b] of res) out[no] = b;
          return out;
        })()""" % json.dumps(chunk, ensure_ascii=False)
        try:
            got = c.js(expr) or {}
        except Exception:                                    # noqa: BLE001
            continue
        for no, b64 in got.items():
            if not b64:
                continue
            try:
                (THUMB / f"{no}.jpg").write_bytes(base64.b64decode(b64))
                ok += 1
            except Exception:                                # noqa: BLE001
                pass
    return ok


def main():
    args = sys.argv[1:]
    c = CDP()
    c.call("Page.bringToFront")

    if args and args[0] == "--batch":
        cid = args[1]
        sfx = args[2] if len(args) > 2 else ""
        case = json.loads(next((ROOT / "data/cases").glob(f"{cid}*/case.json"))
                          .read_text(encoding="utf-8"))
        name = case["target_name"]
        classes = {str(f["class_no"]) for f in case.get("filings", [])}
        # 判类结果里可能多出 filings 之外的类，一并检索
        rp = ROOT / "data" / "runs" / f"{cid}{sfx}.route.llm.json"
        if rp.exists():
            try:
                rr = json.loads(rp.read_text(encoding="utf-8"))
                body = rr.get("result") or rr
                for cc in body.get("classes", []):
                    classes.add(str(cc["class_no"]))
            except Exception:
                pass
        classes = sorted(classes, key=lambda x: int(x))
        results = []
        for cls in classes:
            r = search(c, name, cls)
            print(f"  {cls} 类 → {r.get('count', r.get('error'))} 件 (total={r.get('total')})")
            results.append(r)
            time.sleep(0.8)
        out = OUT / f"{cid}{sfx}.search.json"
        out.write_text(json.dumps({"case": cid, "name": name, "results": results},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        print("已写入", out)

        n = grab_thumbs(c, results)
        print(f"缩略图抓到 {n} 张 → {THUMB}" if n else "缩略图没抓到（不影响出报告）")
    else:
        name, cls = args[0], args[1]
        r = search(c, name, cls)
        (OUT / f"{name}_{cls}.search.json").write_text(
            json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{name} {cls} 类 → {r.get('count', r.get('error'))} 件 / total={r.get('total')}")
        for x in (r.get("records") or [])[:40]:
            print(f"  {x['app_no']}  {x['date']}  {x['applicant'][:20] if x['applicant'] else ''}  "
                  f"群:{' '.join(x['groups'])}")
    c.close()


if __name__ == "__main__":
    main()
