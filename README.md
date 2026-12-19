# 帧回执 · FrameReceipt

[五步图文演示与失败案例](WALKTHROUGH.md) · [评价规则](PROTOCOL.md) · [冻结复测](CHECKPLAN.md)

**一帧有 40 毫秒预算，用了 83.783 毫秒。该先换盘，还是先查调度？** 这份给机器视觉采集员的开录前检查工具，把写入前的等待和写入后的刷盘分开计时，再用逐帧回执核对本机星火给出的建议。

![第 17 帧的时间线与实际写盘回执](demo/01-C.png)

**先看结果**　下载并解压完整项目，用浏览器打开 [index.html](index.html#C-1-receipt)。在 C 组依次查看采集回执、技能统计、模型判断和独立核对。页面离线可用，无需安装模型或开发环境。切到复测 D 组，可看到模型引用错误的相邻帧时，程序怎样保留原答并提示复核。

**实测设备**　MacBook Pro，Apple M5 Pro（20 核 GPU、48 GiB 统一内存），系统固件 18000.120.36，macOS 26.5，交流供电。内置 Apple SSD AP2048Z，固件 2,973.120，文件系统 APFS。工具读写生成的模拟图像，不读取个人照片、相机或麦克风。

## 从第 17 帧开始

打开页面，选择 C 组并检查第 17 帧。计划开始时间为 640,000 µs，写入从 718,879 µs 开始，完整刷盘调用于 723,783 µs 返回。帧预算是 40,000 µs，写入前已经等待了 78,879 µs。这里故意在提交前停顿 75 ms，用来验证短测能否把排队延迟与写入阶段分开。

- **采集回执**　点击柱子查看累计延迟，按左右方向键换帧。蓝灰段表示提交前等待，绿色段表示写入与刷盘，橙色标出首次超过期限时所在的阶段。
- **技能统计**　对比真实测量 A 和 B。A 出现离群点但没有超期帧。B 没有离群点却有 45 帧超期。离群与否取决于同组分布，能否按时写完取决于时间预算。
- **模型判断**　本机运行 Spark，根据逐帧表或它的通道摘要、技能统计选择优先行动、关键帧及原始总时长。下方链接可查发送给模型的请求和原始回复。
- **独立核对**　用原始 CSV 重算动作、帧号、总时长，不把正确标签作为模型输入。三项不一致或回复被截断时，页面提示人工复核。模型生成的文字还需人读，程序不启动任何录制设备。

D、E 是对照组，来自 A 的逐行复制，分别少了一条记录或改动了一个校验标记。A、B、C 的时间数据在这台电脑上实测，共 144 帧。测量时后台仍在下载模型，没有并发推理。规则见 [PROTOCOL.md](PROTOCOL.md)。

## 只核对现有证据

需要 Python 3.11+。测试与生成静态页面不需要访问网络，也不会写入新的图像帧。

```sh
python3 -B -m unittest discover -s tests -v
python3 -B build_report.py --bundle --out verified.html
```

页面本身内嵌展示所需的数据。若要打开原始 CSV、模型请求等链接，请保留完整目录结构。命令行的校验会拒绝被改动的 CSV、与原始记录不一致的模型输入、不同版本模型、截断但被标记为通过的结果。文件校验用于发现不一致，不承担第三方公证功能。

## 从头复现

在项目根目录执行，建议使用独立副本。Python 使用标准库，技能分析需要 Node.js。本机实测版本为 Python 3.12.13、Node 22.24.0。脚本只在独立的临时目录创建帧文件，结束后自动回收。新结果请使用新目录，保留原始证据。

### 1. 安装并核对数据分析工具

通过 [Astron SkillHub 技能页](https://skill.xfyun.cn/space/global/csv-data-analyzer)选择 global/csv-data-analyzer。对应[注册表元数据](https://skill.xfyun.cn/api/cli/v1/skills/global/csv-data-analyzer/resolve?version=20260819.151555)的版本号为 20260819.151555。按以下命令在项目私有目录安装。此仓库不转发第三方技能源码。

```sh
mkdir -p .local/skills
npx --yes @astron-team/skillhub@0.3.3 search csv-data-analyzer --json
npx --yes @astron-team/skillhub@0.3.3 install global/csv-data-analyzer --version 20260819.151555 --dir "$PWD/.local/skills" --json
export SKILL_HOME="$PWD/.local/skills/csv-data-analyzer"
```

[skill.mjs](skill.mjs) 核对来源、版本及分析脚本的 SHA-256，调用技能指南指定的 analyzeCSV。每组独立计算 ready_us 的均值、中位数、四分位数和 1.5 倍四分位距异常值。原始统计由技能返回，逐帧期限判断由 [audit.py](audit.py) 单独实现。汇总数据不用于删除、插入或修饰回执。

### 2. 采集并分析

实测需要支持 F_NOCACHE 和 F_FULLFSYNC 的 macOS 文件系统，至少预留 2 GiB 可用空间。每次写入 3 组数据，总计 576 MiB，每组结束后删除临时帧文件。不会改变系统缓存、供电方式或时钟配置。下列命令可在模型下载前执行。

```sh
mkdir -p .local/new
python3 -B record.py --volume . --out .local/new/traces
python3 -B audit.py --traces .local/new/traces --out .local/new/analysis
python3 -B build_report.py --evidence .local/new --measurements-only --out .local/measurements.html
```

只复测已有 CSV 时，跳过 record.py，将 audit.py 的 --traces 设为 evidence/traces。输出应另存到一个新的目录。重要的输入数据、规则和模型原文随包提供。

### 3. 本地推理

使用 [官方 Spark-X2.6-4B-GGUF 固定版本](https://huggingface.co/XHToken/Spark-X2.6-4B-GGUF/tree/0e4e6b12549606d1612300293597d7ed7bb285c4) 的 Spark-X2.6-4B-Q4_K_M.gguf。文件 3,543,441,312 字节，约 3.54 GB。先检查本机缓存和空间，缺失时经设备所有者同意再下载。项目没有自动下载权重的命令。设置 SPARK_MODEL 指向此文件，安装相容的 [llama.cpp](https://github.com/ggml-org/llama.cpp)，并确保 llama-server 位于 PATH。

```sh
export SPARK_MODEL="/absolute/path/to/Spark-X2.6-4B-Q4_K_M.gguf"
python3 -B decide.py --evidence .local/new --packet landmarks --evidence-first --name receipt --private-log .local/server.log
python3 -B build_report.py --evidence .local/new --name receipt --out .local/replay.html
```

离线推理启用 --offline，仅监听 127.0.0.1 随机端口，禁用网页界面。完整服务端日志可能有机器路径，不要分享。演示只保留模型身份、后端摘要、逐组输入与回复。静态页面可在浏览器断网时打开。证据链接按生成页面与数据目录的相对位置计算。分享新测量时请保留目录结构并移除本机日志。

## 更换模型输入方式

在同一份测量目录上，给 `decide.py` 的每一轮指定一个新 `--name`。初始逐帧表使用 `--packet rows`，连续区间使用 `--packet groups`，时间线使用 `--packet timeline`。独立通道摘要使用 `--packet landmarks`，加 `--evidence-first` 可让模型先输出帧号与时长，最后选择动作。每次命令单独启动、关闭本机服务。保留已运行的结果，禁止用后来成功的输出覆盖原先的失败。默认 `--bundle` 组合本仓库已存的七份数据，单独回放时用与模型运行一致的 `--name`。

实测使用 llama.cpp 0.6.0，build 11429，d81235049，4,096 上下文、单槽、6 个 CPU 线程、37 层 GPU 卸载。温度 0，固定种子 314159，top-k 1，top-p 1，最大输出 340 个 token，关闭思考模式。请求保留在各轮的 `*.request.json`。两轮测量各有三组实机和两组对照，详见[结果说明](WALKTHROUGH.md)。

## 适用范围

单线程同步落盘和真实相机、编码器、队列、外置采集卡的行为会有差异。短测只描述本机在当时负载下的时序和读回情况，未测试突然断电、文件系统长时间运行或同时采集多个传感器。不同机器与负载的输出可以不同。若设备用途重要，请先用实际数据与目标时长复测。
