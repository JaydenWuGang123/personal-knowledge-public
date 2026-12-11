# 知行工作台 · 本地推理

首次启动和审批流程见[三分钟上手](../docs/start.md)。默认示例可离线运行。配置本地模型后，执行一个周期时会先处理审批，再从《实测解法》提取有来源的候选。

1. 准备 Docker。在 macOS 使用与 `runtime.lock.json` 中二进制校验值匹配的 Docker Desktop Model Runner。在 Linux 使用本机 Docker 和锁定的 llama.cpp CPU 镜像。
2. 从官方来源准备锁定的 Docker 镜像与 GGUF 模型。`runtime.lock.json` 记录完整镜像摘要、模型修订和 SHA-256，运行时校验模型及对应的推理组件。 [Nous Research Hermes Agent](https://hermes-agent.nousresearch.com/docs/user-guide/docker) · [ggml-org 的 Qwen3.5 GGUF](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF/tree/8d43d974efc48399cb58957ad49c8b26bf5a109c) · [llama.cpp 官方容器](https://github.com/ggml-org/llama.cpp/blob/master/docs/docker.md#cpu) · [Docker Model Runner](https://docs.docker.com/ai/model-runner/)
3. 从模板根目录运行，填入本机 GGUF 的绝对路径。macOS 自动选择 Metal，Linux 自动选择 CPU。显式指定后端可加 `--backend metal` 或 `--backend cpu`。

```sh
python3 -B 知行工作台/onboard.py cycle --model /path/to/Qwen3.5-4B-Q4_K_M.gguf
```

原始笔记、审批回执、TIL 和快照存放在 `知行工作区/知识库`。运行状态位于 `知行工作区/state`。自选工作区位置时，建议放在 Git 仓库之外。笔记对容器内模型只开放有实测证据的片段，推理容器关闭外部网络。
