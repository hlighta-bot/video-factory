# 配置文件驱动改造前调查报告

- 调查对象：`video-factory/engine/srt-whiteboard-animation`
- 调查性质：**只读**，未修改任何代码 / 配置 / requirements / 环境 / Prompt
- 调查日期：2026-11-29
- 调查目标：为“把视频生成参数放进配置文件、执行时自动读取、故事 Prompt 独立成文件、以配置 + Prompt 文件驱动生成、并保留 CLI 覆盖能力”这一改造提供准确技术依据

---

## 1. 项目整体结构

### 1.1 目录布局

```
srt-whiteboard-animation/
├── .env                       # 运行时密钥与默认值（1534 字节，2026-11-26 更新）
├── SKILL.md                   # skill 说明
├── LICENSE
├── scripts/                   # 全部可执行入口与核心实现
│   ├── story_from_topic.py    # 主入口：topic → story → SRT → MP4（17 个 CLI 参数）
│   ├── story_pipeline.py      # 次入口：story JSON → SRT → MP4（15 个 CLI 参数）
│   ├── video_pipeline.py      # 次入口：SRT → MP4（18 个 CLI 参数，flag 版）+ 3 位置参数旧版）
│   ├── generate_story.py      # 故事生成工具（3 个 CLI 参数）
│   ├── story_to_srt.py        # 故事 JSON → SRT 工具（4 个 CLI 参数）
│   ├── parse_srt.py           # SRT 解析工具（4 个 CLI 参数）
│   ├── merge_scenes.py        # 多场景合并工具（2 个 CLI 参数）
│   ├── inspect_composition.py # 合成检查工具
│   ├── inspect_scene_plan.py  # 场景规划检查工具
│   ├── auto_annotation.py     # 自动标注工具
│   ├── render_annotation_preview.py # 标注预览渲染工具
│   ├── render_stream_whiteboard.py  # 流式白板渲染
│   ├── stream_render.py       # 流式渲染
│   ├── orchestrator.py        # 编排器
│   ├── strip_watermark.py     # 去水印工具
│   ├── analyze_image.py       # 图像分析工具
│   ├── prepare_env.py         # 环境引导（建 venv + 装依赖）
│   ├── story/                 # 故事生成子包
│   │   ├── config.py          #   项目根路径 + 极简 .env 加载器
│   │   ├── base.py            #   StoryProvider ABC
│   │   ├── generator.py       #   Prompt → Canonical Story 边界
│   │   ├── enhanced_story.py  #   两阶段增强故事生成（结构 + 场景/视觉）
│   │   ├── openai_provider.py #   OpenAI-compatible provider
│   │   ├── grok_provider.py   #   Grok (xAI) provider
│   │   ├── gemini_provider.py #   Gemini provider
│   │   ├── zhipu_provider.py  #   Zhipu (GLM) provider
│   │   ├── ollama_provider.py #   Ollama 本地 provider
│   │   ├── mock_provider.py   #   离线 mock provider
│   │   ├── router.py          #   provider 路由
│   │   ├── schema.py          #   （若存在）
│   │   └── script_studio/     #   Script Studio 六阶段管线（未接入）
│   │       ├── prompts.py     #     6 个英文 Prompt 常量
│   │       ├── contracts.py   #     各阶段数据契约
│   │       └── llm.py         #     ScriptLLM 适配器
│   ├── scene/                 # 场景子包
│   │   └── story_adapter.py   #   Canonical Story → Scene 适配
│   ├── tts/                   # 语音子包
│   │   ├── router.py          #   auto/audio8/edge/espeak/piper
│   │   ├── voice_profiles.py  #   语音预设（含默认 auto）
│   │   └── audio8.py          #   Audio8 TTS
│   ├── renderers/             # 渲染器子包
│   │   ├── router.py          #   whiteboard/svg/manim/cinematic
│   │   ├── base.py            #   Renderer ABC
│   │   ├── cinematic.py       #   1280x720 @ 25fps 默认
│   │   └── svg.py             #   1280x720 默认，ANIMATION_FPS=30
│   └── image_generation/      # 图像生成子包
│       ├── __init__.py        #   sensenova/zhipu + 默认 provider
│       ├── sensenova.py       #   DEFAULT_SIZE=1024x576
│       └── zhipu.py           #   CogView-3-Flash
├── tests/                     # 396 个测试（含 test_enhanced_story.py 等）
├── examples/                  # 示例素材（旧，2026-09-27）
└── output/                    # 生成产物目录（phase32-mvp 为默认输出）
```

