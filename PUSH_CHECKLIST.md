# 推送任务说明清单（PUSH_CHECKLIST）

> 本清单规范本项目远程推送流程，**只覆盖 `origin/main`**。
> 目的：避免再次出现推送目标错误、推送路径错误、把本地自用内容带入远端仓库。
> 适用范围：仓库根目录 `schematic-revision-skill/`。
> 本轮只创建本文件，未提交、未推送。

---

## 1. 用途与定位

- 远端 GitHub 仓库是 **比赛交付物**（公开仓库，评委可逐项核验），因此**推送出去的内容 = 比赛材料**。
- 只有「比赛交付物」才推送；**本地自用内容禁止推送**（见 §3）。
- 比赛硬要求（违反即失格或重大扣分）：
  1. GitHub 公开仓库：中文 README + 目标验收表 + 真实连续 Commit（禁止临近截止一次性上传）
  2. 至少 3 个可运行测试案例（README 写明安装/运行命令/预期结果）
  3. 功能演示视频（真实输入、操作过程、可核验结果、异常处理）
  4. README 与视频保留话题 `#嘉立创EDA AI生态热身赛`
  5. 不得虚构功能或成果；未验证能力必须如实标注「在研/未验证」

---

## 2. 远端仓库地址与对应名称

| 名称 | URL | 用途 | fetch / push | 可见性 |
|---|---|---|---|---|
| `origin` | `https://github.com/shangww1/schematic-revision-skill.git` | **唯一**远端 | 同址 | PUBLIC（2026-12-14 API 复核 `private: false`） |

- 仓库曾用名 `schematic-eco-revision`，已改名为 `schematic-revision-skill`；本地 remote 已更新。
- **禁止**：写旧仓库名、新增第二个 remote、把 `origin` 指到其他仓库或本地路径。
- 核对命令：

```bash
git remote -v
git config --get branch.main.remote     # 期望：origin
git config --get branch.main.merge      # 期望：refs/heads/main
```

---

## 3. 内容边界：哪些推送（比赛交付物） vs 哪些只留本地自用

### 3.1 ✅ 应推送：比赛交付物（公开可查）

| 路径 | 说明 |
|---|---|
| `README.md`（含话题标签）、`ACCEPTANCE.md`、`THIRD_PARTY.md`、`PUSH_CHECKLIST.md` | 项目说明、验收表、第三方声明、本清单 |
| `src/`、`scripts/`、`rules/`、`skills/`、`fixtures/` | 源码、脚本、规则、Skill 定义、脱敏夹具 |
| `cases/`、`eco_cases/` | 可运行测试案例（官方要求 ≥3） |
| `evidence/`（**已脱敏、分层**：`README.md`、`cross_model.md`、已打包证据等） | 可核验证据链 |
| `evidence/VIDEO_SCRIPT*.md` | 视频脚本（演示视频成片按官方「平台不限」单独发布；当前仓库无 `.mp4`） |

### 3.2 ❌ 禁止推送：本地自用 / 敏感内容

| 路径 / 内容 | 原因 |
|---|---|
| 工作区根目录文档（`AGENTS.md`、`立项信息修改文案.md`、评审报告、参赛建议、论坛洞察、整改报告等） | **不在仓库内**，属内部规划/评审材料，不是交付物 |
| `.work/`（工作副本、母本 `.eprj3` 副本等） | 大体积 + 含本机路径，已在 `.gitignore` |
| `.env`、`models.json`、`*.key`、`*.pem` | 密钥，已忽略；只从环境变量读取 |
| `evidence/screenshots_raw/`、`evidence/**/*个人*`、`evidence/**/*桌面*` | 个人敏感截图 |
| `evidence/probe/`、`evidence/logs/debug_*.json`、`cli_export_check*.json`、`cli_export_probe.json` 等 | 调试/探针产物，已忽略 |
| `evidence/eco/eco-*/logs/`、`evidence/generation/run/run-gen-*/logs/` | 历史日志含个人路径，已忽略 |
| 36 个历史旧 run 目录（`evidence/eco/eco-145630/` 等 7 个、`evidence/generation/batch_probe.json`、28 个 `run-gen-*`） | 旧调试运行，逐条已忽略（见 `.gitignore`） |
| `*.eprj3/`、`*.eprj2/`、`*.elib/`、`*.eext` | 大体积工程/扩展包，已忽略 |
| 任何含真实 API key、个人绝对路径、用户名的未脱敏快照 | 隐私/合规；必须脱敏后才可入库 |

### 3.3 判定细则（最容易出错的点）

- **「未跟踪」不等于「本地自用」**：每个未跟踪文件先判定属于「待提交交付物」还是「本地自用」。
  - 交付物 → 用**显式路径** `git add <file>`；
  - 本地自用 → 保留 `.gitignore` 忽略，不入库。
