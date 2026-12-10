# 去敏感性检查报告

> 检查时间：2026-12-10
> 检查范围：`schematic-revision-skill` 仓库（公开）+ 本地模型配置源 `~/.workbuddy/models.json`
> 检查工具：`scripts/check_no_secrets.py`（四层检出 / 五个扫描面）
> **本报告不含任何密钥明文**，命中项只报"文件:行号 + 规则名"。

---

## 1. 检查结论

**未发现密钥、令牌、账号泄漏。**

| 扫描面 | 范围 | 命中 |
|---|---|---|
| `worktree` | 全工作区（含未跟踪，排除 `.git/.work/__pycache__`） | **0** |
| `tracked` | `git ls-files` 全部已跟踪文件 | **0** |
| `history` | `git log -p --all` 全部历史提交新增行 | **0** |
| `evidence` | `evidence/**` 全量（含新增多模型证据） | **0** |
| `stdin` | `pytest cases/ -q` 完整输出 | **0** |

配套硬门：`cases/test_no_secrets.py`（5 个用例）全绿，已纳入 `pytest cases/` 常规回归。
反向自检：用运行时拼装的假 key 验证——`sk-` / `ve-` / `id.secret` 三种形态均能检出，
且 sha256 与代码标识符**不误报**。

---

## 2. 关键发现：原有扫描器存在两个真实缺口（已修）

这不是理论风险，是本次检查中实际发现的：

### 缺口 1：只认 `sk-` 前缀，漏检两种真实格式

原实现 `SECRET = re.compile(r"sk-[A-Za-z0-9_-]{16,}")`，但本项目接入的 key 格式并不统一：

| 厂商 | 实际前缀 | 长度 | 原正则能否命中 |
|---|---|---|---|
| DeepSeek | `sk-` | 35 | ✅ |
| Kimi | `sk-ms-` | 62 | ✅ |
| 智谱 | `id.secret` 两段式（32 位 hex + `.` + 16 位） | 49 | ❌ **完全不含 `sk-`，必漏** |
| MiniMax | `ve-` | 126 | ❌ **前缀不同，必漏** |

**处理**：改为以"从 `models.json` 读真实 key 做精确子串匹配"为主，
格式正则（`sk-` / `ve-` / `id.secret` / `Bearer` / `AKIA`）只作兜底。
另加"每个 key 的首/中/尾 24 字符滑窗片段"匹配，防止 key 被截断后残留却漏检。

### 缺口 2：只扫 `evidence/`，仓库其他位置检不出

原测试只扫 `evidence/**/*.json` 与 `*.log`。README、`src/`、`cases/` 里误贴 key 检不出。
**处理**：新增 `check_no_secrets.py` 覆盖五个扫描面，其中 `tracked` 与 `worktree` 覆盖全仓库，
`history` 覆盖 git 历史（这是评审最容易翻的地方）。

### 顺手修掉的一个误报

高熵检测最初把 `test_provider_presets_and_generic_override` 这类长标识符判成密钥
（行内含 `key` 字样触发）。**处理**：排除纯 snake_case 标识符、全大写常量、`a.b` 形式，
并要求 token 至少混合 3 类字符才进入熵判定。否则硬门会被噪声关掉。

---

## 3. 敏感信息存放现状（如实说明）

| 对象 | 位置 | 是否在仓库 | 风险等级 | 说明 |
|---|---|---|---|---|
| 4 个厂商 API key | `~/.workbuddy/models.json` | **否**（不在任何 git 仓库内） | 中 | 单一文件明文集中存放 4 把 key |
| 项目内环境变量 | 进程环境 | 否 | 低 | 只在运行时存在，不落盘 |
| 证据文件 | `evidence/**` | 是（公开仓库） | 低 | 白名单字段构造，`apiKey`/`Authorization` 永不写入 |
| `.env` 类文件 | — | 已被 `.gitignore` | 低 | `.env`、`.env.*`、`*.key`、`*.pem`、`models.json` 均已忽略 |

**结论：目前没有需要轮换的密钥**——没有任何一把 key 进入过 git 历史或公开仓库。

---

## 4. 处置建议（按优先级）

### P0（已完成，本轮修掉）

| # | 动作 | 状态 |
|---|---|---|
| 1 | 扫描器升级为四层检出（覆盖 `ve-` / `id.secret`） | ✅ |
| 2 | 扫描面扩到 worktree / tracked / history / evidence / stdin | ✅ |
| 3 | 新增 `cases/test_no_secrets.py` 作为 CI 硬门 | ✅ |
| 4 | `.gitignore` 补 `models.json`、`*.key`、`*.pem`、`.env.*` | ✅ |
| 5 | 修掉熵检测对代码标识符的误报 | ✅ |

### P1（建议你处理，需要你决定）

| # | 动作 | 理由 | 是否需要轮换 key |
|---|---|---|---|
| 1 | 把 4 把 key 副本存入密码管理器 | `models.json` 是单点，误删/误传一次就丢 4 把 | 否 |
| 2 | 确认 `<HOME>\.workbuddy\` 未被 OneDrive / 坚果云等同步 | 同步盘会把明文 key 上传到第三方 | 否 |
| 3 | 收紧 `models.json` 文件权限为仅当前用户 | 多用户共用本机时其他账户可读 | 否 |
| 4 | 给 4 把 key 设置用量上限 / 告警 | 泄漏后损失可控 | 否 |

### P2（若发生泄漏时的处置）

| 场景 | 处置 |
|---|---|
| 已提交到 git 或已进历史 | 4 把全部轮换 + `git filter-repo` 清史（**不要**只删除文件，历史仍可翻出） |
| 进了 pytest / CI 日志 | 视同已公开，立即轮换 |
| 仅未跟踪文件残留 | 删除 + 补 `.gitignore`，建议仍轮换 |
| 仅本地明文集中存放（当前状态） | 无需轮换，按 P1 加固 |

---

## 5. 复现方式

```bash
# 五个扫描面
python scripts/check_no_secrets.py --scope worktree
python scripts/check_no_secrets.py --scope tracked
python scripts/check_no_secrets.py --scope history
python scripts/check_no_secrets.py --scope evidence
pytest cases/ -q 2>&1 | python scripts/check_no_secrets.py --scope stdin

# 硬门
pytest cases/test_no_secrets.py -q
```

退出码：0 = 无命中，1 = 有命中（并打印 `文件:行号 pattern=规则名`）。

---

## 6. 检查工具自身的防泄漏设计

检查脚本本身也可能成为泄漏点，因此：

1. **不硬编码任何 key**——运行时从 `models.json` 读取；
2. **只打印位置与规则名**，不打印命中内容；
3. `--shell` 模式会输出 key，因此必带 stderr 警告（禁止重定向入库/粘贴聊天）；
4. 自检测试用**运行时拼装**的假 key，测试文件里不存在任何形似真实 key 的字面量
   （否则扫描器会把自己的测试文件判成泄漏——这个坑本轮实际踩到并修掉了）。