> 注：`docs/`、`config/`、`prompts/` 目录当前均不存在（本次报告创建了 `docs/`）。

### 1.2 程序入口与调用关系

```
                    ┌─────────────────────────────────────────────┐
                    │  story_from_topic.py  (主入口, 17 CLI 参数)  │
                    │  topic → story → SRT → MP4                  │
                    └──────────────┬──────────────────────────────┘
                                   │ build_story_json / _generate_enhanced_story
                                   │ create_story_provider(provider_name)
                                   ▼
        ┌──────────────────────────────────────────────────────────┐
        │  story/ 包：provider + generator + enhanced_story         │
        │  mock / openai / grok / gemini / zhipu / ollama           │
        │  generator.generate_story()    (单步, legacy)             │
        │  enhanced_story.generate_enhanced_story()  (两阶段)       │
        └──────────────────────────────┬────────────────────────────┘
                                       │ write story.json
                                       ▼
        ┌──────────────────────────────────────────────────────────┐
        │  _dispatch_to_video_pipeline()                            │
        │  构造 argv → story_pipeline_main(argv)                    │
        └──────────────────────────────┬────────────────────────────┘
                                       ▼
        ┌──────────────────────────────────────────────────────────┐
        │  story_pipeline.py  (次入口, 15 CLI 参数)                 │
        │  story JSON → SRT → MP4                                   │
        │  write_srt_from_story()                                   │
        │  run_video_pipeline(...)  == video_pipeline.main(...)     │
        └──────────────────────────────┬────────────────────────────┘
                                       ▼
        ┌──────────────────────────────────────────────────────────┐
        │  video_pipeline.py  (次入口, 18 CLI 参数 flag 版)         │
        │  main() 17 参数 → _run_pipeline() 核心                    │
        │  ├── tts/  (audio8/edge/espeak/piper/auto)               │
        │  ├── renderers/ (whiteboard/svg/manim/cinematic)          │
        │  └── image_generation/ (sensenova/zhipu)                  │
        └──────────────────────────────────────────────────────────┘

  独立入口（不经主入口）：
    generate_story.py          topic → story.json（仅故事生成）
    story_to_srt.py            story.json → .srt（确定性转换）
    parse_srt.py               .srt 解析
    merge_scenes.py            多场景合并
    orchestrator.py            编排器
    render_stream_whiteboard.py / stream_render.py   流式渲染
```

**结论：入口是“三主两次多工具”结构。** 真正的配置驱动改造应聚焦三主入口：
`story_from_topic.py`（全链路）、`story_pipeline.py`（故事→视频）、`video_pipeline.py`（SRT→视频）。

---

## 2. CLI 参数完整清单

### 2.1 `story_from_topic.py` — `_build_parser()`（17 个参数，[`story_from_topic.py:265`](scripts/story_from_topic.py:265)）

| 参数 | 类型 | 默认 | 必填 | 用途 |
|---|---|---|---|---|
| `--topic` | str | — | **是** | 传给 Story provider 的主题提示词 |
| `--provider` | str | `$STORY_PROVIDER` 或 `"mock"` | 否 | Story provider 名 |
| `--output-dir` | Path | `output/phase32-mvp` | 否 | 所有产物目录 |
| `--story-output` | str | None | 否 | Story JSON 输出路径 |
| `--srt-output` | str | None | 否 | SRT 输出路径 |
| `--renderer` | str | `"auto"` | 否 | 渲染器名或 auto |
| `--tts` | choices | None | 否 | TTS provider（audio8/auto/edge/espeak/piper） |
| `--voice-profile` | str | `"auto"` | 否 | 旁白语音预设 |
| `--visual-setting` | str | `"auto"` | 否 | 全片视觉设定（auto/none/JSON 路径） |
| `--image-provider` | choices | `default_image_provider()` | 否 | none/sensenova/zhipu/auto |
| `--render-only` | flag | False | 否 | 只渲染 MP4 |
| `--asset-root` | append | `[]` | 否 | 附加素材根，可重复 |
| `--image` | str | None | 否 | 显式图像路径 |
| `--env-py` | str | None | 否 | 帮助脚本的解释器路径 |
| `--chars-per-second` | float | `DEFAULT_CHARS_PER_SECOND=5.0` | 否 | 故事→SRT 语速 |
| `--pause-ms` | int | `DEFAULT_PAUSE_MS=250` | 否 | 句间停顿 |
| `--allow-overwrite` | flag | False | 否 | 允许写受保护目录/覆盖 |
| `--resume` | flag | False | 否 | 续跑中断运行 |
| `--enhance` | flag | False | 否 | 两阶段增强故事生成 |