- **禁止 `git add -A` / `git add .`**：会把未跟踪的本地自用文件一起带进去。只 `git add <明确路径>`。
- 提交前用 `git status --short`、`git diff --stat`、`git diff --cached --stat` 逐项确认：改动必须全部落在 §3.1；任何 §3.2 路径出现在暂存区都要停下来。
- 已跟踪但文件名被 `.gitignore` 忽略的探针日志（如 `evidence/logs/cli_export_check*.json`）仍会被追踪；若修改过它们，确认内容已脱敏（`<EDA_EXE>` 等占位符），否则还原。

---

## 4. 允许推送的分支与路径

| 项 | 规则 |
|---|---|
| 允许分支 | **仅 `main`**，且只推送到 `origin/main`（`refs/heads/main:refs/heads/main`） |
| 禁止分支 | 其他任何分支；不得推 tag（本地有 `v1.0`，**不要推**） |
| 推送工作目录 | 必须是仓库根：`git rev-parse --show-toplevel` 应指向 `schematic-revision-skill` |
| 推送路径 | 仓库内、且属于 §3.1 交付物路径；工作区根目录（仓库的上一级）不是仓库 |
| 远端现状 | `git ls-remote --heads origin` 应只有 `refs/heads/main` |

---

## 5. 推送应使用的具体命令

全部在**仓库根目录**执行：

```bash
# 1) 确认位置与分支（先看，再推）
git rev-parse --show-toplevel
git branch --show-current
git status -sb

# 2) 推送（判 git 自身退出码；失败要能看见）
git push origin main
echo "EXIT=$?"

# 3) 需要保留输出时：先重定向到文件，再判退出码（不要用管道）
git push origin main > /tmp/push.log 2>&1; rc=$?; cat /tmp/push.log; echo "EXIT=$rc"
```

- **退出码 `0` 才表示推送成功**；非 0 一律按 §8 处理。
- **绝不**用 `git push origin main | tail` 之类管道判断成功与否（`|` 后判的是 `tail` 的退出码，推送失败也可能报 OK —— 历史踩过的坑）。
- 推送后按 §9 核对。
- 本机 `gh` CLI 在 `~/.workbuddy/binaries/gh-cli/bin/gh.exe`，不在 PATH 且未登录；**推送不依赖 gh**。如确需 gh，先 `gh auth login` 或设置 `GH_TOKEN`，**不要把任何 token 写进 URL 或文档**。

---

## 6. 推送前必须完成的检查项

逐项勾选，**全部通过才可推送**：

- [ ] **仓内位置**：`git rev-parse --show-toplevel` = 仓库根（`schematic-revision-skill`）
- [ ] **当前分支**：`git branch --show-current` = `main`
- [ ] **upstream**：`git rev-parse --abbrev-ref --symbolic-full-name @{u}` = `origin/main`
- [ ] **远端地址**：`git remote -v` 仅 `origin`，URL = `https://github.com/shangww1/schematic-revision-skill.git`
- [ ] **提交状态**：`git status --short` 无意外修改/未预期未跟踪；`git log --oneline -5` 为真实提交记录
- [ ] **变更文件确认**：`git diff --stat` 与 `git diff --cached --stat` 只含 §3.1 交付物，**无 §3.2 本地自用/敏感文件**；`git diff --cached --name-only` 逐行核对
- [ ] **未强加忽略文件**：没有对 `.gitignore` 里的路径用 `git add -f`；没有 `git add -A` 带入的目录
- [ ] **敏感扫描 0 命中**（五面）：
  - `python scripts/check_no_secrets.py --scope worktree`
  - `python scripts/check_no_secrets.py --scope tracked`
  - `python scripts/check_no_secrets.py --scope evidence`
  - `python scripts/check_no_secrets.py --scope history`
  - `python scripts/check_no_secrets.py --scope personal --no-history`
- [ ] **无明文密钥入库**：`git ls-files | grep -E '(^|/)(\.env|models\.json)$|\.(key|pem)$'` 应无输出
- [ ] **测试基线未回归**：`pytest cases/ -q`（当前 102 passed / 25 skipped）、`pytest eco_cases/ -q`（21 passed / 1 skipped）
- [ ] **提交真实性**：真实连续 Commit，不是临近截止一次性批量上传
- [ ] **若改写历史**：已先用 `git bundle` 备份；遵守「先备份、后改写、不 force」约定

---

## 7. 明确禁止的操作

