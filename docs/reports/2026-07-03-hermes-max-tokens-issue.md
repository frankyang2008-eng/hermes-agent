# Hermes Feishu IM max_tokens 问题分析与修复总结

> 日期：2026-07-03
> 分析者：Sisyphus (OhMyOpenCode)
> 状态：已修复（正式方案落地）
> 修复分支：`fix/hermes-max-tokens`
> 本地提交：`6ef639535`

---

## 1. 背景

Hermes Agent 通过飞书 (Feishu) IM 网关运行时，**所有对话均失败**，返回 "Context length exceeded" 错误。即使对话历史仅 5000 tokens（远低于模型 256K 上下文窗口），错误依然复现。

环境信息：
- Hermes 版本：0.18.0（从 0.17.0 升级）
- 部署方式：远程服务器 `115.191.54.21`，容器 `FAQ-V2`
- 模型端点：火山引擎 ARK Plan `https://ark.cn-beijing.volces.com/api/plan/v3`
- 主模型：`kimi-k2.7-code`
- Hermes 安装路径：`~/.hermes/hermes-agent/`

---

## 2. 问题现象

### 2.1 用户侧表现

飞书对话中发送任何消息（包括简单的"你好"），均返回类似以下错误：

```
Context too large (~5000 tokens). Compressing conversation...
[压缩后重试仍然失败]
Session auto-reset.
```

### 2.2 日志证据

`~/.hermes/logs/agent.log` 中记录了 HTTP 400 错误：

```
HTTP 400 - {"error":{"code":"InvalidParameter","message":"expected a value <= 32768"}}
```

随后 `error_classifier` 将该错误归类为 `context_length_exceeded`，触发了上下文压缩流程。

---

## 3. 根因分析

### 3.1 直接原因：max_tokens 超限

Hermes 向 API 发送的 `max_tokens=65536`，但 `kimi-k2.7-code` 模型的 `max_tokens` 上限为 **32768**。

| 参数 | 值 | 来源 |
|------|-----|------|
| 实际发送的 max_tokens | 65536 | custom provider profile 默认值 (`default_max_tokens=65536`) |
| kimi-k2.7-code 的 max_tokens 上限 | 32768 | API 实测确认（32768 通过，32769 被拒） |

### 3.2 为什么发送了 65536 而非配置的 32000

用户在 `~/.hermes/config.yaml` 的 `custom_providers` 中为 kimi-k2.7-code 配置了 `max_tokens: 32000`：

```yaml
custom_providers:
  - name: volcengine-agent-plan
    base_url: https://ark.cn-beijing.volces.com/api/plan/v3
    models:
      kimi-k2.7-code:
        max_tokens: 32000          # ← 用户期望这个值被发送
        context_length: 262144
```

**但这个 `max_tokens` 此前是死字段，没有任何代码读取。** 实际发送到 API 的 `max_tokens` 来自以下优先级链：

1. `ephemeral_max_output_tokens`（临时覆盖）
2. `model.max_tokens`（顶层 config）
3. `profile.get_max_tokens(model)` — `CustomProfile` 此前未重写该 hook，直接返回 `default_max_tokens=65536`
4. `anthropic_max`（仅 Anthropic 相关模型）

由于用户未在顶层 `model` 中设置 `max_tokens`，系统使用了 custom provider profile 的默认值 `65536`（定义于 `plugins/model-providers/custom/__init__.py`）。

关键代码路径：
- `agent/transports/chat_completions.py:515`：调用 `profile.get_max_tokens(model)` 决定默认 cap
- `plugins/model-providers/custom/__init__.py`：`CustomProfile` 此前未重写 `get_max_tokens`，继承基类返回 `default_max_tokens=65536`

### 3.3 生产单例 base_url="" 导致 hook 失效

`custom` provider 注册为单例，且 `base_url=""`（端点由用户在请求时通过 `model.base_url` 配置）。即使后续在 `CustomProfile.get_max_tokens` 中读取 `custom_providers` 配置，也必须由调用方把**运行时** `base_url` 传进来，否则无法匹配任何 `custom_providers` 条目。

### 3.4 错误误分类放大了影响

`agent/error_classifier.py` 对 HTTP 400 的处理会先进入 `_classify_400`。火山引擎返回的 `InvalidParameter`（code 字段）不匹配任何现有模式，分类器回退到上下文溢出启发式，触发了：

1. **上下文压缩**：压缩 ~5000 tokens 的对话（本无必要）
2. **压缩后重试**：压缩后的请求仍然发送 `max_tokens=65536`，仍然 400 失败
3. **会话自动重置**：连续失败后触发 session auto-reset

这形成了一个**虚假的"上下文溢出"循环**：真正的问题是 max_tokens 参数超限，但系统误判为上下文过长，不断压缩一个本不长的对话。