> 严格说为 19 个参数（含 2 个 flag 类）。

### 2.2 `story_pipeline.py` — `main_cli()`（15 个参数，[`story_pipeline.py:45`](scripts/story_pipeline.py:45)）

| 参数 | 类型 | 默认 | 必填 | 用途 |
|---|---|---|---|---|
| `story` | 位置 | — | **是** | Story JSON 路径 |
| `--output` | str | — | **是** | 输出目录 |
| `--image` | str | None | 否 | 手动图像模式 |
| `--renderer` | str | `"auto"` | 否 | 渲染器 |
| `--tts` | choices | None | 否 | TTS provider |
| `--voice-profile` | str | `"auto"` | 否 | 语音预设 |
| `--voice` / `--voice-rate` / `--voice-pitch` | str | None | 否 | 语音覆盖 |
| `--visual-setting` | str | `"auto"` | 否 | 视觉设定 |
| `--image-provider` | choices | `default_image_provider()` | 否 | none/sensenova/zhipu/auto |
| `--asset-root` | append | `[]` | 否 | 附加素材根 |
| `--env-py` | str | None | 否 | 解释器路径 |
| `--render-only` | flag | False | 否 | 只渲染 |
| `--resume` | flag | False | 否 | 续跑 |
| `--srt-output` | str | None | 否 | SRT 输出 |
| `--chars-per-second` | float | 5.0 | 否 | 语速 |
| `--pause-ms` | int | 250 | 否 | 停顿 |
| `--scene-visual` | str | None | 否 | 增强场景视觉 JSON 路径 |

### 2.3 `video_pipeline.py` — `main_cli()` flag 版（18 个参数，[`video_pipeline.py:2786`](scripts/video_pipeline.py:2786)）

| 参数 | 类型 | 默认 | 必填 | 用途 |
|---|---|---|---|---|
| `srt` | 位置 | None | 否* | SRT 路径（`--input` 或位置参数二选一） |
| `--input` | str | None | 否* | SRT 路径 |
| `--output` | str | None | 否 | 输出目录 |
| `--renderer` | str | `"auto"` | 否 | 渲染器 |
| `--tts` | choices | None | 否 | TTS provider |
| `--voice-profile` | str | `DEFAULT_VOICE_PROFILE="auto"` | 否 | 语音预设 |
| `--voice` / `--voice-rate` / `--voice-pitch` | str | None | 否 | 语音覆盖 |
| `--visual-setting` | str | `"auto"` | 否 | 视觉设定 |
| `--list-voices` | flag | False | 否 | 列出语音预设 |
| `--image-provider` | choices | `default_image_provider()` | 否 | none/sensenova/zhipu/auto |
| `--asset-root` | append | `[]` | 否 | 附加素材根 |
| `--env-py` | str | None | 否 | 解释器路径 |
| `--image` | str | None | 否 | 手动图像模式 |
| `--render-only` | flag | False | 否 | 只渲染 |
| `--background-map` | str | None | 否 | 场景 id→背景图 JSON（cinematic） |
| `--group-target` | int | 8000 | 否 | SRT 分组目标时长 ms |
| `--resume` | flag | False | 否 | 续跑 |

> `*` 无 `--input`/`srt` 时非零退出。另含 legacy 3 位置参数形式（`srt image output_dir`，[`video_pipeline.py:2794`](scripts/video_pipeline.py:2794)）。

### 2.4 `generate_story.py`（3 个参数）

| 参数 | 默认 | 用途 |
|---|---|---|
| `--topic` | — | 主题 |
| `--provider` | mock | provider |
| `--output` | 见实现 | 输出路径 |

