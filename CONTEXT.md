# 前缀缓存模拟

模拟给定请求序列中的前缀复用潜力，以及容量受限时的缓存命中表现。

## Language

**请求（Request）**：包含 messages 的一次前缀缓存访问，是命中统计的单位；其输入 token 序列由指定 tokenizer 的聊天模板产生。

**请求标识（request_id）**：关联请求结果和低命中记录的标签；优先使用调用方提供的值，缺失时由服务生成，允许重复。

**Page**：连续的固定数量 token，是前缀匹配、缓存写入和驱逐的粒度；page_size 表示每个 page 的 token 数。

**命中前缀（Hit Prefix）**：当前请求与已有缓存共享的、从请求起点开始连续匹配的 token 序列。

**Token 加权命中率（Token-weighted Hit Rate）**：请求集合的命中 token 总数除以输入 token 总数。
_Avoid_：未加限定的平均命中率

**请求命中率（Request Hit Rate）**：单次请求的命中 token 数除以该请求的输入 token 数。

**低命中率请求（Low-hit Request）**：请求命中率满足低命中判定条件的请求；记录其 request_id 和请求命中率。

**模拟服务（Simulator Service）**：对请求序列进行缓存模拟的单一上下文，拥有固定的分词与缓存配置，以及一份缓存和统计。

**缓存容量（Cache Capacity）**：允许保留的唯一缓存 token 数上限，共享前缀只计一次；无限容量表示没有此上限。

**输入 token 数（Input Token Count）**：messages 应用聊天模板并分词后得到的 token 总数，包括不满一个 page 的尾部 token。

**上下文长度上限（context_len）**：模拟服务配置的请求上下文长度边界，由显式启动参数或本地 config.json 解析确定；有限缓存容量必须严格大于此值。

**请求序号（sequence_no）**：服务在当前统计周期内为请求按处理顺序分配的递增序号，用于区分包括 request_id 相同的多次访问。

**分词工作进程（Tokenizer Worker）**：独立加载 tokenizer 并处理消息分词的子进程，不持有 radix cache 或统计。分词完成后由主进程按实际提交顺序记录访问。

**内置模型（Built-in Model）**：在服务静态注册表中有明确名称和本地 tokenizer 目录的模型；可通过 --tokenizer 名称选择，只提供分词、聊天模板和上下文长度配置，不包含模型执行。