此外，部分网关会把上游 400 重标为 500/502，`_classify_by_status` 中的请求校验守卫也必须识别 Volcengine `InvalidParameter`，否则重标后仍会误判。

---

## 4. 设计决策

### 4.1 最终方案：复用现有 `custom_providers.models.<model>.max_tokens`

经过独立 Opus 审阅，决定**不引入新的 `params` 层**，而是让现有字段直接生效：

```yaml
custom_providers:
  - name: volcengine-agent-plan
    base_url: https://ark.cn-beijing.volces.com/api/plan/v3
    models:
      kimi-k2.7-code:
        max_tokens: 32000        # ← 现在会作为请求参数发送
        context_length: 262144
```

决策理由：
- **最小改动**：只新增一个 config helper 和一个 profile hook 重写。
- **复用现有架构**：`ProviderProfile.get_max_tokens(model)` 本来就是为"多模型端点按模型设 cap"设计的，`opencode-zen` 已有先例。
- **零迁移成本**：用户现有配置直接生效，无需学习新字段。
- **按请求解析**：`agent/transports/chat_completions.py:515` 每次请求都会调用 `profile.get_max_tokens(model)`，天然支持 `/model` 切换。

### 4.2 与 OpenClaw 的对比

OpenClaw 将模型元数据和请求参数明确分离（`params.max_tokens`）。Hermes 的 `custom_providers.models.<model>` 是部署级配置，不是共享模型目录；本次选择直接让 `max_tokens` 字段生效，同时保留 `context_length` 等元数据字段。未来若需要严格区分"模型能力上限"和"请求输出上限"，可以再引入 `params` 层，并让 `get_max_tokens` 优先读取 `params.max_tokens` 再 fallback。

---

## 5. 已应用的修复

### 5.1 P0：让 `custom_providers.models.<model>.max_tokens` 影响 API 请求

- `hermes_cli/config.py`
  - 新增 `get_custom_provider_model_max_tokens(model, base_url, ...)` helper。
  - 匹配逻辑：忽略 trailing slash、URL scheme/host 大小写。
  - 显式拒绝 YAML 布尔值（`bool` 是 `int` 子类，必须拦截）。
  - 同步将同样的 hardening 回退到 `get_custom_provider_context_length()`。

- `plugins/model-providers/custom/__init__.py`
  - 重写 `CustomProfile.get_max_tokens(model, base_url=None)`。
  - 使用运行时 `base_url`（优先于单例自身的空 `base_url`）查询 helper。
  - 命中则返回 per-model cap，否则返回 `default_max_tokens`。

- `providers/base.py`
  - 将 `ProviderProfile.get_max_tokens` 签名扩展为 `get_max_tokens(model, base_url=None)`。
  - 在 docstring 中说明 `base_url` 用途，保持基类默认行为不变。

- `plugins/model-providers/opencode-zen/__init__.py`
  - 同步更新 `get_max_tokens` 签名以兼容 LSP，函数体不使用 `base_url`。

- `agent/transports/chat_completions.py`
  - 调用 `profile.get_max_tokens(model, params.get("base_url"))`，把运行时端点传给 `CustomProfile`。

### 5.2 P1：修正 `error_classifier` 对 Volcengine `InvalidParameter` 的误分类

- `agent/error_classifier.py`
  - 新增 `_is_volcengine_max_tokens_error(error_code_lower, error_msg)` helper。
  - 在 `_classify_400` 和 500/502 请求校验守卫中同时调用。
  - 当 `error_code == "InvalidParameter"` 且消息包含 `max_tokens` 或 `<= N`（N 为数字）时，返回 `FailoverReason.format_error`。
  - `format_error` 是非重试、不压缩、可 fallback 的错误类型，避免进入上下文压缩死循环。

- `agent/conversation_loop.py`
  - 在 terminal error 分支增加 `format_error` + max_tokens 相关消息的用户提示：
    > ⚠️ The model rejected max_tokens: {summary} Check models.<model>.max_tokens or model.max_tokens in config.yaml.

### 5.3 临时修复与全局配置的优先级

全局 `model.max_tokens` 仍具有最高优先级。这意味着：
- 如果用户已设置 `model.max_tokens: 32768`，per-model 配置不会生效。
- 移除或注释掉顶层 `model.max_tokens` 后，`custom_providers.models.<model>.max_tokens` 才会生效。

这是现有优先级链的延续，没有引入破坏性变更。

---

## 6. 测试

新增 / 扩展的回归测试覆盖：