### 2.5 `story_to_srt.py`（4 个参数）

`story`、`--output`、`--chars-per-second`、`--pause-ms`（[`story_to_srt.py:115`](scripts/story_to_srt.py:115)）。

### 2.6 其他工具入口

`parse_srt.py`（4 参数）、`merge_scenes.py`（2 参数）、`inspect_composition.py`、`inspect_scene_plan.py`、`auto_annotation.py`、`render_annotation_preview.py`、`render_stream_whiteboard.py`、`stream_render.py`、`orchestrator.py`、`strip_watermark.py`、`analyze_image.py`、`prepare_env.py`（`--check/--provider/--tts`）。

**结论：CLI 参数在三个主入口之间高度重叠，但** `--background-map`、`--group-target`、`--list-voices`、`--scene-visual`、`--enhance` **只在单个入口出现**。若配置化，需先统一“哪一层拥有某参数”的所有权。

---

## 3. 故事生成 Prompt 位置与组成（重点）

### 3.1 现有 Prompt 位置

| Prompt | 文件 | 行 | 说明 |
|---|---|---|---|
| `STRUCTURE_PROMPT` | [`story/enhanced_story.py:45`](scripts/story/enhanced_story.py:45) | 45-70 | 阶段一：故事结构设计（4-10 beat） |
| `SCENES_PROMPT` | [`story/enhanced_story.py:77`](scripts/story/enhanced_story.py:77) | 77-105 | 阶段二：场景写作 + 场景视觉策划 |
| `SYSTEM_PROMPT` | [`story/openai_provider.py:19`](scripts/story/openai_provider.py:19) | 19-26 | 单步 legacy 故事生成 |
| 6 个英文 Prompt | [`story/script_studio/prompts.py`](scripts/story/script_studio/prompts.py) | 全文 | `PROMPTS_BY_STAGE`，**未接入管线** |
| mock 文案 | `story/mock_provider.py` | 内联 | 离线中文 mock |

### 3.2 Prompt 组成与注入方式

**增强两阶段（当前主路径，`--enhance`）：**

- 阶段一（结构）[`enhanced_story.py:45`](scripts/story/enhanced_story.py:45)：
  - 注入占位符 `<TOPIC>` → `STRUCTURE_PROMPT.replace("<TOPIC>", topic.strip())`
  - 要求输出严格 JSON：`{version, title, characters[], beats[{order, act, summary, visual_anchor}]}`
  - 约束：beats 4-10，act ∈ {开端,发展,高潮,结局}，order 连续递增
- 阶段二（场景）[`enhanced_story.py:77`](scripts/story/enhanced_story.py:77)：
  - 注入占位符 `<STRUCTURE>` → `SCENES_PROMPT.replace("<STRUCTURE>", structure_json)`
  - 要求输出 `{version, segments[{text, scene{subject, environment, action, objects[]}}]}`
  - 约束：segments 与 beats 同长同序，scene 至少含 subject+action
- 调用参数：`generate_enhanced_story(topic, provider, provider_name, temperature=0.0)` —— **temperature 硬编码 0.0**
- `_llm_chat()` 包装 `ScriptLLM.chat_with_retries()`，`max_output_tokens=None`（不设上限）

**单步 legacy（`--provider openai` 等，未用 `--enhance`）：**

- `SYSTEM_PROMPT`（[`openai_provider.py:19`](scripts/story/openai_provider.py:19)）为 system；topic 为 user
- `generate()` 调 `chat(SYSTEM_PROMPT, topic, temperature=0.0)`，输出单 JSON（canonical schema）

**Script Studio（独立六阶段，未接入）：**

- `prompts.py` 定义 `SOURCE_ANALYZER_PROMPT` / `STORY_DESIGNER_PROMPT` / `STORY_WRITER_PROMPT` / `STORY_EDITOR_PROMPT` / `STORY_REWRITER_PROMPT` / `FINAL_VALIDATOR_PROMPT`，全部英文
- `PROMPTS_BY_STAGE` 字典已按阶段组织，但管线未调用

### 3.3 输出契约（Canonical Story）

[`story_schema.py`](scripts/story_schema.py) 定义：

