# Hermes max_tokens 修复 — 部署前验证 Checklist

> 状态：暂不部署，先在本地 dev gateway 验证  
> 全局安装路径：`~/.hermes/hermes-agent`  
> 本地 dev 路径：`/Users/frankyang-mp2/Desktop/work/dev_proj/hermes-agent/hermes-agent`  
> 修复分支：`fix/hermes-max-tokens`（本地 commit `628b2e70f`、`18aa7e178`）

---

## 1. 验证目标

确认以下两点在生产环境中稳定成立后，再将修复部署到全局 Hermes：

1. `custom_providers.models.<model>.max_tokens` 确实作为 `max_tokens` 参数发往模型 API。
2. 火山引擎 ARK `InvalidParameter`（如 `expected a value <= 32768`）不再被误判为 `context_length_exceeded`，不会触发上下文压缩死循环。

---

## 2. 验证环境

- [ ] 当前使用本地 dev gateway（`.../Desktop/work/dev_proj/hermes-agent/hermes-agent/venv/bin/python -m hermes_cli.main gateway run --replace`）。
- [ ] 全局 gateway 未启动（避免冲突）。
- [ ] `~/.hermes/config.yaml` 中**没有**顶层 `model.max_tokens`（否则 per-model 配置不生效）。
- [ ] `~/.hermes/config.yaml` 中已配置：

```yaml
model:
  provider: custom
  model: kimi-k2.7-code
  base_url: https://ark.cn-beijing.volces.com/api/plan/v3

custom_providers:
  - name: volcengine-agent-plan
    base_url: https://ark.cn-beijing.volces.com/api/plan/v3
    models:
      kimi-k2.7-code:
        max_tokens: 32000
        context_length: 262144
```

---

## 3. 验证项

### 3.1 回归测试（每次代码改动后必须跑）

```bash
cd /Users/frankyang-mp2/Desktop/work/dev_proj/hermes-agent/hermes-agent
ruff check agent/transports/chat_completions.py hermes_cli/config.py agent/error_classifier.py agent/conversation_loop.py plugins/model-providers/custom/__init__.py providers/base.py

.venv/bin/python -m pytest \
  tests/hermes_cli/test_custom_provider_context_length.py \
  tests/agent/test_error_classifier.py \
  tests/gateway/test_max_tokens_propagation.py \
  tests/run_agent/test_max_tokens_format_error_hint.py -v
```

- [ ] `ruff check` 全通过。
- [ ] 4 个聚焦测试文件全部通过（目前 231 passed）。

### 3.2 真实网关请求参数验证

- [ ] 启动本地 dev gateway 后，在飞书发送一条消息。
- [ ] 检查日志中实际请求的 `max_tokens`：

```bash
tail -n 100 ~/.hermes/logs/agent.log | grep -i max_tokens
```

- [ ] 期望看到最终请求体中 `max_tokens=32000`，而不是 `65536`。
- [ ] 期望看到火山引擎返回 HTTP 200，飞书正常收到回复。

### 3.3 错误分类验证（如可复现）

如果方便临时把 `max_tokens` 配成超过模型上限的值（如 `40000`），验证错误分类：

- [ ] 日志中出现 `InvalidParameter` / `expected a value <= 32768`。
- [ ] **不应**出现 `Context too large (~X tokens). Compressing conversation...`。
- [ ] 用户侧应收到 terminal hint：
  > ⚠️ The model rejected max_tokens: ... Check models.<model>.max_tokens or model.max_tokens in config.yaml.

### 3.4 长稳验证

- [ ] 连续进行多轮飞书对话（建议至少 10 轮，包含新会话和复用会话）。
- [ ] 观察是否出现 `Session auto-reset` 或 `Compressing conversation`。
- [ ] 切换一次 `/model` 到另一个模型，再切回 `kimi-k2.7-code`，确认 per-model cap 仍然生效。

### 3.5 配置边界验证

- [ ] 临时把 `custom_providers.models.kimi-k2.7-code.max_tokens` 改成 `32768`，确认请求参数同步变为 `32768`。
- [ ] 临时把 `custom_providers.models.kimi-k2.7-code.max_tokens` 改成字符串 `"32K"`，确认 fallback 到 `default_max_tokens=65536`（此时若 API 拒绝则属于已知行为，验证完后改回整数）。

---

## 4. 通过标准

| 检查项 | 通过标准 |
|--------|---------|
| Lint / 单元测试 | `ruff` 全通过；231 个聚焦测试全通过 |
| 真实请求参数 | 发往 API 的 `max_tokens` 等于 `custom_providers.models.kimi-k2.7-code.max_tokens` |
| 错误分类 | `InvalidParameter` 不再触发压缩；`format_error` 提示用户检查配置 |
| 稳定性 | 连续多轮对话无异常 reset / 压缩；`/model` 切换后 cap 仍正确 |

---

## 5. 已知风险与观察点

1. **全局 `model.max_tokens` 覆盖 per-model 值**：部署前务必检查 `~/.hermes/config.yaml` 顶层是否残留 `model.max_tokens: 32768`。
2. **URL 大小写**：如果 config 中 `base_url` 与运行时 `base_url` 大小写不一致，修复已做 lowercasing 兼容，但验证时仍可留意。
3. **其他 provider 的 `InvalidParameter` 变体**：目前只针对 Volcengine ARK message 做了匹配，若出现新的 message 模式，需要扩展 `agent/error_classifier.py` 中的 `_is_volcengine_max_tokens_error`。

---

## 6. 部署触发条件

当 checklist 全部打勾且稳定运行一段时间后，执行全局部署。

---

## 7. 部署步骤（备忘）

```bash
# 1. 停掉本地 dev gateway
pkill -f "hermes_cli.main gateway run"

# 2. 进入全局仓库
cd ~/.hermes/hermes-agent
git status --short   # 必须为空

# 3. 引入本地 dev 作为 remote 并 fetch
git remote add localdev /Users/frankyang-mp2/Desktop/work/dev_proj/hermes-agent/hermes-agent
git fetch localdev fix/hermes-max-tokens

# 4. 把两个修复 commit cherry-pick 到全局 main
git cherry-pick 628b2e70f 18aa7e178

# 5. 验证全局仓库已包含修复
git log --oneline -3
grep -n "get_custom_provider_model_max_tokens" hermes_cli/config.py
grep -n "_is_volcengine_max_tokens_error" agent/error_classifier.py

# 6. 移除顶层 model.max_tokens（如果存在）
#    编辑 ~/.hermes/config.yaml，注释/删除 model.max_tokens

# 7. 启动全局 gateway
~/.local/bin/hermes gateway run --replace

# 8. 飞书发消息验证；看日志
~/.local/bin/hermes logs -f

# 9. 可选：清理 remote
git remote remove localdev
```

---

## 8. 回滚方案

如果部署后异常：

```bash
pkill -f "hermes_cli.main gateway run"
cd ~/.hermes/hermes-agent
git reset --hard HEAD~2
~/.local/bin/hermes gateway run --replace
```

---

## 9. 待完成项

- [ ] 本地 dev 验证中...
- [ ] checklist 全部通过后执行全局部署
- [ ] 部署后删除本 checklist 中的待办或归档