| 测试文件 | 覆盖内容 |
|---------|---------|
| `tests/hermes_cli/test_custom_provider_context_length.py` | `get_custom_provider_model_max_tokens` 的 URL 匹配、大小写、trailing slash、无效值、布尔值拒绝等 |
| `tests/gateway/test_max_tokens_propagation.py` | `CustomProfile.get_max_tokens` hook、生产单例 base_url="" 端到端、运行时 `base_url` 透传 |
| `tests/agent/test_error_classifier.py` | Volcengine `InvalidParameter` 判定为 `format_error`，并优先于 context overflow 启发式 |
| `tests/run_agent/test_max_tokens_format_error_hint.py` | terminal hint 对 `max_tokens` 字面量和 `<= N` 变体均触发 |

验证结果：

```bash
ruff check agent/transports/chat_completions.py
# All checks passed!

.venv/bin/python -m pytest \
  tests/hermes_cli/test_custom_provider_context_length.py \
  tests/agent/test_error_classifier.py \
  tests/gateway/test_max_tokens_propagation.py \
  tests/run_agent/test_max_tokens_format_error_hint.py -v
# 231 passed in 3.72s
```

---

## 7. 真实 Hermes 网关验证

在修复后的真实 Hermes 网关请求日志中确认：

```
[max_tokens debug] model=kimi-k2.7-code provider=custom base_url=https://ark.cn-beijing.volces.com/api/plan/v3 ... profile_max=32000 ...
[max_tokens debug] final api_kwargs max_tokens=32000
```

（注：上述临时日志仅在验证期间存在，验证完成后已移除。）

修复后飞书对话恢复正常；火山引擎 ARK Plan 返回 HTTP 200，不再触发上下文压缩循环。

---

## 8. 影响范围评估

| 影响项 | 评估 |
|--------|------|
| 受影响用户 | 所有使用火山引擎 ARK Plan + max_tokens 受限模型的 Hermes 部署 |
| 受影响模型 | kimi-k2.7-code, kimi-k2.6（max_tokens ≤ 32768 的模型） |
| 不受影响 | 未配置 `custom_providers.models.<model>.max_tokens` 的用户；行为保持原样 |
| 飞书网关 | 修复后恢复正常 |
| CLI 模式 | 同样受益（非平台特定问题） |
| 数据安全 | 无数据丢失风险（错误发生在 API 调用阶段，不涉及存储） |

---

## 9. 关键文件索引

| 文件 | 作用 |
|------|------|
| `~/.hermes/config.yaml` | 用户配置 — `model.max_tokens` 和 `custom_providers` |
| `agent/transports/chat_completions.py:515` | 调用 `profile.get_max_tokens(model, base_url)` 决定默认 cap |
| `plugins/model-providers/custom/__init__.py` | `CustomProfile.get_max_tokens` 重写，读取 per-model cap |
| `providers/base.py` | `ProviderProfile.get_max_tokens` hook 签名扩展 |
| `hermes_cli/config.py` | `get_custom_provider_model_max_tokens` helper |
| `agent/error_classifier.py` | Volcengine `InvalidParameter` 识别与分类修正 |
| `agent/conversation_loop.py` | max_tokens 拒绝后的用户提示 |
| `agent/agent_init.py:1348` | 读取顶层 `model.max_tokens`（仍具有最高优先级） |
| `agent/model_metadata.py` | 模型元数据（`DEFAULT_CONTEXT_LENGTHS` 等） |

---

## 10. OpenClaw 参考配置

服务器 `115.191.54.21` 容器 `FAQ-V2` 上的 OpenClaw 配置（`/home/node/.openclaw/openclaw.json`）作为对比参考：

- 版本：2026.7.1-beta.1
- 主模型：`volcengine-agent-plan/minimax-m3`（`params.max_tokens: 128000`）
- kimi 模型：`params.max_tokens: 32000`（低于 32768 限制）
- 未遇到此问题：请求参数与模型限制匹配

---

## 11. 提交记录

本地提交：

```
6ef639535 fix(custom-provider): honor per-model max_tokens and fix Volcengine error classification
```

变更文件：

```
agent/conversation_loop.py
agent/error_classifier.py
agent/transports/chat_completions.py
hermes_cli/config.py
plugins/model-providers/custom/__init__.py
plugins/model-providers/opencode-zen/__init__.py
providers/base.py
tests/agent/test_error_classifier.py
tests/gateway/test_max_tokens_propagation.py
tests/hermes_cli/test_custom_provider_context_length.py
tests/run_agent/test_max_tokens_format_error_hint.py (新增)
```

未推送至远程。

---

## 12. 后续跟进项

- **P2（可选）**：当全局 `model.max_tokens` 与 per-model `custom_providers.models.<model>.max_tokens` 同时存在时发出 warning，或在 `hermes doctor` 中增加检查。
- **文档**：更新官方文档 `custom_providers` 章节，明确说明 `models.<model>.max_tokens` 会作为请求参数。
- **监控**：持续收集其他 provider 的 `InvalidParameter` message 变体，必要时扩展 `_is_volcengine_max_tokens_error` 正则。
