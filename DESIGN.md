# 前缀缓存 Simulator 设计稿

## 已确认

- 目标：按请求顺序模拟前缀复用潜力，不模拟调度和模型执行。
- 支持无限容量及有限容量模式。
- 前缀匹配、写入和驱逐使用 page 粒度，默认 page_size=1。
- 输入 messages，由用户在启动时提供 tokenizer 地址。
- 主要指标为 token 加权命中率。
- 请求可携带 request_id，未提供时由服务生成；需要记录低命中率请求的 request_id 和请求命中率。
- 提供服务、clear 接口和命中统计明细接口。
- 不存储不完整的 page；匹配和写入长度向下对齐，命中率分母包括全部输入 token。
- 忽略 SGLang 执行时至少重算一个 token 的约束，允许完整 page 范围内完全命中。
- 输入为 messages，服务应用 tokenizer 的 chat template 后分词。
- 只缓存输入，不模拟生成；每次请求先匹配并记录命中，再立即写入，随后处理下一请求。
- 有限容量采用 SGLang 风格节点 LRU；按叶节点最近访问时间驱逐，可能一次释放多个 page。
- 容量以 token 数表达，共享前缀只计一次；有限容量必须为 page_size 的整数倍。
- 低命中条件为请求命中率严格小于可配置阈值，默认 20%；保留全部符合条件记录并支持分页查询。
- 低命中记录包括 request_id、输入 token 数、命中 token 数、请求命中率。
- 单实例 HTTP 服务：每个服务进程只有一套配置、一份缓存和统计；直接访问 URL，不使用 simulation_id，不提供实例创建/删除接口。
- 配置 context_len；不支持请求超出容量的情况，有限容量必须严格大于 context_len。
- 请求逐条通过 HTTP 接口发送，不提供批量接口；分词由固定大小的进程池并行执行，完成后在主进程串行提交缓存和统计，服务分配递增 sequence_no。
- request_id 优先保留调用方提供的值，允许重复；未提供时由服务生成。sequence_no 是当前统计周期内的记录标识，每次提交均算一次访问。
- tokenizer 地址、容量、page_size、低命中阈值均在启动时指定；context_len 可显式指定或从本地模型配置解析。
- clear 是服务级重置，清空缓存、统计和低命中记录并重置序号，保留启动配置，等同使用相同参数重启。
- 统计包含请求数、输入/命中/未命中 token 数及加权命中率，当前缓存 token/page 数和容量，以及驱逐 token/节点数；空统计命中率为 null。
- 单次提交返回命中明细；除低命中记录外不保存逐请求历史。
- 第一版使用内存保存缓存、统计和全部低命中记录，直至 clear 或重启；无持久化或自动截断。
- 只使用 tokenizer 自带的默认 chat template，不提供显式模板覆盖。
- context_len 限制应用模板后的输入 token 总数；超限请求返回 HTTP 400，不截断、不修改缓存和统计，服务继续处理后续请求；无限容量模式同样校验。
- 使用默认 chat template，固定 add_generation_prompt=true，直接通过模板生成 token，不再额外添加特殊 token；缺少默认模板时启动失败。
- 第一版只支持纯文本 messages，不支持图片、音频或 tools 输入。
- messages 格式错误、模板处理失败或分词结果为零个 token，均返回 HTTP 400，不分配 sequence_no，不更新缓存、LRU 或统计；缺少 request_id 不属于错误。空消息内容若能生成非空 token 序列则允许。
- 两个 GET 接口完全只读，不刷新 LRU；clear 与请求处理串行执行，返回成功后下一条请求从冷缓存开始。

## HTTP 接口草案

| 方法与路径 | 用途 |
| --- | --- |
| POST /v1/chat/completions | 接收 OpenAI Chat Completions 格式请求，返回该请求命中明细 |
| GET /stats | 返回累计统计和当前缓存状态 |
| GET /low-hit-requests | 分页查询低命中记录 |
| POST /clear | 清空所有运行状态，保留启动配置 |

### OpenAI 请求兼容性