```python
CANONICAL_TOP_LEVEL_FIELDS = frozenset({"version", "title", "segments"})
CANONICAL_SEGMENT_FIELDS  = frozenset({"text"})
```

最终落盘 story.json 严格为 `{version:"1.0", title, segments:[{text}]}`（`enhanced` 场景视觉另存 `scene-visual.json`）。

**结论：Prompt 全部硬编码在 Python 源码字符串里，无一来自独立文件。** 这是本次改造要解决的核心痛点。`script_studio/prompts.py` 虽已独立但未接线，可作为“prompts/ 目录化”的参考骨架。

---

## 4. 配置参数传递链路

### 4.1 全链路（`--enhance` 主路径）

```
story_from_topic.py main()
  ├── load_project_env()                    # 读 .env（不覆盖已有 shell 环境变量）
  ├── _resolve_output_dir(args.output_dir)
  ├── _story_output_path(output_dir, story_output)
  ├── _srt_output_path(output_dir, story_path, srt_output)
  ├── 保护目录/空目录守卫
  ├── _generate_enhanced_story(topic, provider)
  │     └── generate_enhanced_story(topic, provider, provider_name, temperature=0.0)
  │           ├── STRUCTURE_PROMPT.replace("<TOPIC>", topic)      → llm
  │           └── SCENES_PROMPT.replace("<STRUCTURE>", structure) → llm
  ├── write_story_json(story, story_path)
  ├── export_scene_visual(scene_visual, scene-visual.json)
  └── _dispatch_to_video_pipeline(...)
        └── 构造 argv → story_pipeline_main(argv)
              └── story_pipeline.main_cli()
                    ├── write_srt_from_story(story, srt, chars_per_second, pause_ms)
                    ├── load_scene_visual(scene_visual_path)
                    └── run_video_pipeline(...) == video_pipeline.main(...)
                          └── _run_pipeline()
                                ├── tts.create_tts_provider(name)
                                ├── renderers.create_renderer(name)
                                └── image_generation.create_image_provider(name)
```

### 4.2 环境变量读取点

| 环境变量 | 读取处 | 用途 |
|---|---|---|
| `STORY_PROVIDER` | `story_from_topic.py:280` | 默认故事 provider |
| `OPENAI_API_KEY/BASE_URL/MODEL/TIMEOUT/RETRIES` | `openai_provider.py` | OpenAI 配置 |
| `GEMINI_API_KEY/MODEL` | `gemini_provider.py` | Gemini 配置 |
| `ZHIPU_API_KEY` | `zhipu_provider.py` | Zhipu 配置 |
| `GROK_API_KEY/BASE_URL/MODEL` | `grok_provider.py` | Grok 配置 |
| `IMAGE_PROVIDER` | `image_generation/__init__.py:30` | 默认图像 provider |
| `SENSENOVA_API_KEY/BASE_URL/MODEL/SIZE` | `sensenova.py` | SenseNova 图像 |
| `OLLAMA_HOST/PORT/MODEL` | `ollama_provider.py` | Ollama 本地 |

`.env` 由 [`story/config.py`](scripts/story/config.py) 的 `load_project_env()` 加载，**只在 key 未出现在 `os.environ` 时才设置**（shell 环境变量优先）。

### 4.3 硬编码默认值（配置化目标）

| 位置 | 硬编码值 | 说明 |
|---|---|---|
| `renderers/cinematic.py` | `DEFAULT_WIDTH=1280, DEFAULT_HEIGHT=720, DEFAULT_FPS=25` | 画面分辨率/帧率 |
| `renderers/svg.py` | 1280x720 默认 | SVG 渲染默认 |
| `image_generation/sensenova.py` | `DEFAULT_SIZE="1024x576"` | 图像默认尺寸 |
| `story_to_srt.py` | `MIN_CUE_MS=1500, MAX_CUE_MS=8000` | SRT cue 时长钳制 |
| `story_from_topic.py` | `DEFAULT_OUTPUT_DIR = output/phase32-mvp` | 默认输出目录 |
| `story/enhanced_story.py` | `temperature=0.0` | 生成温度（硬编码） |
| `video_pipeline.py` | `group_target_ms=8000` | SRT 分组目标 |

