# video-factory

把主题/文案自动生成为配音视频的工具集。

## 项目位置

- **项目根目录**：`/home/hqb/projects/video-factory`
- **主要代码目录**：`engine/srt-whiteboard-animation/`
- **进度事实来源**：[`PROJECT_PLAN.md`](PROJECT_PLAN.md)

## 快速开始

完整的使用指南见 [`engine/srt-whiteboard-animation/README.md`](engine/srt-whiteboard-animation/README.md)。

最简流程（从主题到成片）：

```bash
cd engine/srt-whiteboard-animation
.venv/bin/python scripts/story_from_topic.py \
  --topic "一个关于火箭发射的简短故事" \
  --provider mock \
  --output-dir output/my-video \
  --renderer auto \
  --tts audio8
```

## 目录约定

```text
video-factory/
├── PROJECT_PLAN.md          # 进度事实来源
├── config/                  # 配置（当前为空占位）
├── content/                 # 内容素材（当前为空占位）
├── engine/
│   └── srt-whiteboard-animation/
│       ├── assets/          # 素材与标注
│       ├── output/          # 生成产物
│       ├── scripts/         # 运行时脚本
│       └── tests/           # 测试脚本
├── pipeline/                # 管线（当前为空占位）
└── scripts/                 # 脚本（当前为空占位）
```
