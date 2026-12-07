"""商标注册建议书工作台：本地起一个网页，填商标名和业务描述，出 Word 建议书。

零 Web 框架依赖（只用标准库 http.server），因为这套东西是给非程序员用的，
少一层依赖就少一处装不上的可能。

启动：
    python app/server.py
然后浏览器打开 http://127.0.0.1:8765
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

# 打包成 exe 后以 exe 所在目录为根，源码运行时以项目根为根
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
    else Path(__file__).resolve().parent.parent
def _find_python() -> Path:
    """优先用项目自带的虚拟环境，没有就退回当前解释器。"""
    for name in (".venv310", ".venv"):
        p = ROOT / name / "Scripts" / "python.exe"
        if p.exists():
            return p
    return Path(sys.executable)


VENV = _find_python()
RUNS = ROOT / "data" / "runs"
CASES = ROOT / "data" / "cases"
APP = ROOT / "app"
PORT = int(os.environ.get("TM_PORT", "8765"))

sys.path.insert(0, str(ROOT / "src"))

from tm_agent import report as report_mod      # noqa: E402
from tm_agent import namecheck                 # noqa: E402
from tm_agent.docx_export import md_to_docx    # noqa: E402

JOB_DIR = ROOT / "data" / "jobs"
JOBS: dict[str, dict] = {}
LOCK = threading.Lock()
_LAST_SAVE: dict[str, float] = {}


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _save(job: dict, force: bool = False) -> None:
    """任务状态落盘，服务重启后还能找回来。

    日志会很长，只存最后 300 条；写盘按 1.5 秒节流，避免每行日志都碰磁盘。
    报告正文存路径不存内容——几十 KB 的全文塞进每个 json 没必要。
    """
    jid = job.get("id")
    if not jid:
        return
    now = time.time()
    if not force and now - _LAST_SAVE.get(jid, 0) < 1.5:
        return
    _LAST_SAVE[jid] = now
    data = {
        "id": jid,
        "name": job.get("name"),
        "status": job.get("status"),
        "step": job.get("step"),
        "log": (job.get("log") or [])[-300:],
        "md_path": job.get("md_path"),
        "docx": job.get("docx"),
        "error": job.get("error"),
        "created": job.get("created"),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        JOB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = JOB_DIR / f"{jid}.json.tmp"
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(JOB_DIR / f"{jid}.json")
    except Exception:                                          # noqa: BLE001
        pass


def load_jobs() -> None:
    """启动时把磁盘上的任务读回内存。上次没跑完的标成中断，别让它一直转圈。"""
    if not JOB_DIR.exists():
        return
    files = sorted(JOB_DIR.glob("*.json"),
                   key=lambda p: p.stat().st_mtime, reverse=True)[:200]
    for p in files:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:                                      # noqa: BLE001
            continue
        if d.get("status") == "running":
            d["status"] = "error"
            d["error"] = "服务重启，这个任务被中断了，需要重跑"
            d.setdefault("log", []).append(
                {"t": _now(), "msg": "服务重启，任务中断", "level": "err"})
        JOBS[d["id"]] = d


def log(job: dict, msg: str, level: str = "info") -> None:
    with LOCK:
        job["log"].append({"t": _now(), "msg": msg, "level": level})
    _save(job)


def step(job: dict, idx: int, name: str, total: int = 7) -> None:
    with LOCK:
        job["step"] = {"idx": idx, "name": name, "of": total}
    log(job, f"[{idx}/{total}] {name}")


def run_cmd(job: dict, args: list[str], timeout: int = 900) -> tuple[int, str]:
    """跑一条命令，把 stdout 实时喂进日志。"""
    log(job, "  $ " + " ".join(Path(a).name if i == 0 else a
                               for i, a in enumerate(args)), "dim")
    try:
        p = subprocess.Popen(
            args, cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception as e:                                    # noqa: BLE001
        log(job, f"  启动失败：{e}", "err")
        return 1, ""

    out: list[str] = []
    start = time.time()
    assert p.stdout is not None
    for line in p.stdout:
        line = line.rstrip()
        if not line:
            continue
        out.append(line)
        # 只把有信息量的行推到界面，避免刷屏
        if len(out) <= 400 and not line.startswith(("  ", "\t")):
            log(job, "  " + line[:200], "out")
        if time.time() - start > timeout:
            p.kill()
            log(job, "  超时，已终止", "err")
            return 124, "\n".join(out)
    p.wait()
    return p.returncode, "\n".join(out)


def pipeline(job: dict, name: str, brief: str, do_search: bool,
             is_agency: bool = False) -> None:
    jid = job["id"]
    case_dir = CASES / jid
    try:
        # ---------- 1 名称合规（先卡这里，不合格不浪费后面几分钟的检索） ----------
        step(job, 1, "核对商标名是否符合法规")
        (case_dir).mkdir(parents=True, exist_ok=True)
        (case_dir / "brief.txt").write_text(brief.strip() + "\n", encoding="utf-8")

        nc = namecheck.check(name, brief, is_agency=is_agency)
        (case_dir / "namecheck.json").write_text(
            json.dumps(nc, ensure_ascii=False, indent=2), encoding="utf-8")
        for f in nc["findings"]:
            log(job, f"  [{f['level']}] {f['rule']} {f['law']}：{f['msg'][:60]}",
                "err" if f["level"] == "block" else "warn")

        if nc["verdict"] == "block":
            md = report_mod.build_name_block(name, nc, brief)
            mdp = RUNS / f"{jid}.名称意见.md"
            mdp.write_text(md, encoding="utf-8")
            docxp = md_to_docx(md, RUNS / f"{jid}.名称意见.docx")
            with LOCK:
                job["md"] = md
                job["md_path"] = str(mdp)
                job["docx"] = str(docxp)
                job["status"] = "blocked"
                job["step"] = {"idx": 1, "name": "名称未通过", "of": 7}
            _save(job, force=True)
            log(job, "这个名称存在绝对障碍，已停止，不再排类别", "err")
            log(job, "以下是改名建议，不涉及类别规划", "warn")
            return

        if nc["verdict"] == "warn":
            log(job, f"  名称层有 {len(nc['findings'])} 项需确认，"
                     f"继续跑，报告里会标出来", "warn")
        else:
            log(job, "  规则层通过", "ok")

        # ---------- 2 建档 ----------
        step(job, 2, "建立案件档案")
        case = {
            "case_id": jid,
            "target_name": name,
            "role": None,
            "filings": [],
            "entries": [],
            "gold_labels": {"registered": []},
        }
        (case_dir / "case.json").write_text(
            json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
        log(job, f"  商标名：{name}；业务描述 {len(brief)} 字", "ok")

        # ---------- 3 判类 ----------
        step(job, 3, "判断该报哪几类（模型）")
        rc, out = run_cmd(job, [
            str(VENV), str(ROOT / "scripts" / "tm.py"), "route-llm",
            "--case", str(case_dir), "--out", jid, "--samples", "3",
        ], timeout=300)
        if rc != 0:
            raise RuntimeError(f"判类失败，退出码 {rc}")

        rp = RUNS / f"{jid}.route.llm.json"
        if not rp.exists():
            raise RuntimeError("判类没有产出 route 文件")
        body = json.loads(rp.read_text(encoding="utf-8"))
        body = body.get("result") or body
        cls = [c["class_no"] for c in body.get("classes", [])]
        if not cls:
            raise RuntimeError("模型没有给出任何有效类别，请把业务描述写具体些再试")

        stab = body.get("stability") or {}
        runs_n = int(stab.get("runs") or 1)
        if runs_n > 1:
            votes = stab.get("class_votes") or {}
            shaky = [f"{cn}类 {v}/{runs_n}" for cn, v in votes.items() if v < runs_n]
            if shaky:
                log(job, f"  {runs_n} 次采样有分歧：{'，'.join(shaky)}（已按过半保留）", "warn")
            else:
                log(job, f"  {runs_n} 次采样结果完全一致", "ok")
        log(job, f"  判出 {len(cls)} 类：{cls}", "ok")

        # ---------- 4 近似检索 ----------
        if do_search:
            step(job, 4, "官网近似检索")
            rc, out = run_cmd(job, [
                str(VENV), str(ROOT / "scripts" / "search_marks.py"),
                "--batch", jid,
            ], timeout=900)
            if rc != 0:
                log(job, "  检索没跑通（多半是 Edge 没开或没登录），"
                         "继续出报告，风险栏会标「尚未检索」", "warn")
        else:
            step(job, 4, "跳过检索（按你的选择）")

        # ---------- 5 选品 ----------
        step(job, 5, "每类挑 10 个申报项目")
        rc, out = run_cmd(job, [
            str(VENV), str(ROOT / "scripts" / "tm.py"), "assemble", "--route", jid,
        ], timeout=300)
        if rc != 0:
            raise RuntimeError(f"选品失败，退出码 {rc}")

        # ---------- 6 风险 ----------
        step(job, 6, "比对在先商标，评估成功率")
        rc, out = run_cmd(job, [
            str(VENV), str(ROOT / "scripts" / "build_risk.py"), jid,
        ], timeout=300)
        if rc != 0:
            log(job, "  风险计算跳过（没有检索数据）", "warn")

        # ---------- 7 报告 + Word ----------
        step(job, 7, "合成建议书并转 Word")
        rc, out = run_cmd(job, [
            str(VENV), str(ROOT / "scripts" / "tm.py"), "report",
            "--route", jid, "--name", name, "--data-date", date.today().isoformat(),
        ], timeout=300)
        if rc != 0:
            raise RuntimeError(f"报告生成失败，退出码 {rc}")

        mdp = RUNS / f"{jid}.报告.md"
        if not mdp.exists():
            cands = sorted(RUNS.glob(f"{jid}*.md"))
            if not cands:
                raise RuntimeError("没有产出报告文件")
            mdp = cands[0]
        md = mdp.read_text(encoding="utf-8")

        docxp = md_to_docx(md, RUNS / f"{jid}.建议书.docx")
        log(job, f"  Word 已生成：{docxp.name}（{docxp.stat().st_size // 1024} KB）", "ok")

        with LOCK:
            job["md"] = md
            job["md_path"] = str(mdp)
            job["docx"] = str(docxp)
            job["status"] = "done"
            job["step"] = {"idx": 7, "name": "完成", "of": 7}
        try:
            _, _inner, _ = _load_route(jid)
            job["asks"] = pending_asks(_inner)
        except Exception:                                       # noqa: BLE001
            job["asks"] = []
        if job["asks"]:
            log(job, f"有 {len(job['asks'])} 个类需要你回答，答完点报告上方的按钮就能重算",
                "warn")
        log(job, "全部完成", "ok")
        _save(job, force=True)

    except Exception as e:                                    # noqa: BLE001
        with LOCK:
            job["status"] = "error"
            job["error"] = str(e)
        log(job, f"失败：{e}", "err")
        log(job, traceback.format_exc().splitlines()[-1], "dim")
        _save(job, force=True)


# ---------------- 问客户：把回答喂回去，只重算选品与报告 ----------------

def _load_route(jid: str) -> tuple[dict, dict, Path]:
    """返回 (外层, 内层, 路径)。路由文件有时会被包一层 {"result": ...}。"""
    p = RUNS / f"{jid}.route.llm.json"
    raw = json.loads(p.read_text(encoding="utf-8"))
    inner = raw["result"] if isinstance(raw.get("result"), dict) else raw
    return raw, inner, p


def pending_asks(inner: dict) -> list[dict]:
    """把「问客户」的类整理成待回答清单。"""
    asking = [c for c in inner.get("classes", []) if c.get("tier") == "问客户"]
    if not asking:
        return []
    said = {}
    for q in inner.get("questions") or []:
        if q.get("class_no") is not None:
            said[q["class_no"]] = q.get("ask") or ""
    out = []
    for c in asking:
        no = c["class_no"]
        out.append({
            "class_no": no,
            "ask": said.get(no) or f"你实际会不会做第 {no} 类的业务？",
        })
    return out


def refinalize(job: dict) -> None:
    """类别定稿后重算选品、风险、报告。判类不动，所以不会漂移。"""
    jid = job["id"]
    step(job, 5, "按你的回答重算选品")
    rc, _ = run_cmd(job, [str(VENV), str(ROOT / "scripts" / "tm.py"),
                          "assemble", "--route", jid], timeout=300)
    if rc != 0:
        raise RuntimeError(f"重算选品失败，退出码 {rc}")

    step(job, 6, "重算成功率")
    run_cmd(job, [str(VENV), str(ROOT / "scripts" / "build_risk.py"), jid],
            timeout=300)

    step(job, 7, "重新出报告")
    rc, _ = run_cmd(job, [str(VENV), str(ROOT / "scripts" / "tm.py"), "report",
                          "--route", jid, "--name", job["name"],
                          "--data-date", date.today().isoformat()], timeout=300)
    if rc != 0:
        raise RuntimeError(f"重新出报告失败，退出码 {rc}")

    mdp = RUNS / f"{jid}.报告.md"
    if not mdp.exists():
        cands = sorted(RUNS.glob(f"{jid}*.md"))
        if not cands:
            raise RuntimeError("没有产出报告文件")
        mdp = cands[0]
    md = mdp.read_text(encoding="utf-8")
    docxp = md_to_docx(md, RUNS / f"{jid}.建议书.docx")

    with LOCK:
        job["md"] = md
        job["md_path"] = str(mdp)
        job["docx"] = str(docxp)
        job["status"] = "done"
        job["step"] = {"idx": 7, "name": "完成", "of": 7}
        job["asks"] = []
    log(job, "按你的回答重算完了", "ok")
    _save(job, force=True)


def apply_answers(job: dict, answers: dict) -> None:
    """answers: {"9": true, "41": false}。true=要做，false=不做。"""
    jid = job["id"]
    try:
        raw, inner, p = _load_route(jid)
        keep, drop = [], []
        for k, v in answers.items():
            no = int(k)
            for c in inner.get("classes", []):
                if c.get("class_no") != no:
                    continue
                if v:
                    if c.get("tier") == "问客户":
                        c["tier"] = "应报"
                        c["why_answered"] = "客户确认要做，按「应报」处理"
                    keep.append(no)
                else:
                    drop.append(no)
                break

        if drop:
            inner["classes"] = [c for c in inner.get("classes", [])
                                if c.get("class_no") not in drop]
            ex = inner.get("excluded") or []
            for no in drop:
                ex.append({"class_no": no, "reason": "客户确认不做，已剔除"})
            inner["excluded"] = ex

        inner["questions"] = [q for q in (inner.get("questions") or [])
                              if q.get("class_no") not in drop]
        inner["client_answers"] = {str(k): bool(v) for k, v in answers.items()}

        if isinstance(raw.get("result"), dict):
            raw["result"] = inner
            out = raw
        else:
            out = inner
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

        for no in keep:
            log(job, f"  第 {no} 类：客户确认要做，转为「应报」", "ok")
        for no in drop:
            log(job, f"  第 {no} 类：客户确认不做，已剔除", "warn")

        if not inner.get("classes"):
            raise RuntimeError("客户把所有待确认的类都答成不做，建议书里没有可报的类了")
        if drop and not inner.get("questions"):
            pass

        refinalize(job)

    except Exception as e:                                    # noqa: BLE001
        with LOCK:
            job["status"] = "error"
            job["error"] = str(e)
        log(job, f"按回答重算失败：{e}", "err")
        _save(job, force=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):        # 静音默认访问日志
        pass

    def _json(self, obj, code: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):                                          # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)

        if u.path in ("/", "/index.html"):
            html = (APP / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if u.path == "/api/jobs":
            limit = int((q.get("limit") or ["30"])[0])
            items = sorted(JOBS.values(),
                           key=lambda j: j.get("created") or "", reverse=True)[:limit]
            self._json({"jobs": [{
                "id": j.get("id"),
                "name": j.get("name"),
                "status": j.get("status"),
                "step": (j.get("step") or {}).get("name"),
                "created": j.get("created"),
                "updated": j.get("updated"),
            } for j in items]})
            return

        if u.path == "/api/status":
            jid = (q.get("jid") or [""])[0]
            job = JOBS.get(jid)
            if not job:
                self._json({"error": "任务不存在"}, 404)
                return
            with LOCK:
                self._json({
                    "status": job["status"],
                    "step": job["step"],
                    "log": job["log"],
                    "error": job.get("error"),
                    "name": job["name"],
                    "asks": job.get("asks") or [],
                })
            return

        if u.path == "/api/thumb":
            no = (q.get("no") or [""])[0]
            if not no.isalnum():
                self._json({"error": "参数不对"}, 400)
                return
            p = ROOT / "data" / "thumb" / f"{no}.jpg"
            if not p.exists():
                self._json({"error": "没有这张图"}, 404)
                return
            data = p.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "max-age=86400")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if u.path == "/api/md":
            jid = (q.get("jid") or [""])[0]
            job = JOBS.get(jid) or {}
            # 优先读磁盘：命令行重跑过报告之后，内存里的是旧版
            md = None
            if job.get("md_path"):
                try:
                    md = Path(job["md_path"]).read_text(encoding="utf-8")
                except Exception:                              # noqa: BLE001
                    md = None
            if not md:
                md = job.get("md")
            if not md:
                self._json({"error": "还没生成"}, 404)
                return
            self._json({"md": md})
            return

        if u.path == "/api/docx":
            jid = (q.get("jid") or [""])[0]
            job = JOBS.get(jid) or {}
            p = job.get("docx")
            if not p or not Path(p).exists():
                self._json({"error": "文件不存在"}, 404)
                return
            data = Path(p).read_bytes()
            fname = f"{job.get('name', '建议书')}-商标注册建议书.docx"
            self.send_response(200)
            self.send_header("Content-Type",
                             "application/vnd.openxmlformats-officedocument."
                             "wordprocessingml.document")
            self.send_header("Content-Disposition",
                             f"attachment; filename*=UTF-8''{_pct(fname)}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self._json({"error": "not found"}, 404)

    def do_POST(self):                                         # noqa: N802
        u = urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)

        # ---- 问客户：把回答喂回去 ----
        if u.path == "/api/answer":
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
            except Exception:                                 # noqa: BLE001
                self._json({"error": "请求格式不对"}, 400)
                return
            jid = body.get("jid") or ""
            job = JOBS.get(jid)
            if not job:
                self._json({"error": "任务不存在"}, 404)
                return
            if job.get("status") not in ("done", "blocked", "error"):
                self._json({"error": "这个任务还在跑，等跑完再回答"}, 409)
                return
            answers = body.get("answers") or {}
            if not isinstance(answers, dict) or not answers:
                self._json({"error": "没收到回答"}, 400)
                return
            with LOCK:
                job["status"] = "running"
                job["error"] = None
                job["step"] = {"idx": 5, "name": "按回答重算", "of": 7}
            log(job, f"收到你对 {len(answers)} 个类的回答，开始重算（判类不动）", "warn")
            _save(job, force=True)
            threading.Thread(target=apply_answers, args=(job, answers),
                             daemon=True).start()
            self._json({"ok": True})
            return

        if u.path != "/api/run":
            self._json({"error": "not found"}, 404)
            return
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:                                     # noqa: BLE001
            self._json({"error": "请求格式不对"}, 400)
            return

        name = (body.get("name") or "").strip()
        brief = (body.get("brief") or "").strip()
        do_search = bool(body.get("search", True))
        is_agency = bool(body.get("agency", False))

        if not name:
            self._json({"error": "请填商标名"}, 400)
            return
        if len(brief) < 15:
            self._json({"error": "业务描述太短，至少写清卖什么/做什么、卖给谁"}, 400)
            return

        jid = "J" + time.strftime("%m%d") + uuid.uuid4().hex[:4]
        job = {
            "id": jid, "name": name, "status": "running",
            "step": {"idx": 0, "name": "排队", "of": 7},
            "log": [], "md": None, "docx": None, "error": None,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        with LOCK:
            JOBS[jid] = job
        threading.Thread(target=pipeline, args=(job, name, brief, do_search, is_agency),
                         daemon=True).start()
        self._json({"jid": jid})


def _pct(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def main() -> None:
    load_jobs()
    n = len(JOBS)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"商标建议书工作台已启动： http://127.0.0.1:{PORT}")
    print(f"已从磁盘恢复 {n} 个历史任务" if n else "暂无历史任务")
    print("按 Ctrl+C 停止")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
