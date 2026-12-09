# Muse hook 驱动示例

把微信消息交给 Muse 助理本体处理，而不是独立守护进程里的模型接口。

## 思路

1. 桥接守护进程收到微信消息后，不自己生成回复，而是把消息（发信人、合并后的文本、媒体引用）写成一个 JSON 任务文件，放到约定的 hook 目录。
2. Muse 侧的定时任务或 hook 监听该目录，读取任务，用助理本体的能力处理（查资料、生成图片、写文案等）。
3. 处理结果写回结果文件（文本和/或媒体文件路径），桥接守护进程轮询到结果后通过微信回传。

## 文件约定

任务文件 `task-<id>.json`：

```json
{"id": "t1", "sender": "owner-wx", "text": "画图 一只橘猫", "media": []}
```

结果文件 `result-<id>.json`：

```json
{"id": "t1", "text": "画好了", "media_file": "/path/to/cat.png"}
```

## 最小示例

见 `hook_example.py`：它用 `HookProvider` 把生成请求转交给一个本地处理函数，
演示任务文件的写入与结果回读。生产环境把处理函数换成 Muse 侧的任务投递即可。

```bash
PYTHONPATH=src python3 examples/muse-hook/hook_example.py
```
