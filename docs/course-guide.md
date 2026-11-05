# 需求编译智能体课程项目指南（转录）

> 转录自课程发放的 `project_zh.pdf`（2026-11-01 版，英文版内容相同），截图省略。PDF 本身不入库。课程最终提交要求和截止时间以课程公告为准；与本文冲突时以课程公告和 ARC-Bench 网站文档为准。

## 简介

本课程项目的目标是开发一个需求编译智能体：读取格式化的需求文档，调用大模型生成符合要求的 Web 应用，最后上传到 ARC-Bench 网站进行评测并获得分数。

你可以在我们提供的基础仓库上继续开发，也可以参考其实现方式，设计自己的智能体。需要上传的是生成应用的智能体程序源代码，不是已经写好的某个应用。

## 你的智能体结构

参考仓库：requirement-compilation-structure

仓库提供了从读取需求、设计数据库、实现后端到生成前端的阶段脚本。建议先按照仓库 README 配置环境、了解流程，再进行修改。

网站要求 Python 智能体至少包含：

```text
你的智能体目录/
├── main.py            智能体入口
├── requirements.txt   Python 依赖
└── ...                实际使用的模块、模板和提示词
```

当前仓库的 `main.py` 仅包含参数读取，需要你接入生成流程。网站会使用类似下面的命令启动它：

```bash
python main.py <需求目录> --output-dir <应用输出目录>
```

- 需求目录：包含 `requirements.yaml` 和任务提供的参考图片等材料。读取网站传入的目录，不要固定读取仓库中的 `input/`。
- 应用输出目录：将生成的前端、后端和启动脚本写到这里，不要写到智能体源码目录中。

需求文档的格式参考仓库的 `input/requirements.yaml`。

模型连接必须读取环境变量 `OPENAI_BASE_URL` 和 `OPENAI_API_KEY`；模型名称可以固定写在代码中。例如：

```python
import os
from openai import OpenAI

client = OpenAI(base_url=os.environ["OPENAI_BASE_URL"],
                api_key=os.environ["OPENAI_API_KEY"])
result = client.chat.completions.create(
    model="deepseek-flash",
    messages=[{"role": "user", "content": "请根据需求生成应用。"}],
)
```

## 你的目标应用结构

推荐使用基础仓库中的应用模板：

```text
infrastructure/shared/project/templates/
```

如果基于仓库已有流程开发，第 00 步 `00_project_initialization.py` 会完成应用初始化。如果自行开发智能体，需要在生成开始时将模板目录中的内容复制到输出目录，再在其中生成和修改应用。

输出结构应当是：

```text
应用输出目录/
├── package.json
├── deploy.sh
├── frontend/
└── backend/
```

不要在输出目录下再套一层 `templates/`。模板中的 `deploy.sh` 会安装依赖、构建前后端并启动应用，网站会自动调用它。请保留该脚本及应用的构建、启动约定；服务应使用网站提供的 `PORT`。

完成入口后，可以先在本地体验：

```bash
# 在智能体仓库根目录执行；会调用模型并产生费用
uv run main.py ./input --output-dir ./output/demo

# 生成完成后启动应用
cd output/demo
bash deploy.sh
```

默认在浏览器中打开 `http://localhost:3000`。先确认页面能打开、主要功能可用，再上传到网站。

## 上传 ARC-Bench 步骤

ARC-Bench 网站提供了竞赛和评测功能，上传智能体后可以运行任务并查看结果。该网站会运行你的智能体（而不是智能体生成的目标应用），产生目标应用，并进行测试。

### 1. 打包智能体

将智能体源代码打包成 `.zip`。可以直接压缩项目目录，也可以压缩该目录下的内容；网站支持入口文件位于 ZIP 根目录或一个直接子目录中。

确保 `main.py` 与 `requirements.txt` 位于同一层，并包含它们实际依赖的源码、模板和提示词。不要多嵌套几层目录，也不要在一个 ZIP 中放多份智能体。

> 注意：不需要打包 `.venv/`、`node_modules/`、`.git/`、本地生成结果和旧日志。不要上传包含真实 API Key 的 `.env` 文件。

### 2. 上传到网站

登录 ARC-Bench，进入“竞赛”，选择：

- Smoke Competition：小型任务，适合先检查完整流程，部分页面仍显示为 First Competition。
- ARC-Bench: Web Application：正式 Web 应用竞赛，包含六个任务。

选择上传自己的智能体，运行语言选择 Python，上传 ZIP，并填写提交名、Base URL 和 API Key，无需填写模型名。请确认代码中指定的模型能通过该接口和 Key 调用。

网站提交栏填写信息将作为运行智能体环境中的环境变量：Base URL → `OPENAI_BASE_URL`，API Key → `OPENAI_API_KEY`。模型 API 只能通过这两个环境变量访问；只有经代理转发到填写的 Base URL 的请求才能参与计费。不要在代码中写死其他地址或 Key，也不要用本地 `.env` 覆盖网站注入的值。

主模型、视觉模型都可以在代码中指定，但必须由填写的同一接口和 Key 支持；计费根据实际请求模型、返回的 usage 和网站价格进行。缺少用量或定价的请求会跳过统计。实际使用的 Python 库应写入 `requirements.txt`。

### 3. 启动任务并查看结果

上传与运行是两步，上传后还需要启动任务。Smoke Competition 只有一个任务，进入任务后点击运行即可。

运行后通过 History 查看阶段日志、生成应用和评测结果。如果失败，先判断是智能体执行出错、应用无法启动，还是业务功能未通过，再针对问题修改并重新提交。

排行榜默认使用最新提交，也可以在竞赛提交栏手动选择上榜版本。综合榜需要同一份提交完成全部任务。

分数同时考虑测试通过率和模型开销，详细规则见网站文档。完整运行正式竞赛会产生模型费用，网站给出的 DeepSeek 参考估算约为 300 元，实际费用取决于用量与重试次数，建议先用 Smoke Competition 调试。

平台已根据名单自动分配班级、队伍和队长，可从工作台首页进入“我的班级”查看成员、可参加的 Track 和班级排行榜。班级队伍不能自行离队或变更成员；竞赛仅由队长上传和运行智能体，队员可以查看共享提交与结果，上榜名称为队伍名。未分配班级或队伍时请联系助教。

如果有问题，可以在课程微信群或 Canvas 联系助教，并提供任务名称、运行 ID 和相关错误日志；发送前请隐藏 API Key。