**结论：分辨率、帧率、图像尺寸、SRT 时长钳制、温度、默认输出目录均为硬编码，无配置源。** 这些是配置化的主要收益点。

---

## 5. 外部依赖与运行环境

### 5.1 Python 运行环境

| 项目 | 值 |
|---|---|
| 系统 Python | 3.12.3 |
| venv Python | 3.12.3（`.venv/bin/python`） |
| 配置文件 | **无** `requirements.txt` / `pyproject.toml` / `setup.cfg` |
| 依赖声明 | [`prepare_env.py`](scripts/prepare_env.py) 的 `DEPS` / `PROVIDER_DEPS` / `TTS_DEPS` 字典 |

### 5.2 第三方依赖（`prepare_env.py:32` 声明的核心）

| 导入名 | pip 包 | 说明 |
|---|---|---|
| `cv2` | opencv-python | 图像/视频处理 |
| `numpy` | numpy | 数值计算 |
| `av` | av (PyAV) | 纯 pip H.264 编码 |
| `PIL` | Pillow | 图像（标注预览、PNG 校验） |
| `google.genai` | google-genai | Gemini SDK（`--provider gemini` 时） |
| `edge_tts` | edge-tts | Edge TTS（`--tts edge` 时） |

### 5.3 系统命令（`prepare_env.py:95` 检查）

- `ffmpeg`、`ffprobe`（必查）
- `espeak-ng` 或 `espeak`（离线 TTS 回退，必查）

### 5.4 配置库可用性（.venv 实测）

| 库 | 状态 |
|---|---|
| `json` | ✅ 标准库 |
| `tomllib` | ✅ 标准库（py≥3.11，本项目 3.12） |
| `yaml` | ❌ **未安装** |

> 当前无 PyYAML。配置化若用 YAML 需新增依赖；若用 JSON 或 TOML（`tomllib` 只读，`tomli_w` 需装）则零新增标准库依赖。JSON 与现有 `story.json`/`scene-visual.json`/`run-manifest.json` 体系一致。

### 5.5 `.env` 现状

`.env` 已存在（1534 字节），由 `load_project_env()` 加载。含故事/图像 provider 的 API key、base_url、model、超时等。

---

## 6. 配置文件改造可行性分析

### 6.1 建议配置结构

```
srt-whiteboard-animation/
├── config/
│   ├── video.yaml|json       # 视频渲染参数（分辨率/帧率/输出目录/渲染器/TTS/视觉设定/图像 provider）
│   ├── story.yaml|json       # 故事生成参数（provider/temperature/语速/停顿/增强开关/scene-visual）
│   └── defaults.yaml|json    # 跨入口共享默认值（可选）
├── prompts/                  # 独立 Prompt 文件
│   ├── structure.md          #   STRUCTURE_PROMPT
│   ├── scenes.md             #   SCENES_PROMPT
│   ├── system.md             #   SYSTEM_PROMPT（单步）
│   └── script_studio/        #   六阶段英文 Prompt（迁移自 prompts.py）
│       ├── source.md
│       ├── designer.md
│       ├── writer.md
│       ├── editor.md
│       ├── rewriter.md
│       └── validator.md
└── scripts/
    └── config_loader.py      # 新增：读 config/* 并合并 CLI 覆盖
```

### 6.2 可行性结论（分项）

| 目标 | 可行性 | 说明 |
|---|---|---|
| 视频参数配置化（`config/video.*`） | ✅ 高 | 分辨率/帧率/渲染器/TTS/视觉设定/图像 provider 均可入配置；但 `--background-map`、`--group-target`、`--list-voices` 需单独处理 |
| 故事参数配置化（`config/story.*`） | ✅ 高 | provider/temperature/语速/停顿/增强开关均可；`--topic` 必须保留 CLI（运行时输入） |
| Prompt 独立文件（`prompts/*.md`） | ✅ 高 | `STRUCTURE_PROMPT`/`SCENES_PROMPT`/`SYSTEM_PROMPT` 可直接抽到文件，加载时 `.replace()` 占位符逻辑不变；`script_studio/prompts.py` 已有 `PROMPTS_BY_STAGE` 结构可复用 |
| CLI 覆盖保留 | ✅ 高 | argparse 现有 `--flag` 全部保留；加载顺序 = 默认值 → config 文件 → CLI（CLI 最高优先） |
| 配置文件自动读取 | ✅ 中高 | 在 `main()`/`main_cli()` 开头加载一次即可；需处理“相对路径基于项目根 vs CWD” |
| 零新增依赖 | ✅ 用 JSON/TOML | `json`/`tomllib` 为标准库；`PyYAML` 需新增依赖（当前未装） |

