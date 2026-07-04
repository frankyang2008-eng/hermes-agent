# GitHub Fork 同步流程（Hermes Agent）

本仓库采用 fork 协作模式：

- `upstream` → 官方仓库：`https://github.com/NousResearch/hermes-agent.git`
- `origin` → 个人 fork：`https://github.com/frankyang2008-eng/hermes-agent.git`

## 同步官方更新到个人 fork

每次官方 `main` 有更新时，按以下步骤同步：

```bash
# 1. 拉取官方最新代码

git fetch upstream

# 2. 切到本地 main

git checkout main

# 3. 用官方 main 快速推进本地 main（要求本地 main 没有直接写修改）

git merge --ff-only upstream/main

# 4. 把本地 main 推送到自己的 fork

git push origin main
```

## 在 feature 分支上开发时的同步

如果你正在某个 feature 分支（例如 `fix/hermes-max-tokens`）上开发，而官方 `main` 已经更新：

```bash
# 先同步 main
git checkout main
git fetch upstream
git merge --ff-only upstream/main
git push origin main

# 再把 feature 分支 rebase 到最新 main
git checkout fix/hermes-max-tokens
git rebase main

# 如果 feature 分支已经推送到 fork，rebase 后需要 force-with-lease
git push --force-with-lease origin fix/hermes-max-tokens
```

## 原则

1. **`main` 只用于同步官方代码**，不要直接在 `main` 上写修改。
2. 所有改动都通过 feature 分支提交。
3. 只向 `origin`（个人 fork）推送；**不要推送到 `upstream`**。
4. rebase 会改写 commit hash，push feature 分支时务必使用 `--force-with-lease`，避免覆盖他人提交。

## 常见问题

- **`git push origin main` 提示 non-fast-forward**：说明你在 `main` 上直接做了修改。解决方式是把改动切到 feature 分支，然后 `git reset --hard upstream/main` 重置本地 `main`。
- **`git rebase main` 出现冲突**：手动解决冲突后 `git rebase --continue`，或放弃 rebase 用 `git rebase --abort`。
- **push 很慢或超时**：仓库较大，通过代理推送到 GitHub 可能需要几分钟。如果超时，可以加上 `-v` 查看进度，或换用 SSH。

## 相关本地分支

- `main`：与官方保持同步。
- `fix/hermes-max-tokens`：当前正在开发的修复分支，已推送到个人 fork。
