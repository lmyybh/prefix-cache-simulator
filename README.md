# Prefix Cache Simulator

按请求顺序模拟 SGLang 风格 radix cache 的前缀复用率，支持无限容量和有限容量节点 LRU。只模拟输入 token，不执行模型生成。

## 安装与启动

需要 Python 3.11 或更新版本。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'

prefix-cache-simulator \
  --tokenizer /path/to/tokenizer \
  --context-len 32768 \
  --page-size 1 \
  --port 8000
```

`--tokenizer` 可以是内置模型名称、本地目录或 Hugging Face 模型标识，需要自带默认 chat template。使用内置模型或本地目录时可省略 `--context-len`，服务从 `config.json` 优先读取 `text_config.max_position_embeddings`，否则读取顶层 `max_position_embeddings`。显式参数优先；字段必须为正整数，文件或字段无效时启动报错。不额外乘以 RoPE scaling factor。启动时输出最终长度与来源。使用 Hugging Face 模型标识时需显式提供 `--context-len`。

内置模型 `DeepSeek-V4.1-Flash` 对应仓库的 `models/DeepSeek-V4.1-Flash/`，路径解析不依赖启动时的工作目录。可直接启动：

```bash
prefix-cache-simulator --tokenizer DeepSeek-V4.1-Flash
```

`DeepSeek-V4.1-Flash-1017` 是同一模型的别名，使用相同的 tokenizer、聊天模板和上下文配置，也可以通过 `--tokenizer DeepSeek-V4.1-Flash-1017` 启动。

默认上下文长度为 1,048,576 token，缓存容量无限。内置目录只包含 `tokenizer.json`、`tokenizer_config.json`、`chat_template.jinja` 和 `config.json`，不加载模型权重。新增内置模型时，在 `prefix_cache_simulator/models.py` 的 `BUILTIN_MODELS` 中添加名称和目录映射；名称按大小写精确匹配，优先解析内置名称，其他输入保持原有路径或 Hugging Face 标识语义。

`models/` 的 tokenizer 文件作为包资源一起安装，普通安装和 editable 安装均支持内置名称；更改打包配置后需重新安装项目。

模板调用固定使用 `add_generation_prompt=true`。

省略 `--capacity-tokens` 表示无限容量；有限容量必须严格大于 `--context-len`，并且是 `--page-size` 的整数倍。例如增加 `--capacity-tokens 65536`。低命中阈值通过 `--low-hit-threshold` 指定，默认 `0.2`，严格低于阈值才记录。

每个进程只有一份缓存与统计，使用单 worker。比较不同容量时，在不同端口启动服务。

## 容器启动

在仓库根目录构建并启动：

```bash
docker build -f maas/Dockerfile -t prefix-cache-simulator .
docker run --rm -p 8000:8000 \
  -e TOKENIZER=DeepSeek-V4.1-Flash \
  -e PAGE_SIZE=4 \
  prefix-cache-simulator
```

`maas/run.sh` 将非空环境变量 `TOKENIZER`、`CONTEXT_LEN`、`CAPACITY_TOKENS`、`PAGE_SIZE`、`LOW_HIT_THRESHOLD`、`TOKENIZER_WORKERS`、`HOST`、`PORT` 转为同名的小写连字符参数，例如 `CONTEXT_LEN` → `--context-len`。其他环境变量不转为参数。默认使用内置 tokenizer `DeepSeek-V4.1-Flash`，监听 `0.0.0.0:8000`；其余默认值沿用服务配置。脚本末尾传入的命令行参数优先于环境变量，也可以直接运行 `./maas/run.sh --page-size 4`（需先安装项目）。

## 提交请求

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "my-model",
    "messages": [{"role": "user", "content": "你好"}],
    "request_id": "example-1",
    "temperature": 0.7,
    "max_tokens": 128
  }'
```

请求采用 OpenAI Chat Completions 的文本消息格式；支持字符串 content 和 `type=text` 的 content 数组。`request_id` 为可选扩展字段，缺失时生成 UUID；重复 ID 仍作为不同访问计数。`model` 不切换启动时配置的 tokenizer，生成参数不影响模拟。工具调用和多模态输入返回 400。

返回模拟器明细 JSON：

```json
{
  "sequence_no": 1,
  "request_id": "example-1",
  "input_tokens": 12,
  "hit_tokens": 0,
  "miss_tokens": 12,
  "hit_rate": 0.0
}
```

上面的 token 数仅为示例，实际值由 tokenizer 和模板决定。响应是命中明细；不生成 Chat Completion 文本或 SSE 流，携带 `stream` 参数也返回同一明细 JSON。

## 查询与清空

```bash
curl http://127.0.0.1:8000/stats
curl 'http://127.0.0.1:8000/low-hit-requests?offset=0&limit=100'
curl -X POST http://127.0.0.1:8000/clear
```

统计返回累计 token 加权命中率、当前缓存占用和累计驱逐量。没有成功请求时命中率为 `null`；查询不会刷新 LRU。低命中分页包含 `total`、`offset`、`limit` 和 `items`，按请求序号升序排列，默认每页 100 条。

`clear` 清空缓存、统计、低命中记录并重置序号，保留启动配置。所有状态保存在内存；低命中记录一直保留到 clear 或重启。

模板分词后的 token 总数超过 `context_len`，以及无效消息或零 token 输入，返回 400，不修改缓存和统计，服务继续运行。程序内部错误正常暴露为 500。

## 命中口径

累计命中率为 `sum(hit_tokens) / sum(input_tokens)`。不完整 page 不缓存但计入分母；`page_size=4` 时，10 token 的重复请求最多命中 8 token，即 80%。无限容量得到给定请求顺序下的前缀复用上限；有限容量结果取决于节点 LRU，并非预知未来的最优策略。

节点分裂、访问更新和整叶节点驱逐参考 SGLang。一次驱逐可能释放多个 page，最终占用可能低于配置容量。更多约定见 [DESIGN.md](DESIGN.md)、[CONTEXT.md](CONTEXT.md) 和 [命中语义 ADR](docs/adr/0001-prefix-reuse-semantics.md)。

## 开发验证

```bash
python -m pytest
ruff check .
ruff format --check .
```

多数测试在本地生成一个带聊天模板的小 tokenizer；内置模型启动测试使用随包提供的 DeepSeek tokenizer。测试不下载模型，也不依赖 GPU 或 PyTorch。


## 并行分词

通过 `--tokenizer-workers 2` 配置分词进程数（默认 2）。每个子进程独立加载 tokenizer，HTTP 服务保持单 worker，主进程独占 radix cache 和统计。

请求分词完成后直接串行提交，不等待请求接纳顺序。GET 不等待分词；clear 立即清空已提交状态，仍在分词的请求完成后计入新统计周期。无限容量下同一批请求的最终累计命中率不受顺序影响，但单次命中和低命中记录可能变化；有限容量下累计命中率也可能变化。

进程池在途任务限制为分词进程数的两倍，额外 HTTP 请求异步等待；这不限制客户端连接总数。各工作进程占用独立 tokenizer 内存。


## 启动信息

启动时显示服务地址、tokenizer 路径、上下文长度及来源、缓存容量、page 大小、分词进程数、低命中阈值和接口列表。Uvicorn 继续输出实际监听与服务生命周期日志。

仅过滤 Transformers 的未安装 PyTorch 提示，以及加载到空模型类型时的类型不匹配提示；其他警告和错误保留。过滤同样适用于分词子进程。