### 6.3 主要改造点（建议）

1. **新增 `scripts/config_loader.py`**：读取 `config/*` 合并 CLI；提供 `load_config(profile)` + `resolve_path(project_root, raw)`。
2. **改 `story_from_topic.py`**：`_build_parser()` 的 default 改为“先读 config 再读 env”，`main()` 开头 `load_config`。
3. **改 `story_pipeline.py`** / **`video_pipeline.py`**：`main_cli()` 开头 `load_config`，CLI 覆盖 config。
4. **改 `story/enhanced_story.py`**：`STRUCTURE_PROMPT`/`SCENES_PROMPT` 从 `prompts/` 读取；`temperature` 从 `config/story` 读取而非硬编码 0.0。
5. **改 `story/openai_provider.py`**：`SYSTEM_PROMPT` 从 `prompts/system.md` 读取。
6. **迁移 `script_studio/prompts.py`**：`PROMPTS_BY_STAGE` 改从 `prompts/script_studio/*.md` 加载（或保留常量，改由 loader 注入）。
7. **可选**：硬编码分辨率/帧率/尺寸/钳制值改为从 `config/video` 读取，`renderers/cinematic.py`/`sensenova.py`/`story_to_srt.py` 支持参数化。

---

## 7. 改造风险分析

| 风险 | 级别 | 描述 | 缓解 |
|---|---|---|---|
| CLI 兼容性破坏 | 🔴 高 | 改 `_build_parser()` 的 default 可能改变现有命令行行为；`--background-map`/`--group-target`/`--list-voices` 仅单入口，配置化后易漏 | 保持所有 CLI flag 与默认行为不变；config 仅作为“缺省值覆盖层”；用 `test_*_cli.py` 回归 |
| Prompt 位置变化破坏测试 | 🟠 中 | `test_script_studio_contracts.py` 断言 prompts 模块为“纯字符串、无 IO”；抽出文件后该断言需调整 | 保留 `prompts.py` 常量 + 从文件加载的兼容层；或同步改测试 |
| 相对路径歧义 | 🟠 中 | config 中输出目录/素材根相对路径需基于项目根，而 CLI 相对路径基于 CWD | `config_loader.resolve_path()` 统一基于 `ENGINE_ROOT`；文档写明 |
| YAML 依赖 | 🟡 低 | 若用 YAML 需 `pip install pyyaml`，且 `prepare_env.py` 的 DEPS 需同步；当前未装 | 优先用 JSON（`story.json` 同构）或 TOML（`tomllib` 只读）；避免新增依赖 |
| 配置缺失/非法 | 🟡 低 | 配置文件缺失时不应中断，应回退到现有默认值 | loader 容错：文件不存在→用内置默认；JSON 解析失败→告警+回退 |
| 硬编码温度 0.0 被暴露 | 🟡 低 | `--enhance` 的 `temperature=0.0` 若允许配置，可能影响质量确定性 | 保留默认 0.0；仅显式配置才覆盖 |
| Script Studio 误接线 | 🟡 低 | 若把未接入的六阶段管线误接入会改变行为 | 本次仅做文件抽取，**不**接线管线；接线另立任务 |
| 测试套件回归 | 🟠 中 | 396 个测试中部分断言模块常量、CLI 默认值 | 改后跑全套 `unittest`；优先改 loader 而非改现有常量默认 |

---

## 8. 结论与推荐步骤

### 8.1 核心结论

