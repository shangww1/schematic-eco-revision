# -*- coding: utf-8 -*-
"""把 WorkBuddy 自定义模型配置（models.json）注入为 LLM provider 环境变量。

为什么需要这个脚本
------------------
`~/.workbuddy/models.json` 是用户维护的**唯一模型配置源**（含 endpoint / model id / key）。
但项目铁律要求"密钥只进环境变量，绝不入库"。本脚本是两者之间的**本地桥**：

- 把配置里的 url / model / key 映射成 `src/llm_client.py: PROVIDER_PRESETS` 认识的变量
- 环境变量名从 PROVIDER_PRESETS 取，避免两处定义漂移
- **默认不把 key 打到 stdout**；需要机器可读输出时必须显式 `--shell`

安全约定（硬性）
----------------
1. 任何模式都不得把 key 放进 stdout，`--shell` 是唯一例外且必带 stderr 警告。
2. 不写、不改 `models.json`（只读引用）。
3. 不把 key 写进仓库任何文件。

用法
----
    # 列出配置里有哪些模型（不读 key 值）
    python scripts/load_models_env.py --list

    # 安全预览某个 provider（打印 key 长度，不打印 key）
    python scripts/load_models_env.py --provider kimi

    # 推荐：注入子进程环境后执行命令，key 不经过 stdout
    python scripts/load_models_env.py --provider zhipu -- pytest cases/ -q

    # 机器模式：输出 export 语句（仅限本机临时使用，禁止重定向入库）
    eval "$(python scripts/load_models_env.py --provider kimi --shell)"
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

# models.json 的 vendor 字段 -> llm_client 的 provider 名
VENDOR_TO_PROVIDER = {
    "DeepSeek": "deepseek",
    "Kimi": "kimi",
    "GLM API": "zhipu",
    "MiniMax": "minimax",
}

# 已知的域名迁移：配置里写旧域名时，--fallback-domain 会换到现行域名
DOMAIN_MIGRATIONS = {
    "https://api.minimaxi.com/": "https://api.minimax.cn/",
}

# 通用覆盖变量优先级最高，注入前必须清掉，否则 provider 专属变量失效
GENERIC_OVERRIDE_VARS = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")

DEFAULT_CONFIG = Path.home() / ".workbuddy" / "models.json"


def load_config(path: Path | None = None) -> list[dict]:
    cfg_path = Path(path) if path else DEFAULT_CONFIG
    if not cfg_path.is_file():
        raise SystemExit("配置文件不存在: %s" % cfg_path)
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SystemExit("配置文件格式异常：顶层应为数组")
    return data


def find_entry(entries: list[dict], model_id: str) -> dict:
    for e in entries:
        if str(e.get("id")) == model_id:
            return e
    raise SystemExit(
        "未找到模型 id=%s；可用: %s" % (model_id, ", ".join(str(e.get("id")) for e in entries))
    )


def provider_of(entry: dict) -> str:
    vendor = str(entry.get("vendor") or "")
    if vendor in VENDOR_TO_PROVIDER:
        return VENDOR_TO_PROVIDER[vendor]
    # 未登记厂商：退回小写 id 猜一个，让脚本仍可预览
    return vendor.strip().lower().replace(" ", "_") or "unknown"


def env_names(provider: str) -> tuple[str, str, str]:
    """从 llm_client 的预设取变量名，保证与运行时代码一致。"""
    from llm_client import PROVIDER_PRESETS

    preset = PROVIDER_PRESETS.get(provider)
    if preset:
        return preset[0], preset[1], preset[2]
    return "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"


def migrate_domain(url: str) -> tuple[str, str | None]:
    """按 DOMAIN_MIGRATIONS 替换旧域名，返回 (新 url, 迁移说明或 None)。"""
    for old, new in DOMAIN_MIGRATIONS.items():
        if url.startswith(old):
            return new + url[len(old):], "%s -> %s" % (old.rstrip("/"), new.rstrip("/"))
    return url, None


def build_env(entry: dict, *, fallback_domain: bool) -> tuple[dict[str, str], list[str]]:
    """构造要注入的环境变量；返回 (env, 迁移提示列表)。不返回任何可打印的 key。"""
    provider = provider_of(entry)
    key_env, url_env, model_env = env_names(provider)
    url = str(entry.get("url") or "")
    notes: list[str] = []
    if fallback_domain:
        url, note = migrate_domain(url)
        if note:
            notes.append("配置域名已迁移: " + note)
    env = {
        "LLM_PROVIDER": provider,
        key_env: str(entry.get("apiKey") or ""),
        url_env: url,
        model_env: str(entry.get("id") or ""),
    }
    for name in GENERIC_OVERRIDE_VARS:
        os.environ.pop(name, None)
    return env, notes


def cmd_list(entries: list[dict]) -> int:
    print("%-24s %-10s %-28s %s" % ("id", "provider", "endpoint", "key"))
    for e in entries:
        provider = provider_of(e)
        key = str(e.get("apiKey") or "")
        # 只报长度，绝不输出内容
        key_desc = "SET(len=%d)" % len(key) if key else "UNSET"
        print("%-24s %-10s %-28s %s" % (
            str(e.get("id"))[:24], provider, str(e.get("url"))[:28], key_desc))
    return 0


def cmd_preview(entry: dict, *, fallback_domain: bool) -> int:
    env, notes = build_env(entry, fallback_domain=fallback_domain)
    provider = env["LLM_PROVIDER"]
    key_env, url_env, model_env = env_names(provider)
    key = env.get(key_env, "")
    print("provider      = %s" % provider)
    print("model         = %s" % env.get(model_env, ""))
    print("endpoint      = %s" % env.get(url_env, ""))
    print("key           = %s" % (("SET(len=%d)" % len(key)) if key else "UNSET"))
    print("env vars      = LLM_PROVIDER %s %s %s" % (key_env, url_env, model_env))
    for n in notes:
        print("note          = %s" % n)
    return 0


def cmd_shell(entry: dict, *, fallback_domain: bool) -> int:
    env, notes = build_env(entry, fallback_domain=fallback_domain)
    sys.stderr.write(
        "[警告] --shell 会把密钥打印到 stdout。禁止重定向到文件、禁止提交到仓库、"
        "禁止粘贴到聊天记录。仅限本机当前终端临时使用。\n"
    )
    for n in notes:
        sys.stderr.write("[提示] %s\n" % n)
    # 通用覆盖变量必须清掉，否则优先级更高会让 provider 专属变量失效
    for name in GENERIC_OVERRIDE_VARS:
        print("unset %s;" % name)
    for name, value in env.items():
        if not value:
            continue
        escaped = str(value).replace("'", "'\\''")
        print("export %s='%s';" % (name, escaped))
    return 0


def cmd_exec(entry: dict, command: list[str], *, fallback_domain: bool) -> int:
    env, notes = build_env(entry, fallback_domain=fallback_domain)
    for n in notes:
        sys.stderr.write("[提示] %s\n" % n)
    child_env = dict(os.environ)
    for name in GENERIC_OVERRIDE_VARS:
        child_env.pop(name, None)
    child_env.update({k: v for k, v in env.items() if v})
    sys.stderr.write("[信息] 已注入 provider=%s model=%s（密钥不经 stdout）\n"
                     % (env["LLM_PROVIDER"], env.get(env_names(env["LLM_PROVIDER"])[2], "")))
    try:
        return subprocess.call(command, env=child_env)
    except FileNotFoundError as exc:
        raise SystemExit("命令不存在: %s" % exc) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="从 models.json 注入 LLM provider 环境变量（默认不打印密钥）",
        epilog="示例: %(prog)s --provider kimi -- pytest cases/ -q",
    )
    parser.add_argument("--config", help="models.json 路径（默认 ~/.workbuddy/models.json）")
    parser.add_argument("--list", action="store_true", help="列出配置中的模型，不读密钥")
    parser.add_argument("--provider", help="模型 id（models.json 里的 id 字段）")
    parser.add_argument("--shell", action="store_true", help="输出 export 语句（会打印密钥）")
    parser.add_argument("--fallback-domain", action="store_true",
                        help="遇到已知旧域名时回退到现行域名，并在 stderr 说明")
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="在 `--` 之后给出要执行的命令")
    args = parser.parse_args(argv)

    entries = load_config(Path(args.config) if args.config else None)

    if args.list:
        return cmd_list(entries)
    if not args.provider:
        parser.print_help()
        return 2

    entry = find_entry(entries, args.provider)
    command = [c for c in args.command if c != "--"]
    if command:
        return cmd_exec(entry, command, fallback_domain=args.fallback_domain)
    if args.shell:
        return cmd_shell(entry, fallback_domain=args.fallback_domain)
    return cmd_preview(entry, fallback_domain=args.fallback_domain)


if __name__ == "__main__":
    raise SystemExit(main())