- `/v1/chat/completions` 的请求体遵循 OpenAI Chat Completions 格式，而不只是采用相同路径；包含标准 model、messages 字段。
- messages 使用协议中的 role、content 等消息字段，按已确认的纯文本范围应用启动时配置的 tokenizer 默认聊天模板。
- temperature、top_p、max_tokens、max_completion_tokens 等生成控制参数可以随请求携带，不因出现这些字段而拒绝请求；服务不执行生成，这些参数不改变输入 token、缓存键或命中统计。
- model 是请求中的模型标识；服务仍使用启动时指定的 tokenizer，不按请求动态加载或切换 tokenizer。
- 请求格式兼容；返回内容沿用模拟器命中明细契约，不生成 OpenAI Chat Completion 对象或 SSE 流。stream 参数不改变响应形式，始终返回明细 JSON。
- request_id 是本服务的可选扩展字段；提供时保留原值，缺失时由服务生成 UUID。请求结果和低命中记录均包含最终使用的 request_id。
- 官方格式参考：[Create chat completion](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。

## 请求处理契约

1. 校验请求并使用默认模板分词，得到完整输入 token 序列 T 和长度 N；校验 0 < N <= context_len。
2. 按成功请求处理顺序分配 sequence_no。从根匹配连续前缀，命中长度 H 必须为 page_size 的整数倍。
3. 统计本次 input_tokens=N、hit_tokens=H、miss_tokens=N-H、hit_rate=H/N。
4. 仅将 T 的前 floor(N/page_size)*page_size 个 token 写入 radix 树；相同前缀共享空间。命中访问更新相关节点的 LRU 顺序。
5. 有限容量下按叶节点 LRU 驱逐整个节点，必要时继续处理新成为叶子的父节点，直至唯一缓存 token 数不超过容量；每次请求结束后保持容量约束。
6. 更新累计统计；若 hit_rate < low_hit_threshold，追加低命中记录；返回本次明细。

匹配、写入和驱逐沿用本地 SGLang radix cache 的树分裂与节点访问语义，不能用逐请求或逐 page LRU 替代。服务不模拟并发活跃请求、运行时锁和生成输出。相同 token 序列共享前缀，不额外以 request_id 或消息角色划分缓存空间；角色通过模板产生的 token 体现。

请求和 clear 按串行处理顺序生效；并发 HTTP 连接以服务实际排定的处理顺序为准，sequence_no 标识成功请求的实际顺序。查询返回一致的状态快照，不参与 LRU 更新。

## 返回字段草案

- 请求结果与低命中记录：sequence_no、request_id、input_tokens、hit_tokens、miss_tokens、hit_rate。
- 累计统计：request_count、input_tokens、hit_tokens、miss_tokens、hit_rate。
- 缓存状态：cached_tokens、cached_pages、capacity_tokens、evicted_tokens、evicted_nodes。
- 所有 hit_rate 与 low_hit_threshold 使用 0 到 1 的比例；默认 low_hit_threshold=0.2。累计 hit_rate=sum(hit_tokens)/sum(input_tokens)，没有成功请求时为 null。
- 无限容量的 capacity_tokens 表达为 null；page_size 为正整数，默认 1；context_len 为正整数；有限 capacity_tokens 必须严格大于 context_len 且可被 page_size 整除。
- 低命中记录按 sequence_no 升序分页返回，使用 offset（默认 0）和 limit（默认 100）；响应包含 total、offset、limit、items。保存到 clear 或进程退出；不保存 messages 或完整 token 序列作为请求历史。

## 关键验证场景

- 冷缓存首次请求：命中为零；重复请求可命中全部完整 page。
- page_size=4，输入 10 token：首次只存 8 token；重复请求命中 8 token，命中率 80%。
- 两个请求只共享中间片段而不共享起始前缀：中间片段不贡献命中。
- 多条请求共享前缀：缓存占用只计一次；节点分裂和叶节点驱逐后树及容量统计仍正确。
- token 加权：1000 token 全未命中加 10 token 全命中，累计命中率为 10/1010。
- 阈值恰好相等时不进入低命中列表；重复 request_id 分配不同 sequence_no 并重复计数。
- 不提供 request_id 的标准请求可成功处理，结果与低命中记录包含服务生成的 request_id；提供 request_id 时保留原值。
- 超过 context_len 返回 400；紧接着合法请求仍可成功，错误请求不改变缓存、LRU 或统计。
- 查询不影响之后的驱逐结果；clear 后统计为空、缓存为空、低命中记录为空，配置不变。

## 参考实现

- SGLang `python/sglang/srt/mem_cache/radix_cache.py`：page 对齐、前缀匹配、树分裂、节点级驱逐。
- SGLang `python/sglang/srt/mem_cache/evict_policy.py`：节点 LRU。
- SGLang `python/sglang/srt/managers/schedule_batch.py`：真实执行中的输入尾 token 重算约束，本模拟器有意忽略。

## 已确认的代码风格约束

代码约束统一维护在 [AGENTS.md](AGENTS.md#code-style)，作为后续实现和评审的依据。

## 已确认的实现选型

- 独立实现轻量 radix cache，核心只使用 Python 标准库数据结构，不直接依赖 SGLang、PyTorch 或 GPU。
- 参照 SGLang 保留 page 对齐、节点分裂、访问顺序和叶节点驱逐语义，用行为测试验证；不保留真实 KV 分配器或运行时锁。
- HTTP 使用 FastAPI + Uvicorn，通过请求 schema 在边界完成校验。
- 分词使用 Transformers AutoTokenizer，直接调用 apply_chat_template。
- 启动参数使用标准库 argparse。
- 测试使用 pytest；格式与静态检查使用 Ruff。
- 固定使用以上实现路径，不增加多框架或多 tokenizer 后端的兼容层。

## 状态

功能设计、代码风格和实现选型已确认，包括 OpenAI 请求格式兼容与可选 request_id。第一版实现包括纯 Python radix cache、tokenizer、单进程 HTTP 服务与启动命令；使用方式见 README.md。


## 并行分词

- 单个 HTTP 主进程持有唯一 radix tree 和统计；子进程只负责分词，各自加载 tokenizer。
- 使用 spawn 进程池，启动参数 tokenizer_workers 默认为 2，必须为正整数。
- 分词完成后直接串行提交，不等待接纳顺序；sequence_no 表示实际成功提交顺序。
- 最多向进程池派发 tokenizer_workers * 2 个在途请求；更多 HTTP 请求异步等待名额。
- GET 查询返回已经提交的状态，不等待分词。
- clear 立即重置已提交状态，不等待或取消在途分词；在途请求完成后计入新的统计周期。
- 无限容量下，同一 clear 周期内同一批请求的最终累计命中率与顺序无关；逐请求命中率和低命中记录仍可能变化。有限容量的累计命中率也可能随顺序变化。


## 上下文长度解析

- --tokenizer 支持内置模型名称、本地目录和 Hugging Face 模型标识。启动时先将精确匹配的内置名称解析为绝对本地路径，再用于上下文长度解析、主进程校验和分词工作进程加载；其他输入原样保留。
- 内置模型通过静态名称到目录映射注册；DeepSeek-V4.1-Flash 对应仓库 models/DeepSeek-V4.1-Flash/，不依赖启动工作目录。已注册目录缺失时启动失败，不转为远程下载。
- DeepSeek-V4.1-Flash-1017 是 DeepSeek-V4.1-Flash 的别名，映射到相同目录，分词、聊天模板和上下文配置完全相同。
- models/ 中的 JSON 和 Jinja tokenizer 资源随 Python 包安装，普通安装和 editable 安装均支持内置模型名称。
- 显式 --context-len 优先，否则读取 tokenizer 本地目录的 config.json。
- 优先读取 text_config.max_position_embeddings；不存在时读取顶层 max_position_embeddings。
- 解析值必须是正整数，不接受布尔值、字符串或小数；缺失、无效或文件不可读时启动失败，提示显式指定 --context-len。
- 不额外乘以 rope_scaling.factor，不使用 tokenizer 的 model_max_length。
- 启动时输出最终长度与来源；有限容量仍须严格大于该长度。
- 使用 Hugging Face 模型标识而非本地目录时，需要显式指定 --context-len。


## 启动信息

启动时显示服务地址、tokenizer 路径、上下文长度及来源、缓存容量、page 大小、分词进程数、低命中阈值和接口列表。Uvicorn 继续输出实际监听与服务生命周期日志。

仅过滤 Transformers 的未安装 PyTorch 提示，以及加载到空模型类型时的类型不匹配提示；其他警告和错误保留。过滤同样适用于分词子进程。
