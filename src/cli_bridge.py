# -*- coding: utf-8 -*-
"""lceda-pro CLI 子进程封装：所有真实 EDA 操作唯一入口。

设计约束：
- 所有命令用正斜杠路径；stdout JSON 信封从首个 '{' 起解析。
- ok:true 仅代表代码执行，业务成功由 JS 内部 throw 与 Python 侧断言保证。
- 每次调用原始 stdout/stderr 落盘到 evidence/logs/ 留证。
- 会话必须在 finally 中 close --destroy true。
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any


class CLIError(RuntimeError):
    pass


def parse_envelope(text: str) -> dict[str, Any]:
    """从 CLI stdout 中解析 JSON 信封，忽略 electron 的 NODE_OPTIONS 噪声。"""
    idx = text.find("{")
    if idx < 0:
        raise CLIError("no JSON envelope in CLI output: " + repr(text[:300]))
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[idx:])
    except Exception as exc:  # noqa: BLE001
        raise CLIError("cannot parse CLI envelope: %s; head=%r" % (exc, text[:300])) from exc
    if not isinstance(obj, dict):
        raise CLIError("CLI envelope is not an object")
    return obj


class CLIBridge:
    def __init__(self, cli: str, repo: str | Path, log_dir: str | Path) -> None:
        self.cli = str(cli).replace("\\", "/")
        self.repo = Path(repo)
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.calls: list[dict[str, Any]] = []

    # ---------- low level ----------
    def _run(self, argv: list[str], log_name: str, timeout_ms: int = 180000) -> dict[str, Any]:
        cmd = [self.cli] + [str(a).replace("\\", "/") for a in argv]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_ms / 1000 + 30,
                cwd=tempfile.gettempdir(),
            )
        except subprocess.TimeoutExpired as exc:
            raise CLIError("CLI timeout: %s" % " ".join(argv[:3])) from exc

        out = proc.stdout or ""
        err = proc.stderr or ""
        log = self.log_dir / log_name
        try:
            from redact import redact_text

            cmd_text, out_text, err_text = redact_text(" ".join(cmd)), redact_text(out), redact_text(err)
        except Exception:  # pragma: no cover - redaction must never break the loop
            cmd_text, out_text, err_text = " ".join(cmd), out, err
        log.write_text(
            "COMMAND: %s\nEXIT: %s\n---STDOUT---\n%s\n---STDERR---\n%s\n"
            % (cmd_text, proc.returncode, out_text, err_text),
            encoding="utf-8",
        )

        env = parse_envelope(out)
        self.calls.append(
            {
                "command": " ".join(argv[:3]),
                "log": str(log),
                "ok": bool(env.get("ok")),
                "error": env.get("error"),
                "durationMs": env.get("durationMs"),
            }
        )
        if not env.get("ok"):
            raise CLIError("%s failed: %s" % (argv[0], json.dumps(env.get("error"), ensure_ascii=False)))
        return env

    # ---------- public API ----------
    def doctor(self) -> dict[str, Any]:
        env = self._run(["doctor"], "cli_doctor.json", timeout_ms=60000)
        value = env.get("value") or {}
        if not value.get("connected"):
            raise CLIError("CLI bridge not connected: " + json.dumps(value, ensure_ascii=False))
        return value

    def open_project(self, project_path: str | Path) -> str:
        env = self._run(
            ["open", "--path", str(project_path), "--headless", "true"],
            "cli_open.json",
            timeout_ms=180000,
        )
        value = env.get("value") or {}
        sid = value.get("sessionId")
        if not sid:
            raise CLIError("open did not return sessionId: " + json.dumps(value, ensure_ascii=False))
        # open returns before the project tree is fully loaded (skill uses the same 1.2s grace)
        time.sleep(1.2)
        return str(sid)

    def invoke(
        self,
        session: str,
        js_name: str,
        *,
        args: dict[str, Any] | None = None,
        timeout_ms: int = 180000,
        log_name: str | None = None,
        out: str | Path | None = None,
    ) -> dict[str, Any]:
        js_path = self.repo / "scripts" / js_name
        if not js_path.is_file():
            raise CLIError("missing invoke script: %s" % js_path)
        argv = [
            "invoke",
            "--session",
            str(session),
            "--code-file",
            str(js_path),
            "--timeout",
            str(timeout_ms),
        ]
        if args is not None:
            argv += ["--args", json.dumps(args, ensure_ascii=False)]
        env = self._run(argv, log_name or ("cli_invoke_%s.json" % js_path.stem), timeout_ms=timeout_ms)
        value = env.get("value")
        if not isinstance(value, dict):
            raise CLIError("invoke value is not an object: %r" % (value,))
        if out is not None:
            p = Path(out)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return value

    def close_session(self, session: str) -> dict[str, Any]:
        """关闭会话并确认真的没了；close 失败则用 abort 兜底。

        实测：close --destroy 有时只把 status 置为 closed，窗口仍 alive（会话泄漏）。
        泄漏会话会持续占用编辑器资源，后续 openDocument 出现 "document not ready"。
        """
        env = self._run(
            ["session", "close", "--session", str(session), "--destroy", "true"],
            "cli_session_close.json",
            timeout_ms=60000,
        )
        if self._is_alive(session):
            env = self._run(
                ["session", "abort", "--session", str(session)],
                "cli_session_abort.json",
                timeout_ms=60000,
            )
        return env

    def _alive_sessions(self) -> list[dict[str, Any]]:
        try:
            data = self.session_list()
        except Exception:  # noqa: BLE001 - list may be unavailable on old builds
            return []
        return [
            s for s in (data.get("value") or [])
            if isinstance(s, dict) and s.get("status") == "alive"
        ]

    def _is_alive(self, session: str) -> bool:
        return any(str(s.get("sessionId")) == str(session) for s in self._alive_sessions())

    def reap_stale_sessions(self, *, path_prefix: str | None = None) -> list[str]:
        """回收历史泄漏会话（只动 origin=cli 且路径匹配的，绝不碰用户自己的窗口）。"""
        killed: list[str] = []
        for s in self._alive_sessions():
            if s.get("origin") != "cli":
                continue
            path = str(s.get("path") or "")
            # 只回收"打开了工程"的会话；path 为空的裸编辑器是服务窗口本身，绝不能杀。
            if not path:
                continue
            # CLI 返回正斜杠路径（C:/...），本地 Path 是反斜杠（C:\...），
            # 必须归一化后再比对，否则泄漏会话永远匹配不上（本轮真实踩到过）。
            norm_path = path.replace("\\", "/").lower()
            norm_prefix = str(path_prefix).replace("\\", "/").lower() if path_prefix else ""
            if norm_prefix and not norm_path.startswith(norm_prefix):
                continue
            sid = str(s.get("sessionId"))
            try:
                self._run(
                    ["session", "abort", "--session", sid],
                    "cli_session_reap.json",
                    timeout_ms=60000,
                )
                killed.append(sid)
            except Exception:  # noqa: BLE001 - best effort
                continue
        return killed

    def session_list(self) -> dict[str, Any]:
        return self._run(["session", "list"], "cli_session_list_after.json", timeout_ms=60000)

    def validate_structure(self, project_dir: str | Path, out: str | Path) -> dict[str, Any]:
        """仓库自带的离线结构校验，替代不存在的 `format validate`。

        validate.js 及其 lib 已随仓库分发（scripts/validate.js），
        因此第三方无需安装任何个人 skill 目录即可复现。
        """
        from project_paths import validate_js

        script = validate_js()
        if not script.is_file():
            raise CLIError("validate.js not found: %s" % script)
        cmd = ["node", str(script), "--dir", str(project_dir), "--json"]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            cwd=tempfile.gettempdir(),
        )
        out_path = Path(out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            from redact import redact_text

            head = redact_text(" ".join(cmd))
            so, se = redact_text(proc.stdout or ""), redact_text(proc.stderr or "")
        except Exception:  # pragma: no cover - redaction must never break the loop
            head, so, se = " ".join(cmd), proc.stdout or "", proc.stderr or ""
        out_path.write_text(
            "COMMAND: %s\nEXIT: %s\n---STDOUT---\n%s\n---STDERR---\n%s\n"
            % (head, proc.returncode, so, se),
            encoding="utf-8",
        )
        text = proc.stdout or ""
        idx = text.find("{")
        if idx < 0:
            raise CLIError("validate.js produced no JSON: " + repr(text[:300]))
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[idx:])
        except Exception as exc:  # noqa: BLE001
            raise CLIError("validate.js JSON parse failed: %s" % exc) from exc
        return obj

    def apply_eco(self, project: str | Path, contract: dict[str, Any],
                  *, timeout_ms: int = 600000) -> dict[str, Any]:
        """执行 eco/1 契约：把契约里的器件换成新器件。

        走 `scripts/eco_apply.js`（removePinWires/replace/rewire 的编排都在里面）。
        与 `gen_apply.js` 分开是刻意的：前者只做新增，后者只做同站替换，
        两者语义相反，合并会让已验证的生成路径出现 add/replace 双语义。
        """
        session = self.open_project(project)
        try:
            # 走渲染侧执行体（invoke --code-file）：渲染沙箱无 CommonJS，
            # 带 require 的 eco_apply.js 只能在 node 宿主里跑，不能当 code-file。
            out = self.invoke(session, "eco_apply_invoke.js",
                              args={"contract": contract}, timeout_ms=timeout_ms,
                              log_name="cli_eco_apply.json")
        finally:
            self.close_session(session)
        return out

    def probe_component(self, project: str | Path, ref: str,
                        *, timeout_ms: int = 180000) -> dict[str, Any]:
        """按位号读工程实测的器件引脚几何（老器件的唯一可信来源）。

        为什么不走搜库：ECO 要换的老器件是工程里已经放着的那一颗，
        它的引脚名/引脚号只以工程为准。实测踩到过——LLM 把 part 写成
        "100nF 0402" 这类描述，搜库会解析成另一颗器件，
        拿它算引脚映射等于「用错器件的引脚」。
        """
        session = self.open_project(project)
        try:
            out = self.invoke(session, "probe_component.js",
                              args={"ref": ref}, timeout_ms=timeout_ms,
                              log_name="cli_probe_component_%s.json" % ref)
        finally:
            self.close_session(session)
        return out