| 禁止 | 原因 | 正确做法 |
|---|---|---|
| `git push --force` / `-f` / `--force-with-lease` | 覆盖远端历史、不可逆 | 正常 `git push origin main`；被拒先 fetch 分析 |
| `git push --all` / `--tags` | 会推本地 `v1.0` 等非交付内容 | 只 `git push origin main` |
| 新增 remote / 推其他分支 / 在错误目录推送 | 推错目标 | 仅 `origin` + `main`；先确认 toplevel |
| `git push ... \| tail` 等管道判成功 | 判的是管道末命令退出码 | 判 git 自身退出码，或先重定向 |
| 把破坏性命令与 `cd` 写在 `;` 链里 | `cd` 失败后会跑错目录（曾把 `.git` 破坏成空壳） | 逐步执行，先 `rev-parse --show-toplevel` |
| `git add -A` / `git add .` | 会把本地自用/未跟踪目录一起带入 | 显式 `git add <文件>` |
| 推送 `.work/`、`.env`、`models.json`、个人截图、旧 run 目录等本地自用内容 | 隐私/体积/越界 | 保留 `.gitignore` 忽略；确认 `status` 不含 |
| 推未脱敏的个人绝对路径/姓名/密钥；把 token 写进 URL | 泄漏需轮换 + 改写历史 | 先脱敏扫描 0 命中再推 |
| 单独 `git prune --expire=now` | 不可逆删除对象 | 清旧对象只用 `git gc --prune=now`；先 `git bundle` 备份 |
| 临近截止一次性批量上传 | 违反官方「真实连续 Commit」要求 | 按真实开发节奏提交 |

---

## 8. 推送失败或推送目标有误时的处理

| 现象 | 判据 | 处理步骤 |
|---|---|---|
| `non-fast-forward` / `rejected` | 推送退出码非 0 | ① 停，**不要强推**；② `git fetch origin`；③ `git log --oneline --graph --left-right origin/main...main` 看差异；④ rebase/merge 后重新 `git push origin main` |
| HTTPS 通道 SSL/连接中断（但 GitHub API 正常） | 报 SSL/连接错误 | 属网络通道问题，非权限问题；网络恢复后重新 `git push origin main`，**不改 remote** |
| 401 / 403 认证失败 | 凭据错误/过期 | 确认 Git Credential Manager 托管的凭据有效，必要时重新登录；**不把 token 写进 URL** |
| 推错分支 / 推错 remote | `git ls-remote` 出现多余 ref | 立即停止；确认后在 GitHub 端（或 `git push origin --delete <错误分支>`，需人工确认）清理错误 ref；核对 `git remote -v` 后再推正确目标 |
| 误推本地自用或敏感内容 | `git ls-files`/GitHub 页面可见 | 立即停止；若含密钥先轮换；`git bundle` 备份后清理历史并 `git gc --prune=now`；**不能只删最后一次提交** |
| `.git` 损坏 / 对象误清 | git 命令异常 | 用已有 `git bundle` 恢复；无备份则从 `origin` 重新 clone 后 cherry-pick 本地独有提交 |
| 本地 `origin/main` 跟踪引用滞后 | 刚 push 成功但 `git status -sb` 仍显示 ahead | `git fetch origin`；仍不同步则 `git update-ref refs/remotes/origin/main $(git rev-parse HEAD)` 后重新核对 |
| 仓库地址/名称有疑问 | 怀疑 remote 不对 | `git remote -v` + §2 表格逐字比对；用错地址时 `git remote set-url origin <正确地址>` 后再推 |

> 原则：**失败先停、先看、先备份**，不要用 `--force` 绕过。

---

## 9. 推送后核对（必须做）

```bash
git status -sb                                   # 期望：## main...origin/main（无 ahead/behind）
git ls-remote --heads origin main                # 期望 hash == 本地 git rev-parse HEAD
git rev-parse HEAD
git ls-remote --heads origin                     # 期望只有 refs/heads/main
```

- 本地 HEAD 与远端 `main` hash 一致才算完成。
- 可选：打开 GitHub 仓库页面确认可见性为 PUBLIC、最新提交可见。

---

## 10. 本次推送快速三步（照做即可）

1. **看**：`git rev-parse --show-toplevel` → 仓库根；`git branch --show-current` → `main`；`git status --short` 确认改动只在 §3.1。
2. **扫**：跑 §6 的五面 `check_no_secrets.py`（0 命中）+ `pytest cases/ -q` / `pytest eco_cases/ -q`。
3. **推**：`git push origin main; echo "EXIT=$?"` → 退出码 0 → 按 §9 核对。

---

## 附：与仓库文档的关系

- 项目总览与安装/测试命令见 `README.md`。
- 逐项验收见 `ACCEPTANCE.md`。
- 本清单只涉及 Git 推送规范，不涉及 EDA 联调或 PCB 阶段流程。