1. **入口结构**：三主入口（`story_from_topic` / `story_pipeline` / `video_pipeline`）+ 多工具，配置化聚焦三主入口。
2. **CLI 参数**：高度重叠但有 5 个单入口专属参数（`--background-map`/`--group-target`/`--list-voices`/`--scene-visual`/`--enhance`），需先定“参数所有权”。
3. **Prompt**：全部硬编码于 Python 字符串（`enhanced_story.py` 两处、`openai_provider.py` 一处、`script_studio/prompts.py` 六处未接入）；**无独立 Prompt 文件**，这是改造核心。
4. **传递链路**：`story_from_topic.main → build/generate → write story.json → _dispatch → story_pipeline.main_cli → video_pipeline.main → _run_pipeline`，链路清晰、参数逐层显式传递，利于配置化。
5. **外部依赖**：Python 3.12.3，无 requirements 文件，依赖由 `prepare_env.py` 声明；**无 PyYAML**，JSON/TOML 可用零新增依赖。
6. **硬编码值**：分辨率 1280x720@25fps、图像 1024x576、SRT cue 钳制、temperature 0.0、默认输出目录，均为配置化目标。

### 8.2 推荐实施步骤（建议顺序）

1. **新建 `config/` + `scripts/config_loader.py`**（JSON 格式，零依赖）——实现“默认值 → config 文件 → CLI”三级合并。
2. **抽离 Prompt 到 `prompts/`**：`structure.md`、`scenes.md`、`system.md`；`enhanced_story.py`/`openai_provider.py` 改为从文件读取（保留 `.replace()` 占位符逻辑）。
3. **接入三主入口**：`story_from_topic.py` / `story_pipeline.py` / `video_pipeline.py` 的 `main_cli()` 开头加载 config，CLI 覆盖。
4. **参数化硬编码值**：分辨率/帧率/图像尺寸/SRT 钳制/temperature/默认输出目录改为 config 可覆盖。
5. **补测试**：新增 `test_config_loader.py`（合并优先级、路径解析、缺失容错）+ 更新受影响的 `test_script_studio_contracts.py`。
6. **回归**：跑全套 396 个测试，确认 CLI 行为不变。

### 8.3 待确认问题（改造前需用户拍板）

1. 配置文件格式：**JSON（零依赖，推荐）** / TOML（`tomllib` 只读）/ YAML（需装 PyYAML）？
2. 配置作用域：**单文件 `config/video.yaml`+`story.yaml`** 还是多 profile（如 `config/production.yaml`）？
3. `--enhance` 是否应成为默认（当前默认关闭）？config 是否允许覆盖 temperature？
4. 是否把未接入的 `script_studio` 六阶段管线纳入本次 Prompt 文件化（仅抽文件，不接线）？
5. 相对路径基准：config 内路径统一基于 `ENGINE_ROOT` 是否可接受？

---

## 附：Mermaid 调用关系图

```mermaid
graph TD
    subgraph CLI_ENTRY[CLI 入口]
        A[story_from_topic.py<br/>topic→story→SRT→MP4]
        B[story_pipeline.py<br/>story→SRT→MP4]
        C[video_pipeline.py<br/>SRT→MP4]
        D[generate_story.py]
        E[story_to_srt.py]
    end

    subgraph STORY[故事生成]
        A --> S1[story/generator.py<br/>generate_story 单步]
        A --> S2[story/enhanced_story.py<br/>generate_enhanced_story 两阶段]
        S2 --> SP[prompts 占位符替换<br/>STRUCTURE / SCENES]
        S1 --> OP[openai_provider.py<br/>SYSTEM_PROMPT]
        A --> SR[story/router.py<br/>create_story_provider]
        SR --> P1[mock]
        SR --> P2[openai]
        SR --> P3[grok]
        SR --> P4[gemini]
        SR --> P5[zhipu]
        SR --> P6[ollama]
    end

    subgraph PIPELINE[视频管线]
        A --argv--> B
        B --run_video_pipeline--> C
        C --> RP[video_pipeline._run_pipeline]
        RP --> TT[tts/router.py<br/>audio8/edge/espeak/piper]
        RP --> RD[renderers/router.py<br/>whiteboard/svg/manim/cinematic]
        RP --> IM[image_generation/__init__.py<br/>sensenova/zhipu]
        RP --> SC[scene/story_adapter.py<br/>story_to_scenes]
    end

    subgraph ENV[环境]
        ENV1[.env]
        ENV2[load_project_env]
        ENV1 --> ENV2
        ENV2 --> A
    end

    subgraph CONFIG[配置化目标]
        CFG1[config/video.*]
        CFG2[config/story.*]
        CFG3[prompts/*.md]
    end
```
